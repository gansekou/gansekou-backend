import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.api.router import api_router
from app.database.session import SessionLocal
from app.services import marketing_notification_service


@asynccontextmanager
async def lifespan(_: FastAPI):
    worker = None

    if settings.MARKETING_TELEGRAM_ENABLED and settings.TELEGRAM_BOT_TOKEN:
        worker = asyncio.create_task(
            marketing_notification_service.run_worker(SessionLocal)
        )

    yield

    if worker:
        worker.cancel()


app = FastAPI(
    lifespan=lifespan,
    title=f"{settings.APP_NAME} API",
    version="1.0.0",
    description="Backend officiel de GANSEKOU",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/")
async def root():
    return {
        "message": "GANSEKOU Backend Online"
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "env": settings.APP_ENV
    }
