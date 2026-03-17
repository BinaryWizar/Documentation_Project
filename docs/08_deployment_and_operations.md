# 14. Deployment Architecture

## 14.1 Container Architecture

The system is deployed as a set of Docker containers orchestrated with Docker Compose (single-node) or Kubernetes (multi-node).

```
┌─────────────────────────────────────────────────────────────────┐
│                    Docker Compose Stack                          │
│                                                                  │
│  ┌───────────────┐  ┌───────────────┐  ┌─────────────────────┐ │
│  │  api           │  │  worker       │  │  redis              │ │
│  │  FastAPI +     │  │  Celery       │  │  Message broker     │ │
│  │  Uvicorn       │  │  Worker(s)    │  │  + result backend   │ │
│  │  Port: 8000    │  │  Concurrency:4│  │  Port: 6379         │ │
│  └───────┬───────┘  └───────┬───────┘  └──────────┬──────────┘ │
│          │                   │                      │            │
│          └───────────────────┴──────────────────────┘            │
│                              │                                   │
│  ┌───────────────────────────▼──────────────────────────────┐   │
│  │                   Shared Volume: /data                    │   │
│  │  /data/projects/   /data/vector_store/   /data/output/    │   │
│  └──────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

## 14.2 Docker Configuration

### Dockerfile

```dockerfile
FROM python:3.11-slim AS base

# System dependencies for Tree-sitter
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY src/ ./src/
COPY config/ ./config/

# Create data directory
RUN mkdir -p /data/projects /data/vector_store /data/output

EXPOSE 8000

# --- API server target ---
FROM base AS api
CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]

# --- Celery worker target ---
FROM base AS worker
CMD ["celery", "-A", "src.tasks.celery_app", "worker", "--loglevel=info", "--concurrency=4"]
```

### docker-compose.yml

```yaml
version: "3.9"

services:
  api:
    build:
      context: .
      target: api
    ports:
      - "8000:8000"
    env_file: .env
    volumes:
      - app-data:/data
    depends_on:
      - redis
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/api/v1/health"]
      interval: 30s
      timeout: 10s
      retries: 3

  worker:
    build:
      context: .
      target: worker
    env_file: .env
    volumes:
      - app-data:/data
    depends_on:
      - redis
    deploy:
      replicas: 2           # Scale workers independently

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"
    volumes:
      - redis-data:/data
    command: redis-server --appendonly yes

volumes:
  app-data:
  redis-data:
```

## 14.3 Cloud Deployment Reference Architecture

### AWS Deployment

```
┌──────────────────────────────────────────────────────────────────┐
│                         AWS VPC                                   │
│                                                                    │
│  ┌──────────────┐    ┌─────────────────┐    ┌──────────────────┐ │
│  │ ALB           │───▶│ ECS Fargate     │───▶│ ElastiCache      │ │
│  │ (Load        │    │ (API Service)   │    │ (Redis)          │ │
│  │  Balancer)   │    │ 2 tasks, 1 vCPU │    └──────────────────┘ │
│  └──────────────┘    │ 2 GB RAM each   │                         │
│                       └─────────────────┘    ┌──────────────────┐ │
│                                               │ ECS Fargate      │ │
│                       ┌─────────────────┐    │ (Worker Service) │ │
│                       │ S3 Bucket       │◀───│ 4 tasks, 2 vCPU │ │
│                       │ (Project data   │    │ 4 GB RAM each   │ │
│                       │  + Generated    │    │ (optional GPU)   │ │
│                       │  docs)          │    └──────────────────┘ │
│                       └─────────────────┘                         │
│                                                                    │
│                       ┌─────────────────┐                         │
│                       │ RDS PostgreSQL  │                         │
│                       │ (Metadata DB)   │                         │
│                       │ db.t3.micro     │                         │
│                       └─────────────────┘                         │
└──────────────────────────────────────────────────────────────────┘
```

### Estimated Cloud Costs (AWS)

| Resource | Spec | Monthly Cost |
|----------|------|-------------|
| ECS Fargate (API, 2 tasks) | 1 vCPU, 2 GB | ~$60 |
| ECS Fargate (Workers, 4 tasks) | 2 vCPU, 4 GB | ~$240 |
| ElastiCache (Redis) | cache.t3.micro | ~$15 |
| RDS (PostgreSQL) | db.t3.micro | ~$15 |
| S3 (storage) | 100 GB | ~$2 |
| ALB | Standard | ~$20 |
| **Total infrastructure** | | **~$352/month** |
| OpenAI API (usage-based) | ~500 repos/month | ~$100–500/month |

## 14.4 API Scaling Strategy

```
                    ┌─────────┐
                    │  Auto   │
                    │ Scaling │
                    └────┬────┘
                         │ monitors CPU/memory/queue depth
                         ▼
    ┌─────────────────────────────────────┐
    │         Scaling Rules               │
    │                                      │
    │  API:    Scale at 70% CPU           │
    │          Min: 2, Max: 8 tasks       │
    │                                      │
    │  Worker: Scale based on queue depth │
    │          Min: 2, Max: 16 tasks      │
    │          Scale up at 10 pending jobs │
    │          Scale down at 0 pending     │
    └─────────────────────────────────────┘
