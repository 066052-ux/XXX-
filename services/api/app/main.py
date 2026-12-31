from fastapi import FastAPI

from app.config import settings
from app.routers.auth import router as auth_router
from app.routers.customers import router as customers_router
from app.routers.interactions import router as interactions_router
from app.routers.tasks import router as tasks_router
from app.routers.workbench import router as workbench_router
from app.routers.wecom import router as wecom_router
from app.routers.product_knowledge import router as product_knowledge_router

app = FastAPI(title=settings.app_name, version="0.7.3")
app.include_router(auth_router, prefix=settings.api_prefix)
app.include_router(customers_router, prefix=settings.api_prefix)
app.include_router(interactions_router, prefix=settings.api_prefix)
app.include_router(tasks_router, prefix=settings.api_prefix)
app.include_router(workbench_router, prefix=settings.api_prefix)
app.include_router(wecom_router, prefix=settings.api_prefix)
app.include_router(product_knowledge_router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "environment": settings.environment}
