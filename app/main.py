import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.api.router import api_router
from app.database.session import SessionLocal
from app.services import marketing_campaign_service, marketing_notification_service


@asynccontextmanager
async def lifespan(_: FastAPI):
    worker = None
    campaign_worker = None
    multichannel_worker = None
    stop_campaigns = asyncio.Event()
    stop_multichannel = asyncio.Event()

    if settings.MARKETING_TELEGRAM_ENABLED and settings.TELEGRAM_BOT_TOKEN:
        worker = asyncio.create_task(
            marketing_notification_service.run_worker(SessionLocal)
        )
        campaign_worker = asyncio.create_task(
            marketing_campaign_service.run_worker(SessionLocal, stop_campaigns)
        )

    if settings.MARKETING_MULTICHANNEL_AUTOPUBLISH_ENABLED:
        from app.services import marketing_multichannel_service
        multichannel_worker = asyncio.create_task(
            marketing_multichannel_service.run_worker(SessionLocal, stop_multichannel)
        )

    yield

    if multichannel_worker:
        stop_multichannel.set()
        try:
            await asyncio.wait_for(multichannel_worker, timeout=20)
        except TimeoutError:
            pass

    if worker:
        worker.cancel()

    if campaign_worker:
        # Laisse finir l'envoi en cours ; au-delà, il est annulé et
        # la campagne passe en UNCERTAIN.
        stop_campaigns.set()

        try:
            await asyncio.wait_for(campaign_worker, timeout=20)
        except TimeoutError:
            pass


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
