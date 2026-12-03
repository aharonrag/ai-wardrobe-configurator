import json
import re
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.store import Contact, InMemoryStore, StoreError, StoreUnavailable, SupabaseStore
from app.main import create_app

NEW = {"wardrobe_type": "hinged", "dimensions_mm": {"width": 2400, "height": 2400, "depth": 600}, "template": "empty"}
DRAWER = [{"op": "add_component", "type": "drawer", "bay": 0, "y_mm": 0}]


def make(store=None, **settings):
    store = store or InMemoryStore()
    return TestClient(create_app(Settings(environment="test", **settings), store=store)), store


def start(client):
    data = client.post("/api/designs", json=NEW).json()["data"]
    return data["design"], {"Authorization": f"Bearer {data['session_token']}"}


def contact(design, **overrides):
    body = {"design_id": design["design_id"], "revision": design["revision"], "customer_name": " Dana Levi ",
            "phone": "+972 50-123-4567", "email": "dana@example.com", "customer_notes": "  ",
            "idempotency_key": "k" * 24}
    return {**body, **overrides}


# ---------------------------------------------------------------- drafts

def test_a_new_draft_is_saved_and_reopened_only_with_its_token():
    client, store = make()
    design, auth = start(client)

    assert client.get(f"/api/designs/{design['design_id']}", headers=auth).json()["data"] == design
    assert client.get(f"/api/designs/{design['design_id']}").status_code == 401
    assert client.get(f"/api/designs/{design['design_id']}", headers={"Authorization": "Bearer wrong"}).status_code == 404
    assert client.get(f"/api/designs/{uuid.uuid4()}", headers=auth).status_code == 404
    # Only a hash of the token is stored.
    stored = store.designs[design["design_id"]]
    assert auth["Authorization"].split()[1] not in json.dumps(stored, default=str)
    assert stored["expires_at"] > datetime.now(timezone.utc) + timedelta(days=29)


def test_operations_are_saved_and_a_stale_revision_is_refused():
    client, store = make()
    design, auth = start(client)
    url = f"/api/designs/{design['design_id']}/operations"

    response = client.post(url, headers=auth, json={"revision": 1, "operations": DRAWER})
    assert response.status_code == 200
    assert response.json()["data"]["revision"] == 2
    assert store.designs[design["design_id"]]["draft_revision"] == 2

    stale = client.post(url, headers=auth, json={"revision": 1, "operations": DRAWER})
    assert stale.status_code == 409
    assert store.designs[design["design_id"]]["draft_revision"] == 2


def test_a_rejected_batch_changes_nothing_in_the_store():
    client, store = make()
    design, auth = start(client)

    response = client.post(f"/api/designs/{design['design_id']}/operations", headers=auth,
                           json={"revision": 1, "operations": [{"op": "remove_component", "id": "ghost"}]})

    assert response.status_code == 400
    assert store.designs[design["design_id"]]["draft"] == design


def test_undo_restores_an_earlier_state_as_a_new_revision():
    client, _ = make()
    design, auth = start(client)
    base = f"/api/designs/{design['design_id']}"
    client.post(f"{base}/operations", headers=auth, json={"revision": 1, "operations": DRAWER})

    restored = client.post(f"{base}/restore", headers=auth, json={"revision": 2, "design": design}).json()["data"]

    assert restored["revision"] == 3
    assert restored["components"] == design["components"]
    assert client.get(base, headers=auth).json()["data"] == restored


def test_undo_refuses_a_state_from_another_design():
    client, _ = make()
    design, auth = start(client)
    other, _ = start(client)

    response = client.post(f"/api/designs/{design['design_id']}/restore", headers=auth,
                           json={"revision": 1, "design": other})

    assert response.status_code == 400


def test_an_expired_draft_cannot_be_opened():
    client, store = make()
    design, auth = start(client)
    store.designs[design["design_id"]]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)

    assert client.get(f"/api/designs/{design['design_id']}", headers=auth).status_code == 404


def test_creating_drafts_is_rate_limited():
    client, _ = make(drafts_per_minute=2)
    start(client)
    start(client)

    assert client.post("/api/designs", json=NEW).status_code == 429


