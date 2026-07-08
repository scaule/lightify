import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.worker import handle_webhook_event, process_queue
from app.models import MergeQueue

@pytest.mark.asyncio
@patch("app.worker.GitHubClient")
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_no_automerge(mock_session_local, mock_github_client_class):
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
    mock_github_client_class.assert_not_called()
    mock_session_local.assert_not_called()
    ctx["redis"].enqueue_job.assert_not_called()


@pytest.mark.asyncio
@patch("app.worker.GitHubClient")
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_ci_failed(mock_session_local, mock_github_client_class):
    # Setup
    ctx = {"redis": AsyncMock()}
    payload = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 1,
            "head": {"sha": "sha123"},
            "labels": [{"name": "automerge"}]
        }
    }

    mock_client = AsyncMock()
    mock_client.check_ci_status.return_value = False
    mock_github_client_class.return_value = mock_client

    # Execute
    await handle_webhook_event(ctx, payload)

    # Assertions
    mock_client.check_ci_status.assert_called_once_with("owner/repo", "sha123")
    mock_session_local.assert_not_called()
    ctx["redis"].enqueue_job.assert_not_called()
    mock_client.close.assert_called_once()


@pytest.mark.asyncio
@patch("app.worker.GitHubClient")
@patch("app.worker.AsyncSessionLocal")
async def test_handle_webhook_event_success_new_pr(mock_session_local, mock_github_client_class):
    # Setup
    ctx = {"redis": AsyncMock()}
    payload = {
        "repository": {"full_name": "owner/repo"},
        "pull_request": {
            "number": 1,
            "head": {"sha": "sha123"},
            "labels": [{"name": "automerge"}]
        }
    }

    mock_client = AsyncMock()
    mock_client.check_ci_status.return_value = True
    mock_github_client_class.return_value = mock_client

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
    mock_client.close.assert_called_once()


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
@patch("app.worker.GitHubClient")
@patch("app.worker.AsyncSessionLocal")
async def test_process_queue_success(mock_session_local, mock_github_client_class):
    # Setup
    ctx = {"redis": AsyncMock()}
    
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

    # Mock GitHub Client merge success
    mock_client = AsyncMock()
    mock_client.merge_pr.return_value = True
    mock_github_client_class.return_value = mock_client

    # Execute
    await process_queue(ctx)

    # Assertions
    # Session 1 changed status to processing
    assert mock_pr.status == "merged"  # Final state is merged (since session 2 updates it to merged)
    mock_client.merge_pr.assert_called_once_with("owner/repo", 123)
    mock_client.close.assert_called_once()
    
    # Check that another run was enqueued because it succeeded
    ctx["redis"].enqueue_job.assert_called_once_with("process_queue")
