# 12. Storage Design

## 12.1 Storage Architecture Overview

The system uses three distinct storage subsystems, each optimized for its specific workload:

```
┌─────────────────────────────────────────────────────────────────┐
│                      STORAGE LAYER                              │
│                                                                  │
│  ┌────────────────┐  ┌────────────────┐  ┌────────────────────┐│
│  │ Vector Store   │  │ File Store     │  │ Metadata Store     ││
│  │ (FAISS/Chroma) │  │ (Filesystem)   │  │ (SQLite/Postgres)  ││
│  │                │  │                │  │                    ││
│  │ • Embeddings   │  │ • Uploaded     │  │ • Job status       ││
│  │ • Chunk index  │  │   archives     │  │ • Project metadata ││
│  │ • ANN search   │  │ • Extracted    │  │ • Usage metrics    ││
│  │   indices      │  │   source code  │  │ • API keys         ││
│  │                │  │ • Generated    │  │ • Audit logs       ││
│  │                │  │   documentation│  │                    ││
│  └────────────────┘  └────────────────┘  └────────────────────┘│
└─────────────────────────────────────────────────────────────────┘
```

## 12.2 Vector Store

### FAISS (Default)

**Storage path:** `data/vector_store/{project_id}/`

```
data/vector_store/proj_a1b2c3d4e5f6/
├── index.faiss          # FAISS index file (binary)
├── metadata.json        # Chunk metadata mapped by vector ID
└── config.json          # Index configuration (dimension, metric)
```

**Index types by repository size:**

| Repository Size | Chunks | Index Type | Memory | Search Time |
|----------------|--------|-----------|--------|-------------|
| Small (<5K chunks) | <5,000 | `IndexFlatIP` | ~8 MB | <1ms |
| Medium (5K–100K) | 5K–100K | `IndexIVFFlat` (nlist=100) | ~50 MB | ~5ms |
| Large (100K+) | 100K+ | `IndexIVFPQ` (nlist=1024) | ~200 MB | ~10ms |

### ChromaDB (Alternative)

**Storage path:** `data/chroma_db/`

ChromaDB automatically manages persistence using a SQLite backend with HNSW indices. Collections are partitioned by project ID.

## 12.3 File Store

**Storage path:** `data/projects/{project_id}/`

```
data/projects/proj_a1b2c3d4e5f6/
├── upload/
│   └── original.zip         # Original uploaded archive
├── source/
│   ├── src/
│   │   ├── main.py
│   │   └── utils/
│   └── ...                  # Extracted source tree (read-only)
├── chunks/
│   └── chunks.jsonl         # Serialized code chunks
├── output/
│   ├── index.md
│   ├── 01_project_overview.md
│   ├── 02_architecture.md
│   └── ...                  # Generated documentation
└── metadata.json            # Project-level metadata
```

**Retention policy:**
- Uploaded archives: deleted after extraction (configurable retention)
- Extracted source: retained for the lifetime of the project
- Chunks: retained for re-generation without re-parsing
- Generated docs: retained indefinitely

## 12.4 Metadata Store (Database Schema)

```sql
-- Projects table
CREATE TABLE projects (
    id              TEXT PRIMARY KEY,       -- proj_<uuid>
    name            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'uploaded',
    file_count      INTEGER,
    total_size_bytes BIGINT,
    languages       JSONB,                   -- {"python": 180, "js": 95}
    created_at      TIMESTAMP DEFAULT NOW(),
    updated_at      TIMESTAMP DEFAULT NOW()
);

-- Jobs table
CREATE TABLE jobs (
    id              TEXT PRIMARY KEY,       -- job_<uuid>
    project_id      TEXT REFERENCES projects(id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'queued',
    config          JSONB,                   -- generation configuration
    progress        JSONB,                   -- current stage, percentage
    metrics         JSONB,                   -- tokens used, cost, timing
    error           TEXT,
    created_at      TIMESTAMP DEFAULT NOW(),
    started_at      TIMESTAMP,
    completed_at    TIMESTAMP
);

-- API Keys table
CREATE TABLE api_keys (
    id              SERIAL PRIMARY KEY,
    key_hash        TEXT NOT NULL UNIQUE,   -- bcrypt hash
    name            TEXT NOT NULL,
    rate_limit      INTEGER DEFAULT 100,    -- requests per minute
    created_at      TIMESTAMP DEFAULT NOW(),
    last_used_at    TIMESTAMP,
    is_active       BOOLEAN DEFAULT TRUE
);

-- LLM Cache table
CREATE TABLE llm_cache (
    prompt_hash     TEXT PRIMARY KEY,       -- SHA-256 of prompt
    response        TEXT NOT NULL,
    model           TEXT NOT NULL,
    tokens_used     INTEGER,
    created_at      TIMESTAMP DEFAULT NOW(),
    expires_at      TIMESTAMP               -- TTL-based expiry
);

-- Audit Logs table
CREATE TABLE audit_logs (
    id              SERIAL PRIMARY KEY,
    api_key_id      INTEGER REFERENCES api_keys(id),
    action          TEXT NOT NULL,           -- "upload", "generate", "download"
    resource_id     TEXT,
    details         JSONB,
    created_at      TIMESTAMP DEFAULT NOW()
);
```

## 12.5 Storage Capacity Planning