# ---------------------------------------------------------------- submission

def test_submitting_turns_the_draft_into_a_request_with_a_reference():
    client, store = make()
    design, auth = start(client)

    response = client.post("/api/requests", headers=auth, json=contact(design))

    assert response.status_code == 200
    assert re.fullmatch(r"QR-\d{4}-\d{5}", response.json()["data"]["reference"])
    saved = store.requests["k" * 24]["contact"]
    assert saved == Contact("Dana Levi", "+972501234567", "dana@example.com", None)
    # The draft is closed: it can no longer be opened or edited with the old token.
    assert client.get(f"/api/designs/{design['design_id']}", headers=auth).status_code == 404


def test_a_retried_submission_returns_the_same_reference_and_creates_nothing_new():
    client, store = make()
    design, auth = start(client)

    first = client.post("/api/requests", headers=auth, json=contact(design)).json()["data"]
    again = client.post("/api/requests", headers=auth, json=contact(design)).json()["data"]
    other_key = client.post("/api/requests", headers=auth, json=contact(design, idempotency_key="z" * 24))

    assert first == again
    assert len(store.requests) == 1
    assert other_key.status_code == 404


def test_submitting_a_stale_revision_is_refused():
    client, _ = make()
    design, auth = start(client)
    client.post(f"/api/designs/{design['design_id']}/operations", headers=auth, json={"revision": 1, "operations": DRAWER})

    assert client.post("/api/requests", headers=auth, json=contact(design)).status_code == 409


@pytest.mark.parametrize("field,value", [
    ("customer_name", "   "), ("phone", "12ab"), ("email", "not-an-email"), ("idempotency_key", "short"),
    ("customer_notes", "x" * 2001),
])
def test_invalid_contact_details_are_rejected(field, value):
    client, store = make()
    design, auth = start(client)

    response = client.post("/api/requests", headers=auth, json=contact(design, **{field: value}))

    assert response.status_code == 422
    assert store.requests == {}


def test_submitting_without_the_session_token_is_refused():
    client, _ = make()
    design, _ = start(client)

    assert client.post("/api/requests", json=contact(design)).status_code == 401


def test_production_refuses_to_start_without_supabase():
    with pytest.raises(RuntimeError):
        create_app(Settings(environment="production", supabase_url="", supabase_secret_key=""))


# ---------------------------------------------------------------- Supabase adapter

def supabase_with(handler):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return SupabaseStore(http, "https://ref.supabase.co", "sb_secret_test")


def test_supabase_store_sends_the_secret_key_and_filters_updates_by_revision():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=[{"id": "x"}])

    saved = supabase_with(handler).update_draft("d1", 3, {"revision": 4}, datetime.now(timezone.utc))

    assert saved is True
    request = seen[0]
    assert request.method == "PATCH"
    assert request.headers["apikey"] == "sb_secret_test"
    assert request.url.path == "/rest/v1/designs"
    assert request.url.params["draft_revision"] == "eq.3"
    assert request.url.params["state"] == "eq.draft"
    assert json.loads(request.content)["draft_revision"] == 4


def test_supabase_store_reports_a_lost_race_as_not_saved():
    assert supabase_with(lambda r: httpx.Response(200, json=[])).update_draft(
        "d1", 3, {"revision": 4}, datetime.now(timezone.utc)) is False


def test_supabase_store_maps_rule_errors_from_the_submit_function():
    store = supabase_with(lambda r: httpx.Response(400, json={"code": "P0001", "message": "revision_conflict"}))

    with pytest.raises(StoreError) as caught:
        store.submit("d1", "h", 1, Contact("a", "1234567", "a@b.co", None), "k" * 24)
    assert caught.value.reason == "revision_conflict"


def test_supabase_outage_is_reported_as_503_and_never_leaks_details():
    def handler(request):
        raise httpx.ConnectError("db.internal:5432 refused")

    client, _ = make(store=supabase_with(handler))
    response = client.post("/api/designs", json=NEW)

    assert response.status_code == 503
    assert "5432" not in response.text
    with pytest.raises(StoreUnavailable):
        supabase_with(handler).get_draft("d1")
