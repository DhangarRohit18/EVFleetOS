"""Health check endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import ChargingStation, Delivery, User, Vehicle
from app.db.session import get_db

router = APIRouter(tags=["Health"])


@router.get("/health", summary="Health and database readiness probe")
def health_check(db: Session = Depends(get_db)) -> dict[str, object]:
    settings = get_settings()
    db.execute(text("SELECT 1"))
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.app_env,
        "counts": {
            "users": db.scalar(select(func.count(User.id))) or 0,
            "vehicles": db.scalar(select(func.count(Vehicle.id))) or 0,
            "deliveries": db.scalar(select(func.count(Delivery.id))) or 0,
            "charging_stations": db.scalar(select(func.count(ChargingStation.id))) or 0,
        },
    }
