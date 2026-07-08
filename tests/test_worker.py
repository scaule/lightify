import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.worker import handle_webhook_event, process_queue, startup, shutdown
from app.models import MergeQueue
from app.github_client import GitHubClient

@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_no_automerge(mock_session_local):
    # Setup
    ctx = {"redis": AsyncMock()}
    payload = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 1,
            "head": {"sha": "sha123"},
            "labels": [{"name": "some-other-label"}]
        }
    }

    # Execute
    await handle_webhook_event(ctx, payload)

    # Assertions
    mock_session_local.assert_not_called()
    ctx["redis"].enqueue_job.assert_not_called()


@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_ci_failed(mock_session_local):
    # Setup
    mock_client = AsyncMock()
    mock_client.check_ci_status.return_value = False
    
    ctx = {"redis": AsyncMock(), "github_client": mock_client}
    payload = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 1,
            "head": {"sha": "sha123"},
            "labels": [{"name": "automerge"}]
        }
    }

    # Execute
    await handle_webhook_event(ctx, payload)

    # Assertions
    mock_client.check_ci_status.assert_called_once_with("owner/repo", "sha123")
    mock_session_local.assert_not_called()
    ctx["redis"].enqueue_job.assert_not_called()
    # Shared client should not be closed inside the job
    mock_client.close.assert_not_called()


@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_success_new_pr(mock_session_local):
    # Setup
    mock_client = AsyncMock()
    mock_client.check_ci_status.return_value = True
    
    ctx = {"redis": AsyncMock(), "github_client": mock_client}
    payload = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 1,
            "head": {"sha": "sha123"},
            "labels": [{"name": "automerge"}]
        }
    }

    # Mock DB Session
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.add = MagicMock()
    mock_session_local.return_value = mock_session
    
    # Mock database query showing PR is not in the queue
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = None
    mock_session.execute.return_value = mock_result

    # Execute
    await handle_webhook_event(ctx, payload)

    # Assertions
    mock_client.check_ci_status.assert_called_once_with("owner/repo", "sha123")
    mock_session.add.assert_called_once()
    mock_session.commit.assert_called_once()
    ctx["redis"].enqueue_job.assert_called_once_with("process_queue")
    mock_client.close.assert_not_called()


@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_process_queue_empty(mock_session_local):
    # Setup
    ctx = {"redis": AsyncMock()}
    mock_session = AsyncMock()
    mock_session.__aenter__.return_value = mock_session
    mock_session.begin = MagicMock()
    mock_session.begin.return_value = AsyncMock()
    mock_session_local.return_value = mock_session
    
    # Mock execute inside transaction
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = None
    mock_session.execute.return_value = mock_result

    # Execute
    await process_queue(ctx)

    # Assertions
    ctx["redis"].enqueue_job.assert_not_called()


@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_process_queue_success(mock_session_local):
    # Setup
    mock_client = AsyncMock()
    mock_client.merge_pr.return_value = True
    
    ctx = {"redis": AsyncMock(), "github_client": mock_client}
    
    # Mocking Database Session 1 (fetching/locking) and Session 2 (recording result)
    mock_session1 = AsyncMock()
    mock_session1.__aenter__.return_value = mock_session1
    mock_session1.begin = MagicMock()
    mock_session1.begin.return_value = AsyncMock()
    
    mock_session2 = AsyncMock()
    mock_session2.__aenter__.return_value = mock_session2
    mock_session2.begin = MagicMock()
    mock_session2.begin.return_value = AsyncMock()
    
    mock_session_local.side_effect = [mock_session1, mock_session2]

    # Mock the queued item returned in Session 1
    mock_pr = MergeQueue(id=42, repo_name="owner/repo", pr_number=123, status="queued")
    mock_result1 = MagicMock()
    mock_result1.scalars.return_value.first.return_value = mock_pr
    mock_session1.execute.return_value = mock_result1

    # Mock the item fetched for update in Session 2
    mock_result2 = MagicMock()
    mock_result2.scalars.return_value.first.return_value = mock_pr
    mock_session2.execute.return_value = mock_result2

    # Execute
    await process_queue(ctx)

    # Assertions
    assert mock_pr.status == "merged"
    mock_client.merge_pr.assert_called_once_with("owner/repo", 123)
    mock_client.close.assert_not_called()
    ctx["redis"].enqueue_job.assert_called_once_with("process_queue")


@pytest.mark.asyncio
@patch("app.worker.AsyncSessionLocal")
async def test_process_queue_failure(mock_session_local):
    # Setup
    mock_client = AsyncMock()
    mock_client.merge_pr.return_value = False
    
    ctx = {"redis": AsyncMock(), "github_client": mock_client}
    
    # Mocking Database Session 1 and Session 2
    mock_session1 = AsyncMock()
    mock_session1.__aenter__.return_value = mock_session1
    mock_session1.begin = MagicMock()
    mock_session1.begin.return_value = AsyncMock()
    
    mock_session2 = AsyncMock()
    mock_session2.__aenter__.return_value = mock_session2
    mock_session2.begin = MagicMock()
    mock_session2.begin.return_value = AsyncMock()
    
    mock_session_local.side_effect = [mock_session1, mock_session2]

    # Mock the queued item returned in Session 1
    mock_pr = MergeQueue(id=42, repo_name="owner/repo", pr_number=123, status="queued")
    mock_result1 = MagicMock()
    mock_result1.scalars.return_value.first.return_value = mock_pr
    mock_session1.execute.return_value = mock_result1

    # Mock the item fetched for update in Session 2
    mock_result2 = MagicMock()
    mock_result2.scalars.return_value.first.return_value = mock_pr
    mock_session2.execute.return_value = mock_result2

    # Execute
    await process_queue(ctx)

    # Assertions
    assert mock_pr.status == "failed"
    mock_client.merge_pr.assert_called_once_with("owner/repo", 123)
    mock_client.close.assert_not_called()
    
    # Verification: even on failure, process_queue should still schedule next job
    ctx["redis"].enqueue_job.assert_called_once_with("process_queue")


@pytest.mark.asyncio
async def test_github_client_context_manager():
    with patch("httpx.AsyncClient") as mock_http_client_class:
        mock_http_client = AsyncMock()
        mock_http_client_class.return_value = mock_http_client
        
        async with GitHubClient() as client:
            assert client.client == mock_http_client
        
        # Verify that __aexit__ calls close / aclose
        mock_http_client.aclose.assert_called_once()
