"""EV FleetOS FastAPI unified backend application."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.auth import router as auth_router
from app.api.routes.bot_bridge import router as bot_bridge_router
from app.api.routes.deliveries import router as deliveries_router
from app.api.routes.health import router as health_router
from app.api.routes.ml import router as ml_router
from app.api.routes.operations import router as operations_router
from app.api.routes.optimization import router as optimization_router
from app.api.routes.qr_sync import router as qr_sync_router
from app.api.routes.stations_drivers import drivers_router, stations_router
from app.api.routes.vehicles import router as vehicles_router
from app.core.config import get_settings
from app.db.init_db import init_db
from app.db.seed import run_seed


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.auto_init_db:
        init_db()
    if settings.auto_seed_on_startup:
        run_seed(reset=False)
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description=(
            "Unified Input-Processing-Output (IPO) backend for sustainable EV fleet "
            "scheduling, charging optimization, offline-first driver sync, and multi-channel dispatch."
        ),
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=r"^(chrome-extension|extension)://[a-z0-9-]+$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(vehicles_router)
    application.include_router(deliveries_router)
    application.include_router(stations_router)
    application.include_router(drivers_router)
    application.include_router(optimization_router)
    application.include_router(qr_sync_router)
    application.include_router(operations_router)
    application.include_router(bot_bridge_router)
    application.include_router(ml_router)
    return application


app = create_app()
