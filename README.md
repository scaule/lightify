# Lightify — Mini-Mergify Webhook Orchestrator

> [!WARNING]  
> **This project is for testing purposes only.**  
> It was created specifically to test Mergify integration and workflows. Do not deploy or use this code in a production environment.

This project is a lightweight pull request orchestrator ("Mini-Mergify") based on GitHub webhooks. It manages an automatic merge queue for repository pull requests, ensuring required conditions (labels, CI) are satisfied before merging.

---

## 🚀 How It Works

The orchestrator follows a decoupled asynchronous workflow to validate and merge Pull Requests:

```mermaid
graph TD
    A[GitHub Pull Request Event] -->|POST /webhooks/github| B(FastAPI Endpoint)
    B -->|HMAC-SHA256 Signature Verification| C{Signature valid?}
    C -->|No| D[Return 401 Unauthorized]
    C -->|Yes| E[Enqueue event in Redis via arq]
    E --> F(arq Worker)
    F -->|Analyze payload| G{Is 'automerge' label & 'test-python' CI valid?}
    G -->|No| H[Ignore event]
    G -->|Yes| I[Save to PostgreSQL merge queue]
    I --> J(Process Queue Job)
    J -->|Sequential dequeue SKIP LOCKED| K[GitHub API Call: Merge PR]
    K -->|Success| L[Status 'merged' & Trigger next]
    K -->|Failure| M[Status 'failed']
```

### 1. Webhook Ingestion
The application exposes a `/webhooks/github` endpoint (FastAPI) to ingest pull request events (`opened`, `synchronize`, `labeled`).
* Each request is securely validated by comparing the `X-Hub-Signature-256` header with the shared secret (`GITHUB_WEBHOOK_SECRET`) using HMAC-SHA256.

### 2. Validation & Enqueuing
Once the request is accepted, the `arq` worker analyzes the PR metadata:
* It must have the `automerge` label.
* The branch CI status (`check-runs`) must be `success` for the check named `test-python`.

If these criteria are met, the PR is inserted into the PostgreSQL `merge_queue` table with an initial status of `queued`.

### 3. Sequential Processing
Queue processing is handled robustly to prevent conflicts:
* The worker fetches the oldest queued PR using row locking with `SKIP LOCKED` (`SELECT FOR UPDATE SKIP LOCKED`), preventing multiple workers from processing the same PR simultaneously.
* The status is updated to `processing` to release the database transaction quickly.
* A `PUT /repos/{repo}/pulls/{pr_number}/merge` request is sent asynchronously to the GitHub API via `httpx`.
* The final status of the PR in the queue is updated to `merged` or `failed`.

---

## 🛠️ Tech Stack

* **API Framework:** FastAPI (Python >= 3.14)
* **Background Tasks:** arq (Redis-backed)
* **Database:** PostgreSQL (to persist and queue pull requests)
* **ORM:** SQLAlchemy (with `asyncpg` async driver)
* **HTTP Client:** httpx (non-blocking GitHub API requests)
* **Containerization:** Docker & Docker Compose

---

## ⚙️ Configuration & Setup

### Environment Variables
Configure the following variables in your environment or within the `docker-compose.yml` file:
* `DATABASE_URL`: PostgreSQL connection URL (e.g. `postgresql+asyncpg://lightify_user:lightify_password@db:5432/lightify_db`).
* `REDIS_URL`: Redis connection URL (e.g. `redis://redis:6379/0`).
* `GITHUB_WEBHOOK_SECRET`: The shared secret configured on the GitHub webhook to validate signatures.
* `GITHUB_INSTALLATION_ID`: The installation ID or token used to authenticate with the GitHub API (simplified for this demo).

### Running with Docker Compose
To build and start all services (FastAPI, Redis, PostgreSQL, and the arq worker):

```bash
docker compose up --build
```

### Running Tests
To run the test suite (pytest):

```bash
pytest
```
