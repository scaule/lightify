from __future__ import annotations
import httpx
from app.config import settings

class GitHubClient:
    """
    Async client for GitHub API interactions.
    Trade-off: Instead of using a heavy GitHub library (like PyGithub which is synchronous), 
    we use httpx directly to ensure fully non-blocking IO.
    """
    def __init__(self) -> None:
        # In a real app, we would generate a JWT using GITHUB_APP_ID and GITHUB_PRIVATE_KEY,
        # then create an installation token. For simplicity, we assume we have a valid token or 
        # just mock the auth headers here if testing locally.
        self.base_url = "https://api.github.com"
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "Authorization": f"Bearer {settings.github_installation_id}" # Simplified for this demo
        }
        self.client = httpx.AsyncClient(headers=self.headers, base_url=self.base_url)

    async def get_pr_labels(self, repo: str, pr_number: int) -> list[str]:
        """Fetch labels for a given PR."""
        response = await self.client.get(f"/repos/{repo}/issues/{pr_number}")
        response.raise_for_status()
        data = response.json()
        return [label["name"] for label in data.get("labels", [])]

    async def check_ci_status(self, repo: str, head_sha: str) -> bool:
        """
        Check if CI checks are successful for a given commit SHA.
        Looks at the combined status or check suites.
        """
        response = await self.client.get(f"/repos/{repo}/commits/{head_sha}/check-runs")
        response.raise_for_status()
        runs = response.json().get("check_runs", [])
        
        # If no runs, maybe it's green by default or pending. We'll require at least one success for "test-python"
        for run in runs:
            if run.get("name") == "test-python" and run.get("conclusion") == "success":
                return True
        return False

    async def merge_pr(self, repo: str, pr_number: int) -> bool:
        """
        Attempt to merge a PR.
        Returns True if successful.
        """
        response = await self.client.put(f"/repos/{repo}/pulls/{pr_number}/merge")
        return response.status_code == 200

    async def close(self) -> None:
        await self.client.aclose()

    async def __aenter__(self) -> "GitHubClient":
        return self

    async def __aexit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        await self.close()
