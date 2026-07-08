from typing import Any
import asyncio
import logging
from arq.connections import RedisSettings
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import MergeQueue
from app.github_client import GitHubClient

logger = logging.getLogger("lightify.worker")

async def handle_webhook_event(ctx: dict[str, Any], payload: dict[str, Any]) -> None:
    """
    Analyzes the PR webhook payload.
    If the PR has the 'automerge' label and CI is green, it gets queued.
    """
    repo_name = payload["repository"]["full_name"]
    pr_number = payload["pull_request"]["number"]
    head_sha = payload["pull_request"]["head"]["sha"]
    labels = [label["name"] for label in payload["pull_request"]["labels"]]

    if "automerge" not in labels:
        logger.info(f"PR {pr_number} in {repo_name} missing automerge label. Skipping.")
        return

    # Connection pooling optimization: use client from ctx if available
    client = ctx.get("github_client")
    should_close = False
    if client is None:
        client = GitHubClient()
        should_close = True

    try:
        ci_success = await client.check_ci_status(repo_name, head_sha)
        if not ci_success:
            logger.warning(f"PR {pr_number} in {repo_name} failed CI check. Skipping.")
            return

        # Both conditions met (automerge + CI green), enqueue in PostgreSQL
        async with AsyncSessionLocal() as session:
            # Check if it's already queued to avoid duplicates
            stmt = select(MergeQueue).where(
                MergeQueue.repo_name == repo_name,
                MergeQueue.pr_number == pr_number,
                MergeQueue.status == "queued"
            )
            existing = (await session.execute(stmt)).scalars().first()
            
            if not existing:
                new_entry = MergeQueue(repo_name=repo_name, pr_number=pr_number, status="queued")
                session.add(new_entry)
                await session.commit()
                logger.info(f"PR {pr_number} in {repo_name} added to merge queue.")
                
                # Trigger the queue processing
                await ctx["redis"].enqueue_job("process_queue")
            else:
                logger.info(f"PR {pr_number} in {repo_name} is already in the queue.")
    finally:
        if should_close:
            await client.close()

async def process_queue(ctx: dict[str, Any]) -> None:
    """
    Reads the oldest queued PR and attempts to merge it.
    To avoid long-lived DB transactions during external API calls, we:
    1. Lock and fetch the oldest queued PR using SKIP LOCKED.
    2. Change its status to 'processing' and commit the transaction immediately.
    3. Make the external HTTP call to GitHub to merge the PR.
    4. Update the final status to 'merged' or 'failed' in a new transaction.
    """
    pr_id = None
    repo_name = None
    pr_number = None

    async with AsyncSessionLocal() as session:
        async with session.begin():
            stmt = (
                select(MergeQueue)
                .where(MergeQueue.status == "queued")
                .order_by(MergeQueue.created_at.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            result = await session.execute(stmt)
            pr_to_merge = result.scalars().first()

            if not pr_to_merge:
                logger.info("Queue is empty. Nothing to merge.")
                return

            pr_id = pr_to_merge.id
            repo_name = pr_to_merge.repo_name
            pr_number = pr_to_merge.pr_number
            pr_to_merge.status = "processing"

    # Connection pooling optimization: use client from ctx if available
    client = ctx.get("github_client")
    should_close = False
    if client is None:
        client = GitHubClient()
        should_close = True

    success = False
    try:
        success = await client.merge_pr(repo_name, pr_number)
    except Exception as e:
        logger.error(f"Error merging PR {pr_number} in {repo_name}: {e}", exc_info=True)
    finally:
        if should_close:
            await client.close()

    async with AsyncSessionLocal() as session:
        async with session.begin():
            stmt = select(MergeQueue).where(MergeQueue.id == pr_id)
            result = await session.execute(stmt)
            pr = result.scalars().first()
            if pr:
                pr.status = "merged" if success else "failed"
                if success:
                    logger.info(f"Successfully merged PR {pr_number} in {repo_name}.")
                else:
                    logger.error(f"Failed to merge PR {pr_number} in {repo_name}.")

    # Always trigger process_queue to check for other pending jobs.
    # This ensures that even if one PR merge fails, the queue flow continues.
    await ctx["redis"].enqueue_job("process_queue")

async def startup(ctx: dict[str, Any]) -> None:
    # Initialize a shared GitHubClient for connection pooling
    ctx["github_client"] = GitHubClient()
    logger.info("Worker startup: Initialized shared GitHubClient.")

async def shutdown(ctx: dict[str, Any]) -> None:
    if "github_client" in ctx:
        await ctx["github_client"].close()
        logger.info("Worker shutdown: Closed shared GitHubClient.")
    from app.database import engine
    await engine.dispose()
    logger.info("Worker shutdown: Database engine disposed.")

class WorkerSettings:
    """
    Settings for the arq worker.
    """
    functions = [handle_webhook_event, process_queue]
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    on_startup = startup
    on_shutdown = shutdown
