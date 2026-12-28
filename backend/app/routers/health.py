from fastapi import APIRouter

from app.auth.personal_deployment import deployment_label

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "deployment": deployment_label()}
