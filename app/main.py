from __future__ import annotations
import hmac
import hashlib
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
from arq import create_pool
from arq.connections import RedisSettings

from app.config import settings
from app.database import engine
from app.models import Base

# Setup standard logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("lightify.api")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize database tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    # Initialize Redis pool to enqueue background tasks
    # Using app.state is the recommended FastAPI way to handle global state.
    app.state.redis_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    logger.info("Redis connection pool initialized.")
    yield
    if hasattr(app.state, "redis_pool") and app.state.redis_pool:
        await app.state.redis_pool.close()
        logger.info("Redis connection pool closed.")
    await engine.dispose()

app = FastAPI(title="Mini-Mergify", lifespan=lifespan)

def verify_signature(payload_body: bytes, signature_header: str | None) -> bool:
    """Verify that the payload was sent from GitHub."""
    if not signature_header:
        logger.warning("Missing X-Hub-Signature-256 header.")
        return False
    
    hash_object = hmac.new(
        settings.github_webhook_secret.encode("utf-8"), 
        msg=payload_body, 
        digestmod=hashlib.sha256
    )
    expected_signature = "sha256=" + hash_object.hexdigest()
    is_valid = hmac.compare_digest(expected_signature, signature_header)
    if not is_valid:
        logger.warning("HMAC signature verification failed.")
    return is_valid

@app.post("/webhooks/github")
async def github_webhook(request: Request) -> JSONResponse:
    """
    Webhook ingestion endpoint.
    Must respond as quickly as possible (non-blocking).
    """
    payload_body = await request.body()
    signature_header = request.headers.get("X-Hub-Signature-256")
    
    if not verify_signature(payload_body, signature_header):
        raise HTTPException(status_code=401, detail="Invalid signature")

    event_type = request.headers.get("X-GitHub-Event")
    logger.info(f"Received GitHub webhook event: {event_type}")
    
    # We only care about PR events for this orchestrator
    if event_type == "pull_request":
        payload = await request.json()
        action = payload.get("action")
        pr_number = payload.get("pull_request", {}).get("number")
        logger.info(f"Processing pull request event with action: {action} (PR #{pr_number})")
        
        # We only process certain actions (opened, synchronize, labeled)
        if action in ["opened", "synchronize", "labeled"]:
            redis_pool = getattr(request.app.state, "redis_pool", None)
            if redis_pool is not None:
                # Push task to arq
                await redis_pool.enqueue_job("handle_webhook_event", payload)
                logger.info(f"Enqueued handle_webhook_event task for PR #{pr_number}")
            else:
                logger.error("Redis pool not found in app.state. Task could not be enqueued.")

    # 202 Accepted means we received it and will process it asynchronously
    return JSONResponse(status_code=202, content={"message": "Accepted for processing"})
