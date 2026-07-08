from __future__ import annotations
import hmac
import hashlib
from typing import Any
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
from arq import create_pool
from arq.connections import RedisSettings

from app.config import settings
from app.database import engine
from app.models import Base

@asynccontextmanager
async def lifespan(app: FastAPI):
    global redis_pool
    # Initialize database tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    # Initialize Redis pool to enqueue background tasks
    # Trade-off: using a global pool is simpler for this scale.
    redis_pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    yield
    if redis_pool:
        await redis_pool.close()
    await engine.dispose()

app = FastAPI(title="Mini-Mergify", lifespan=lifespan)

# Global variable to hold the Redis pool for pushing tasks
redis_pool = None

def verify_signature(payload_body: bytes, signature_header: str | None) -> bool:
    """Verify that the payload was sent from GitHub."""
    if not signature_header:
        return False
    
    hash_object = hmac.new(
        settings.github_webhook_secret.encode("utf-8"), 
        msg=payload_body, 
        digestmod=hashlib.sha256
    )
    expected_signature = "sha256=" + hash_object.hexdigest()
    return hmac.compare_digest(expected_signature, signature_header)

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
    
    # We only care about PR events for this orchestrator
    if event_type == "pull_request":
        payload = await request.json()
        action = payload.get("action")
        
        # We only process certain actions (opened, synchronize, labeled)
        if action in ["opened", "synchronize", "labeled"]:
            if redis_pool is not None:
                # Push task to arq
                await redis_pool.enqueue_job("handle_webhook_event", payload)

    # 202 Accepted means we received it and will process it asynchronously
    return JSONResponse(status_code=202, content={"message": "Accepted for processing"})
