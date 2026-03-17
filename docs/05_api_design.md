# 11. API Design

## 11.1 API Overview

The system exposes a RESTful API built with **FastAPI**. All endpoints are versioned under `/api/v1/` and follow consistent conventions for request/response formatting, error handling, and authentication.

**Base URL:** `http://localhost:8000/api/v1`

## 11.2 Authentication

All endpoints (except `/health`) require an API key in the `Authorization` header:

```
Authorization: Bearer <api_key>
```

API keys are stored as bcrypt hashes in the database. Rate limiting is applied per key: **100 requests/minute** (configurable).

## 11.3 Endpoint Reference

---

### `POST /upload-project`

Uploads a project archive for analysis.

**Request:**

```
Content-Type: multipart/form-data
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `file` | `File` | Yes | ZIP or TAR.GZ archive of the project |
| `project_name` | `string` | No | Human-readable project name |
| `language_hint` | `string` | No | Primary language (auto-detected if omitted) |

**Response (201 Created):**

```json
{
  "project_id": "proj_a1b2c3d4e5f6",
  "project_name": "my-api-service",
  "status": "uploaded",
  "file_count": 342,
  "total_size_bytes": 2457890,
  "detected_languages": {
    "python": 180,
    "javascript": 95,
    "yaml": 42,
    "markdown": 25
  },
  "created_at": "2026-03-16T18:30:00Z"
}
```

**Error Responses:**

| Code | Condition |
|------|-----------|
| `400 Bad Request` | Invalid archive format, corrupted file, empty archive |
| `413 Payload Too Large` | Archive exceeds 500MB limit |
| `429 Too Many Requests` | Rate limit exceeded |

---

### `POST /generate-docs`

Initiates documentation generation for an uploaded project.

**Request:**

```json
{
  "project_id": "proj_a1b2c3d4e5f6",
  "sections": ["architecture", "api", "data_models", "all"],
  "output_format": "markdown",
  "llm_provider": "openai",
  "llm_model": "gpt-4o-mini",
  "options": {
    "include_code_examples": true,
    "include_diagrams": true,
    "max_depth": 3,
    "language_filter": ["python", "javascript"]
  }
}
```

| Field | Type | Required | Default | Description |
|-------|------|----------|---------|-------------|
| `project_id` | `string` | Yes | — | ID from upload response |
| `sections` | `string[]` | No | `["all"]` | Documentation sections to generate |
| `output_format` | `string` | No | `"markdown"` | `"markdown"` or `"html"` |
| `llm_provider` | `string` | No | `"openai"` | `"openai"` or `"ollama"` |
| `llm_model` | `string` | No | `"gpt-4o-mini"` | Model identifier |
| `options` | `object` | No | `{}` | Generation options |

**Response (202 Accepted):**

```json
{
  "job_id": "job_x7y8z9w0",
  "project_id": "proj_a1b2c3d4e5f6",
  "status": "queued",
  "estimated_duration_seconds": 120,
  "sections_requested": ["all"],
  "created_at": "2026-03-16T18:31:00Z"
}
```

**Error Responses:**

| Code | Condition |
|------|-----------|
| `404 Not Found` | Project ID does not exist |
| `409 Conflict` | Documentation generation already in progress |
| `422 Unprocessable Entity` | Invalid section names or unsupported options |

---

### `GET /status/{job_id}`

Returns the current status of a documentation generation job.

**Response (200 OK):**

```json
{
  "job_id": "job_x7y8z9w0",
  "project_id": "proj_a1b2c3d4e5f6",
  "status": "processing",
  "progress": {
    "current_stage": "llm_generation",
    "stages_completed": ["scanning", "parsing", "chunking", "embedding", "indexing"],
    "stages_remaining": ["llm_generation", "post_processing"],
    "percentage": 72,
    "current_section": "API Documentation",
    "sections_completed": 5,
    "sections_total": 8
  },
  "metrics": {
    "files_scanned": 342,
    "chunks_created": 4521,
    "embeddings_generated": 4521,
    "llm_tokens_used": 45230,
    "estimated_cost_usd": 0.0068,
    "elapsed_seconds": 87
  },
  "created_at": "2026-03-16T18:31:00Z",
  "updated_at": "2026-03-16T18:32:27Z"
}
```

**Status Values:**

| Status | Description |
|--------|-------------|
| `queued` | Job is waiting in the processing queue |
| `processing` | Actively processing (see `progress` for details) |
| `completed` | Documentation generation is finished |
| `failed` | An error occurred (see `error` field) |
| `cancelled` | Job was cancelled by the user |

---

### `GET /download-docs/{job_id}`

Downloads the generated documentation.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `format` | `string` | `"zip"` | `"zip"`, `"tar.gz"`, or `"single"` (single Markdown file) |

**Response (200 OK):**
- `Content-Type: application/zip` (or appropriate MIME type)
- `Content-Disposition: attachment; filename="documentation_proj_a1b2c3d4e5f6.zip"`
- Binary file stream

**Error Responses:**

| Code | Condition |
|------|-----------|
| `404 Not Found` | Job ID does not exist |
| `425 Too Early` | Documentation generation not yet complete |

---

### `GET /health`

Health check endpoint (no authentication required).

**Response (200 OK):**

```json
{
  "status": "healthy",
  "version": "1.0.0",
  "uptime_seconds": 86400,
  "dependencies": {
    "faiss": "available",
    "openai_api": "reachable",
    "ollama": "not_configured",
    "disk_space_gb": 45.2
  }
}
```

---

### `DELETE /projects/{project_id}`

Deletes an uploaded project and all associated data (embeddings, generated docs).

**Response (204 No Content):** Empty body on success.

---

### `GET /projects`

Lists all uploaded projects.

**Query Parameters:**

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `page` | `int` | `1` | Page number |
| `per_page` | `int` | `20` | Results per page (max 100) |
| `sort_by` | `string` | `"created_at"` | Sort field |

**Response (200 OK):**

```json
{
  "projects": [
    {
      "project_id": "proj_a1b2c3d4e5f6",
      "project_name": "my-api-service",
      "status": "documented",
      "file_count": 342,
      "created_at": "2026-03-16T18:30:00Z",
      "last_documented_at": "2026-03-16T18:35:00Z"
    }
  ],
  "pagination": {
    "page": 1,
    "per_page": 20,
    "total": 1,
    "total_pages": 1
  }
}
```

## 11.4 Error Response Format

All errors follow a consistent JSON structure:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Invalid project ID format",
    "details": [
      {
        "field": "project_id",
        "issue": "Must match pattern: proj_[a-z0-9]{12}"
      }
    ],
    "request_id": "req_abc123",
    "timestamp": "2026-03-16T18:30:00Z"
  }
}
```

## 11.5 WebSocket — Real-Time Status

```
WS /api/v1/ws/status/{job_id}
```

Streams real-time progress updates:

```json
{
  "event": "stage_complete",
  "stage": "embedding",
  "progress_pct": 65,
  "message": "Generated 4521 embeddings in 12s"
}
```

Event types: `stage_start`, `stage_complete`, `section_start`, `section_complete`, `error`, `done`
