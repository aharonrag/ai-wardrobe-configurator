import hashlib
import hmac
import secrets
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.catalog import example_v1 as catalog
from app.db.store import DraftRow, DraftStore, StoreUnavailable
from app.domain.design_factory import build_design, render
from app.domain.operations import DomainError, apply_operations, spec_of
from app.schemas.design import ApplyOperationsRequest, CreateDesignRequest, Design, Operation
from app.schemas.response import ApiResponse

router = APIRouter()

NOT_FOUND = "Design not found or expired. Start a new design."
CONFLICT = "The design changed in another tab or window. Reload the page to continue."
UNAVAILABLE = "Saving is unavailable right now. Please try again."


class DraftSession(BaseModel):
    design: Design
    # Shown once. The browser keeps it; the database stores only its SHA-256 hash.
    session_token: str


class DraftOperationsRequest(BaseModel):
    revision: int = Field(ge=1)
    operations: list[Operation] = Field(min_length=1, max_length=50)


class RestoreDraftRequest(BaseModel):
    revision: int = Field(ge=1)
    design: Design


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def session_token(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Missing session token")
    return token


def store_of(request: Request) -> DraftStore:
    return request.app.state.store


def expiry(request: Request) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=request.app.state.settings.draft_ttl_days)


def load_owned_draft(store: DraftStore, design_id: UUID, token: str) -> DraftRow:
    """The draft, if the token opens it. Every failure looks the same so ids cannot be probed."""
    try:
        row = store.get_draft(str(design_id))
    except StoreUnavailable as error:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from error
    if (row is None or row.state != "draft" or row.session_token_hash is None
            or not hmac.compare_digest(row.session_token_hash, hash_token(token))
            or (row.expires_at and row.expires_at < datetime.now(timezone.utc))):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return row


def save(request: Request, design_id: UUID, expected_revision: int, design: Design) -> Design:
    try:
        saved = store_of(request).update_draft(str(design_id), expected_revision,
                                               design.model_dump(mode="json"), expiry(request))
    except StoreUnavailable as error:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from error
    if not saved:
        raise HTTPException(status_code=409, detail=CONFLICT)
    return design


@router.get("/catalog", response_model=ApiResponse[dict])
def get_catalog() -> ApiResponse[dict]:
    return ApiResponse(success=True, data={
        "version": catalog.CATALOG_VERSION,
        "example_data": True,
        "limits_mm": catalog.LIMITS_MM,
        "materials": catalog.MATERIALS,
        "components": catalog.COMPONENTS,
        "accessories": catalog.ACCESSORIES,
        "templates": list(catalog.TEMPLATES),
    })


@router.post("/designs", response_model=ApiResponse[DraftSession])
def create_design(body: CreateDesignRequest, request: Request) -> ApiResponse[DraftSession]:
    """Starts an anonymous draft. It is saved in the database and reachable only with the token."""
    request.app.state.draft_limiter.check(request)
    design = build_design(body.wardrobe_type, body.dimensions_mm, body.material_selections, body.template)
    design = design.model_copy(update={"design_id": str(uuid4())})
    token = secrets.token_urlsafe(32)
    try:
        store_of(request).create_draft(design.design_id, design.model_dump(mode="json"), hash_token(token),
                                       expiry(request))
    except StoreUnavailable as error:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from error
    return ApiResponse(success=True, data=DraftSession(design=design, session_token=token))


@router.get("/designs/{design_id}", response_model=ApiResponse[Design])
def get_design(design_id: UUID, request: Request, authorization: str | None = Header(None)) -> ApiResponse[Design]:
    row = load_owned_draft(store_of(request), design_id, session_token(authorization))
    return ApiResponse(success=True, data=Design.model_validate(row.draft))


@router.post("/designs/{design_id}/operations", response_model=ApiResponse[Design])
def apply_draft_operations(design_id: UUID, body: DraftOperationsRequest, request: Request,
                           authorization: str | None = Header(None)) -> ApiResponse[Design]:
    """Applies a batch to the stored draft. `revision` is the one the client last saw."""
    row = load_owned_draft(store_of(request), design_id, session_token(authorization))
    if row.draft_revision != body.revision:
        raise HTTPException(status_code=409, detail=CONFLICT)
    try:
        design = apply_operations(Design.model_validate(row.draft), body.operations)
    except DomainError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return ApiResponse(success=True, data=save(request, design_id, body.revision, design))


@router.post("/designs/{design_id}/restore", response_model=ApiResponse[Design])
def restore_draft(design_id: UUID, body: RestoreDraftRequest, request: Request,
                  authorization: str | None = Header(None)) -> ApiResponse[Design]:
    """Undo: puts back an earlier state of this draft as a new revision."""
    row = load_owned_draft(store_of(request), design_id, session_token(authorization))
    if row.draft_revision != body.revision:
        raise HTTPException(status_code=409, detail=CONFLICT)
    if body.design.design_id != str(design_id):
        raise HTTPException(status_code=400, detail="That state belongs to another design")
    try:
        # Rebuild from the editable parts only, so client-sent geometry is never stored as is.
        design = render(replace(spec_of(body.design), revision=body.revision + 1))
    except DomainError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return ApiResponse(success=True, data=save(request, design_id, body.revision, design))


@router.post("/designs/operations", response_model=ApiResponse[Design])
def preview_design_operations(body: ApplyOperationsRequest) -> ApiResponse[Design]:
    """Stateless: applies a batch to a design the caller sends and saves nothing."""
    try:
        design = apply_operations(body.design, body.operations)
    except DomainError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return ApiResponse(success=True, data=design)
