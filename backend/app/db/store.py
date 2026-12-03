"""Persistence for customer drafts and quotation requests.

Two implementations share one small interface: `SupabaseStore` talks to the Supabase Data API with
the project's secret key (backend only, never sent to the browser), and `InMemoryStore` keeps the
same rules in process memory for tests and for local runs without Supabase credentials.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import httpx

# Messages raised by public.submit_design_request (see the migration); each maps to an HTTP status.
DRAFT_NOT_FOUND = "draft_not_found"
REVISION_CONFLICT = "revision_conflict"
IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"


class StoreError(Exception):
    """A rule the database enforces was not met. `reason` is one of the constants above."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class StoreUnavailable(Exception):
    """The database could not be reached or answered unexpectedly. Safe to retry."""


@dataclass(frozen=True)
class DraftRow:
    state: str
    draft: dict | None
    draft_revision: int
    session_token_hash: str | None
    expires_at: datetime | None


@dataclass(frozen=True)
class Contact:
    customer_name: str
    phone: str
    email: str
    customer_notes: str | None


@dataclass(frozen=True)
class Submission:
    request_id: str
    reference: str


class DraftStore(Protocol):
    kind: str

    def create_draft(self, design_id: str, draft: dict, token_hash: str, expires_at: datetime) -> None: ...

    def get_draft(self, design_id: str) -> DraftRow | None: ...

    def update_draft(self, design_id: str, expected_revision: int, draft: dict, expires_at: datetime) -> bool:
        """Saves `draft` (whose `revision` is the new revision) only if the stored revision is still
        `expected_revision`. Returns False when another save got there first."""

    def submit(self, design_id: str, token_hash: str, revision: int, contact: Contact,
               idempotency_key: str) -> Submission: ...


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class SupabaseStore:
    kind = "supabase"

    def __init__(self, http: httpx.Client, url: str, secret_key: str, timeout: float = 10.0):
        self._http = http
        self._base = url.rstrip("/") + "/rest/v1"
        self._headers = {"apikey": secret_key, "Content-Type": "application/json"}
        self._timeout = timeout

    def _call(self, method: str, path: str, *, params: dict | None = None, json: object = None,
              prefer: str | None = None) -> httpx.Response:
        headers = dict(self._headers)
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = self._http.request(method, self._base + path, params=params, json=json,
                                          headers=headers, timeout=self._timeout)
        except httpx.HTTPError as error:
            raise StoreUnavailable("database unreachable") from error
        return response

    @staticmethod
    def _require_ok(response: httpx.Response) -> None:
        if response.is_error:
            # The response body may echo row data; keep it out of the exception text.
            raise StoreUnavailable(f"database answered {response.status_code}")

    def create_draft(self, design_id: str, draft: dict, token_hash: str, expires_at: datetime) -> None:
        response = self._call("POST", "/designs", prefer="return=minimal", json={
            "id": design_id,
            "origin": "customer",
            "draft": draft,
            "draft_revision": draft["revision"],
            "session_token_hash": token_hash,
            "expires_at": expires_at.isoformat(),
        })
        self._require_ok(response)

    def get_draft(self, design_id: str) -> DraftRow | None:
        response = self._call("GET", "/designs", params={
            "id": f"eq.{design_id}",
            "select": "state,draft,draft_revision,session_token_hash,expires_at",
        })
        self._require_ok(response)
        rows = response.json()
        if not rows:
            return None
        row = rows[0]
        return DraftRow(row["state"], row["draft"], row["draft_revision"], row["session_token_hash"],
                        _parse_time(row["expires_at"]))

    def update_draft(self, design_id: str, expected_revision: int, draft: dict, expires_at: datetime) -> bool:
        response = self._call("PATCH", "/designs", prefer="return=representation", params={
            "id": f"eq.{design_id}",
            "state": "eq.draft",
            "draft_revision": f"eq.{expected_revision}",
            "select": "id",
        }, json={"draft": draft, "draft_revision": draft["revision"], "expires_at": expires_at.isoformat()})
        self._require_ok(response)
        return len(response.json()) == 1

    def submit(self, design_id: str, token_hash: str, revision: int, contact: Contact,
               idempotency_key: str) -> Submission:
        response = self._call("POST", "/rpc/submit_design_request", json={
            "p_design_id": design_id,
            "p_token_hash": token_hash,
            "p_revision": revision,
            "p_customer_name": contact.customer_name,
            "p_phone": contact.phone,
            "p_email": contact.email,
            "p_customer_notes": contact.customer_notes,
            "p_idempotency_key": idempotency_key,
        })
        if response.status_code == 400:
            message = (response.json() or {}).get("message") if response.content else None
            if message in (DRAFT_NOT_FOUND, REVISION_CONFLICT, IDEMPOTENCY_KEY_REUSED):
                raise StoreError(message)
        self._require_ok(response)
        rows = response.json()
        if not rows:
            raise StoreUnavailable("submission returned no row")
        return Submission(str(rows[0]["request_id"]), rows[0]["reference"])


class InMemoryStore:
    """Same rules as the database, for tests and credential-less local runs. Not durable."""

    kind = "memory"

    def __init__(self) -> None:
        self.designs: dict[str, dict] = {}
        self.requests: dict[str, dict] = {}  # by idempotency key
        self._sequence = 0

    def create_draft(self, design_id: str, draft: dict, token_hash: str, expires_at: datetime) -> None:
        self.designs[design_id] = {"state": "draft", "draft": draft, "draft_revision": draft["revision"],
                                   "session_token_hash": token_hash, "expires_at": expires_at}

    def get_draft(self, design_id: str) -> DraftRow | None:
        row = self.designs.get(design_id)
        return DraftRow(**row) if row else None

    def update_draft(self, design_id: str, expected_revision: int, draft: dict, expires_at: datetime) -> bool:
        row = self.designs.get(design_id)
        if not row or row["state"] != "draft" or row["draft_revision"] != expected_revision:
            return False
        row.update(draft=draft, draft_revision=draft["revision"], expires_at=expires_at)
        return True

    def submit(self, design_id: str, token_hash: str, revision: int, contact: Contact,
               idempotency_key: str) -> Submission:
        existing = self.requests.get(idempotency_key)
        if existing:
            if existing["design_id"] != design_id:
                raise StoreError(IDEMPOTENCY_KEY_REUSED)
            return existing["submission"]
        row = self.designs.get(design_id)
        if (not row or row["state"] != "draft" or row["session_token_hash"] != token_hash
                or row["expires_at"] < datetime.now(timezone.utc)):
            raise StoreError(DRAFT_NOT_FOUND)
        if row["draft_revision"] != revision:
            raise StoreError(REVISION_CONFLICT)
        self._sequence += 1
        submission = Submission(f"request-{self._sequence}", f"QR-{datetime.now().year}-{self._sequence:05d}")
        self.requests[idempotency_key] = {"design_id": design_id, "submission": submission, "contact": contact,
                                          "version": row["draft"]}
        row.update(state="submitted", draft=None, session_token_hash=None, expires_at=None)
        return submission
