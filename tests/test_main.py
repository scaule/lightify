import pytest
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock
from app.main import app, verify_signature
from app.config import settings
import hmac
import hashlib
import json

client = TestClient(app)

def test_verify_signature_valid():
    payload = b'{"action": "opened"}'
    secret = settings.github_webhook_secret.encode("utf-8")
    hash_obj = hmac.new(secret, msg=payload, digestmod=hashlib.sha256)
    signature = "sha256=" + hash_obj.hexdigest()
    
    assert verify_signature(payload, signature) is True

def test_verify_signature_invalid():
    payload = b'{"action": "opened"}'
    assert verify_signature(payload, "sha256=invalidhash") is False

def test_webhook_invalid_signature():
    response = client.post(
        "/webhooks/github",
        json={"action": "opened"},
        headers={"X-Hub-Signature-256": "sha256=invalid"}
    )
    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid signature"}

def test_webhook_valid_signature_non_pr_event():
    # Test that non PR events are just accepted and ignored
    payload = json.dumps({"action": "opened"}).encode("utf-8")
    secret = settings.github_webhook_secret.encode("utf-8")
    hash_obj = hmac.new(secret, msg=payload, digestmod=hashlib.sha256)
    signature = "sha256=" + hash_obj.hexdigest()
    
    response = client.post(
        "/webhooks/github",
        content=payload,
        headers={
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": "push"
        }
    )
    assert response.status_code == 202
    assert response.json() == {"message": "Accepted for processing"}

def test_webhook_valid_pr_event():
    # Mock redis pool on app.state to verify enqueuing
    mock_redis = AsyncMock()
    app.state.redis_pool = mock_redis
    
    payload = json.dumps({
        "action": "opened",
        "pull_request": {"number": 42}
    }).encode("utf-8")
    secret = settings.github_webhook_secret.encode("utf-8")
    hash_obj = hmac.new(secret, msg=payload, digestmod=hashlib.sha256)
    signature = "sha256=" + hash_obj.hexdigest()
    
    response = client.post(
        "/webhooks/github",
        content=payload,
        headers={
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": "pull_request"
        }
    )
    assert response.status_code == 202
    assert response.json() == {"message": "Accepted for processing"}
    mock_redis.enqueue_job.assert_called_once()
    
    # Cleanup
    app.state.redis_pool = None
