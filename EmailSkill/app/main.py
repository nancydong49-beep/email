from __future__ import annotations

from app.api.routes.email_orders import router as email_orders_router
from fastapi import FastAPI

from app.api.routes.excel_autofix import router as excel_router
from app.api.routes.health import router as health_router
from app.api.routes.mes_import import router as mes_router


def create_app() -> FastAPI:
    app = FastAPI(title="EmailSkill API", version="0.1.0")
    app.include_router(health_router)
    app.include_router(excel_router)
    app.include_router(email_orders_router)
    app.include_router(mes_router)
    return app


app = create_app()
