from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.schemas.response import ApiResponse

router = APIRouter()


class HealthStatus(BaseModel):
    status: str
    environment: str
    # Where drafts and requests are saved: "supabase", or "memory" (not durable).
    storage: str


@router.get("/health", response_model=ApiResponse[HealthStatus])
def health(request: Request) -> ApiResponse[HealthStatus]:
    environment = request.app.state.settings.environment
    return ApiResponse(success=True, data=HealthStatus(status="ok", environment=environment,
                                                       storage=request.app.state.store.kind))
