from fastapi import FastAPI

from app.config import settings
from app.routers.auth import router as auth_router
from app.routers.customers import router as customers_router

app = FastAPI(title=settings.app_name, version="0.2.0")
app.include_router(auth_router, prefix=settings.api_prefix)
app.include_router(customers_router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}