```

---

# 16. Failure Handling

## 16.1 Failure Categories and Strategies

### API Failures (LLM Provider)

| Failure | Detection | Response |
|---------|-----------|----------|
| `429 Too Many Requests` | HTTP status code | Exponential backoff: 1s → 2s → 4s → ... → 60s max |
| `500 Internal Server Error` | HTTP status code | Retry up to 3 times, then fail the section |
| `Timeout` | No response in 120s | Retry with reduced context (fewer chunks) |
| `Invalid response` | Malformed JSON / empty response | Retry once; if persistent, skip section with warning |
| `API key invalid` | `401 Unauthorized` | Abort job, notify user |

```python
class ResilientLLMClient:
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=60),
        retry=retry_if_exception_type((RateLimitError, ServerError, TimeoutError)),
        before_sleep=before_sleep_log(logger, logging.WARNING)
    )
    async def call_with_retry(self, prompt: LLMPrompt) -> LLMResponse:
        try:
            return await self.provider.generate(prompt)
        except RateLimitError:
            logger.warning("Rate limited, backing off...")
            raise
        except TokenLimitError:
            # Context too large — reduce and retry
            reduced_prompt = self.reduce_context(prompt, factor=0.7)
            return await self.provider.generate(reduced_prompt)
```

### Large Repository Handling

| Challenge | Threshold | Mitigation |
|-----------|-----------|------------|
| Too many files | >100K files | Process in batches of 10K; prioritize by language |
| Single large file | >500KB | Truncate to first 10K lines; log warning |
| Total size exceeds memory | >4GB embeddings | Use FAISS on-disk index (`IndexIVFFlat` with mmap) |
| Processing timeout | >30 minutes | Checkpoint progress; resume from last checkpoint |

### Invalid Code Handling

| Scenario | Detection | Strategy |
|----------|-----------|----------|
| Syntax errors | Tree-sitter parse failure | Fall back to regex-based extraction |
| Binary files | Magic byte detection | Skip entirely |
| Unsupported encoding | `UnicodeDecodeError` | Try encoding detection; if fails, skip |
| Generated code | Pattern matching (`.min.js`, `_generated`) | Skip or mark as auto-generated |
| Empty files | Zero content after whitespace strip | Skip |

## 16.2 Job Recovery

```python
class JobCheckpoint:
    def save(self, job_id: str, stage: str, data: dict):
        checkpoint = {
            "job_id": job_id,
            "stage": stage,
            "timestamp": datetime.utcnow().isoformat(),
            "data": data
        }
        path = Path(f"data/checkpoints/{job_id}/{stage}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(checkpoint))

    def resume(self, job_id: str) -> tuple[str, dict] | None:
        checkpoint_dir = Path(f"data/checkpoints/{job_id}")
        if not checkpoint_dir.exists():
            return None
        stages = sorted(checkpoint_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if stages:
            latest = json.loads(stages[-1].read_text())
            return latest["stage"], latest["data"]
        return None
```

**Checkpoint stages:**

| Stage | What is Saved |
|-------|--------------|
| `scanning` | `FileManifest` (list of discovered files) |
| `parsing` | List of `ParsedFile` objects |
| `chunking` | List of `CodeChunk` objects serialized to JSONL |
| `embedding` | FAISS index + metadata file |
| `generation` | Completed documentation sections |

---

# 18. Complete End-to-End Pipeline

## Step-by-Step Execution

```
Step 1:  User uploads project.zip via POST /upload-project
              │
Step 2:  API validates archive (size, format, no zip bombs)
              │
Step 3:  Archive extracted to data/projects/{project_id}/source/
              │
Step 4:  Job created with status "queued", returned to user
              │
Step 5:  Celery worker picks up the job
              │
Step 6:  Project Scanner walks directory tree
         → Discovers 342 files across 4 languages
              │
Step 7:  Code Reader loads all files asynchronously
         → 335 files read successfully, 7 skipped (binary)
              │
Step 8:  Code Parser processes files via Tree-sitter
         → 2,847 code entities extracted (classes, functions, imports)
              │
Step 9:  Chunking System creates semantic chunks
         → 4,521 chunks generated (avg 480 tokens each)
              │
Step 10: Embedding Generator creates vectors
         → 4,521 × 384-dim vectors in 12 seconds (GPU)
              │
Step 11: Vector Database indexes embeddings
         → FAISS IndexFlatIP created (3.3 MB on disk)
              │
Step 12: Documentation Generator iterates through 8 sections
         For each section:
           a. Retriever fetches top-20 relevant chunks
           b. Prompt Builder constructs the prompt (~8K tokens avg)
           c. LLM Analyzer generates the section (~2K tokens output)
           d. Post-Processor validates and formats the Markdown
              │
Step 13: Output Manager assembles all sections
         → Generates index.md with table of contents
         → Writes 8 individual .md files
         → Creates documentation.zip
              │
Step 14: Job status updated to "completed"
         → Total time: 53 seconds
         → Total LLM cost: $0.12
              │
Step 15: User downloads docs via GET /download-docs/{job_id}
```

---

# 19. Example Workflow

## 19.1 User Workflow: Documenting a Python API Project

### Step 1: Upload the Project

```bash
# Compress the project
cd ~/projects/my-api
zip -r my-api.zip . -x "node_modules/*" ".git/*" "__pycache__/*" "venv/*"

# Upload to the docs generator
curl -X POST http://localhost:8000/api/v1/upload-project \
  -H "Authorization: Bearer my_api_key" \
  -F "file=@my-api.zip" \
  -F "project_name=My API Service"
```

**Response:**
```json
{
  "project_id": "proj_a1b2c3d4e5f6",
  "status": "uploaded",
  "file_count": 342
}
```

### Step 2: Generate Documentation

```bash
curl -X POST http://localhost:8000/api/v1/generate-docs \
  -H "Authorization: Bearer my_api_key" \
  -H "Content-Type: application/json" \
  -d '{
    "project_id": "proj_a1b2c3d4e5f6",
    "sections": ["all"],
    "output_format": "markdown"
  }'
```

**Response:**
```json
{
  "job_id": "job_x7y8z9w0",
  "status": "queued",
  "estimated_duration_seconds": 120
}
```

### Step 3: Monitor Progress

```bash
# Poll status
curl http://localhost:8000/api/v1/status/job_x7y8z9w0 \
  -H "Authorization: Bearer my_api_key"
```

```json
{
  "status": "processing",
  "progress": { "percentage": 72, "current_section": "API Documentation" }
}
```

### Step 4: Download Documentation

```bash
curl -O http://localhost:8000/api/v1/download-docs/job_x7y8z9w0 \
  -H "Authorization: Bearer my_api_key"

unzip documentation_proj_a1b2c3d4e5f6.zip -d ./generated-docs/
```

### Step 5: Review Generated Docs

```
generated-docs/
├── index.md                   # Table of contents
├── 01_project_overview.md     # Auto-generated project summary
├── 02_architecture.md         # Module structure, dependencies
├── 03_api_documentation.md    # All endpoints documented
├── 04_data_models.md          # ORM models, Pydantic schemas
├── 05_business_logic.md       # Core algorithm explanations
├── 06_configuration.md        # Environment variables, settings
├── 07_dependencies.md         # Package analysis
└── 08_testing.md              # Test structure and coverage
```