| Component | Size per 1K Files | Size per 10K Files | Size per 100K Files |
|-----------|-------------------|---------------------|----------------------|
| Source code (extracted) | ~5 MB | ~50 MB | ~500 MB |
| Chunks (JSONL) | ~10 MB | ~100 MB | ~1 GB |
| Embeddings (FAISS) | ~2 MB | ~20 MB | ~200 MB |
| Generated docs | ~500 KB | ~2 MB | ~10 MB |
| Metadata DB | ~100 KB | ~1 MB | ~10 MB |
| **Total** | **~18 MB** | **~173 MB** | **~1.7 GB** |

---

# 13. Security Considerations

## 13.1 Threat Model

| Threat | Risk Level | Vector |
|--------|-----------|--------|
| **Malicious repository upload** | **HIGH** | Zip bombs, symlink traversal, executable code |
| **Sensitive data exposure** | **HIGH** | API keys, passwords, PII in source code |
| **Prompt injection** | **MEDIUM** | Crafted code comments that manipulate LLM output |
| **API abuse** | **MEDIUM** | Excessive uploads, DoS via large repos |
| **Data exfiltration** | **MEDIUM** | Generated docs leak sensitive implementation details |

## 13.2 Malicious Repository Mitigations

### Archive Validation

```python
class ArchiveValidator:
    MAX_ARCHIVE_SIZE = 500 * 1024 * 1024        # 500 MB
    MAX_EXTRACTED_SIZE = 2 * 1024 * 1024 * 1024  # 2 GB
    MAX_FILES = 200_000
    MAX_SINGLE_FILE_SIZE = 50 * 1024 * 1024      # 50 MB

    def validate(self, archive_path: Path) -> ValidationResult:
        # 1. Check archive size
        if archive_path.stat().st_size > self.MAX_ARCHIVE_SIZE:
            raise ArchiveTooLargeError()

        # 2. Check for zip bombs (compression ratio > 100:1)
        if self._compression_ratio(archive_path) > 100:
            raise ZipBombDetectedError()

        # 3. Scan for symlinks pointing outside project root
        for entry in self._list_entries(archive_path):
            if entry.is_symlink:
                target = entry.resolve()
                if not target.is_relative_to(self.extract_root):
                    raise SymlinkTraversalError(entry.name)

        # 4. Check total extracted size and file count
        total_size, file_count = self._compute_totals(archive_path)
        if total_size > self.MAX_EXTRACTED_SIZE:
            raise ExtractedSizeTooLargeError()
        if file_count > self.MAX_FILES:
            raise TooManyFilesError()
```

### Sandboxed Extraction
- Archives are extracted in a **temporary directory** with restricted permissions
- File permissions are reset to read-only after extraction
- No extracted files are ever executed

## 13.3 Sensitive Data Protection

### Pre-Processing Scan

Before any code is sent to an LLM, the system runs a sensitive data scanner:

```python
SENSITIVE_PATTERNS = [
    (r'(?i)(api[_-]?key|secret[_-]?key|password)\s*[=:]\s*["\'][^"\']+["\']', "credential"),
    (r'(?i)Bearer\s+[A-Za-z0-9\-._~+/]+=*', "bearer_token"),
    (r'-----BEGIN\s+(RSA\s+)?PRIVATE\s+KEY-----', "private_key"),
    (r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b', "email"),
    (r'(?i)(aws_access_key_id|aws_secret_access_key)\s*=\s*\S+', "aws_credential"),
]

class SensitiveDataScanner:
    def scan_and_redact(self, code: str) -> tuple[str, list[Finding]]:
        findings = []
        redacted = code
        for pattern, finding_type in SENSITIVE_PATTERNS:
            matches = re.finditer(pattern, redacted)
            for match in matches:
                findings.append(Finding(type=finding_type, location=match.span()))
                redacted = redacted.replace(match.group(), f"[REDACTED_{finding_type.upper()}]")
        return redacted, findings
```

### Data Isolation
- Each project's data is stored in its own directory with no cross-project access
- Generated documentation is accessible only to the API key that initiated the job
- All temporary files are cleaned up after job completion

## 13.4 Prompt Injection Mitigations

Code comments that attempt to manipulate LLM output are mitigated through:

1. **Input sanitization** — Strip known injection patterns from code before prompt construction
2. **System prompt hardening** — Explicit instructions to ignore meta-instructions in code
3. **Output validation** — Detect generated content that deviates from expected documentation format
4. **Response filtering** — Remove any content that matches known injection signatures

```python
INJECTION_PATTERNS = [
    r"(?i)ignore\s+(previous|above)\s+instructions",
    r"(?i)you\s+are\s+now\s+a",
    r"(?i)disregard\s+(all|any)\s+(prior|previous)",
    r"(?i)system\s*:\s*",
]
```

## 13.5 API Security

| Control | Implementation |
|---------|---------------|
| **Authentication** | API key with bcrypt hashing |
| **Rate limiting** | Per-key sliding window (100 req/min) |
| **Input validation** | Pydantic schemas with strict types |
| **CORS** | Configurable allowed origins |
| **HTTPS** | Enforced in production via reverse proxy |
| **Request size limits** | 500 MB max upload, 10 MB max JSON body |
| **Audit logging** | All actions logged with API key, timestamp, resource |
