# 6. Data Pipeline

## 6.1 Pipeline Overview

The data pipeline transforms a raw project directory into indexed, searchable code embeddings. It consists of six sequential stages, each with clearly defined inputs and outputs.

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │                        DATA PIPELINE                               │
 │                                                                     │
 │  ┌─────────┐   ┌──────────┐   ┌────────┐   ┌─────────┐           │
 │  │  SCAN   │──▶│  READ    │──▶│ PARSE  │──▶│  CHUNK  │           │
 │  │ Project │   │  Files   │   │  ASTs  │   │  Code   │           │
 │  └─────────┘   └──────────┘   └────────┘   └────┬────┘           │
 │                                                   │                │
 │                  ┌───────────────────┐   ┌────────▼────────┐      │
 │                  │   INDEX Vectors   │◀──│ EMBED Chunks    │      │
 │                  │   (FAISS/Chroma)  │   │ (SentenceXfmr)  │      │
 │                  └───────────────────┘   └─────────────────┘      │
 └─────────────────────────────────────────────────────────────────────┘
```

## 6.2 Stage Details

### Stage 1: Project Scanning

| Attribute | Value |
|-----------|-------|
| **Input** | Project root path |
| **Output** | `FileManifest` (list of `FileInfo` objects) |
| **Duration** | <1s for 10K files |
| **Parallelism** | Single-threaded (I/O bound on directory walk) |

**Processing steps:**
1. Recursively walk the directory tree via `pathlib.Path.rglob("*")`
2. Load `.gitignore` patterns from project root and nested directories
3. Apply exclusion filters: hidden directories, `node_modules/`, `venv/`, `__pycache__/`, `.git/`
4. Classify each file by language using extension mapping
5. Compute file statistics (size, encoding)
6. Sort files by language, then by directory depth (shallow first)

### Stage 2: File Reading

| Attribute | Value |
|-----------|-------|
| **Input** | `FileManifest` |
| **Output** | `list[SourceFile]` (file content + metadata) |
| **Duration** | 1–5s for 10K files |
| **Parallelism** | Async I/O with `aiofiles` (100 concurrent reads) |

**Processing steps:**
1. Open files using detected encoding (fallback to `utf-8` with `errors='replace'`)
2. Skip files that fail to decode after 3 encoding attempts
3. Truncate files exceeding 500KB to the first 10,000 lines
4. Normalize line endings (`\r\n` → `\n`)
5. Record line count and truncation status

### Stage 3: AST Parsing

| Attribute | Value |
|-----------|-------|
| **Input** | `list[SourceFile]` |
| **Output** | `list[ParsedFile]` (structured code entities) |
| **Duration** | 5–30s for 10K files |
| **Parallelism** | Process pool (`ProcessPoolExecutor`, workers = CPU count) |

**Processing steps:**
1. Initialize Tree-sitter parser with the appropriate language grammar
2. Parse the source code into an AST
3. Walk the AST using language-specific visitor classes
4. Extract code entities (classes, functions, imports, variables)
5. Resolve parent relationships (method → class)
6. If parsing fails, fall back to regex-based extraction

### Stage 4: Code Chunking

| Attribute | Value |
|-----------|-------|
| **Input** | `list[ParsedFile]` |
| **Output** | `list[CodeChunk]` (semantically bounded chunks) |
| **Duration** | <5s for 10K files |
| **Parallelism** | Thread pool (I/O minimal, CPU light) |

**Processing steps:**
1. For each `ParsedFile`, iterate over extracted entities
2. If entity fits within target chunk size (512 tokens) → single chunk
3. If entity exceeds target → split at sub-entity boundaries (methods in a class)
4. If sub-entity exceeds target → split at block boundaries (loops, conditionals)
5. If no structural boundary available → sliding window with 50-token overlap
6. Prepend contextual metadata: file path, parent entity, imports
7. Assign unique chunk IDs

### Stage 5: Embedding Generation

| Attribute | Value |
|-----------|-------|
| **Input** | `list[CodeChunk]` |
| **Output** | `list[ChunkEmbedding]` (384-dim vectors) |
| **Duration** | 5–60s for 100K chunks (GPU), 50–600s (CPU) |
| **Parallelism** | Batched inference (batch size: 32) |

**Processing steps:**
1. Prepend metadata prefix to each chunk: `"<language> <entity_type>: <content>"`
2. Batch chunks in groups of 32
3. Run Sentence Transformer inference (`all-MiniLM-L6-v2`)
4. Normalize vectors to unit length
5. Pair each vector with chunk metadata

### Stage 6: Vector Indexing

| Attribute | Value |
|-----------|-------|
| **Input** | `list[ChunkEmbedding]` |
| **Output** | Populated FAISS/ChromaDB index |
| **Duration** | <5s for 100K vectors |
| **Parallelism** | Single-threaded (index write lock) |

**Processing steps:**
1. Initialize or load existing FAISS index (`IndexFlatIP` for small repos, `IndexIVFFlat` for large)
2. Add normalized vectors to the index
3. Store metadata in a parallel metadata store (dict or SQLite)
4. Persist index to disk for reuse
5. Report index statistics (total vectors, memory usage)

## 6.3 Pipeline Metrics

| Repository Size | Files | Chunks | Scan | Parse | Chunk | Embed (CPU) | Embed (GPU) | Index | Total (CPU) | Total (GPU) |
|----------------|-------|--------|------|-------|-------|-------------|-------------|-------|-------------|-------------|
| Small (<1K files) | 500 | 5K | <1s | 3s | 1s | 5s | <1s | <1s | ~10s | ~5s |
| Medium (1K–10K) | 5,000 | 50K | <1s | 15s | 3s | 50s | 5s | 2s | ~70s | ~25s |
| Large (10K–50K) | 25,000 | 250K | 2s | 60s | 10s | 250s | 25s | 5s | ~330s | ~100s |
| Very Large (50K+) | 100,000 | 1M | 5s | 240s | 30s | 1000s | 100s | 15s | ~1300s | ~400s |

---

# 7. LLM Pipeline

## 7.1 Pipeline Overview

The LLM pipeline is responsible for converting indexed code into natural language documentation. It runs **after** the data pipeline has populated the vector database.

```
┌──────────────┐    ┌──────────────┐    ┌──────────────┐    ┌──────────────┐
│  Section     │───▶│  Retriever   │───▶│   Prompt     │───▶│  LLM Call    │
│  Template    │    │  (Vector     │    │   Builder    │    │  (GPT-4o /   │
│              │    │   Search)    │    │   (Jinja2)   │    │   Llama3)    │
└──────────────┘    └──────────────┘    └──────────────┘    └──────┬───────┘
                                                                    │
                                                            ┌──────▼───────┐
                                                            │  Post-       │
                                                            │  Processor   │
                                                            │  (Validate)  │
                                                            └──────────────┘
```

## 7.2 Prompt Templates

### System Prompt (Shared)

```text
You are a senior software architect and technical writer.
Your task is to generate a specific section of technical documentation
by analyzing the provided source code context.

RULES:
1. Write in clear, professional English suitable for an engineering audience.
2. Use proper Markdown formatting with appropriate heading levels.
3. Include inline code references using backticks for identifiers.
4. Explain WHY decisions were made, not just WHAT the code does.
5. If the provided code is insufficient to fully document the section,
   note what information is missing rather than fabricating content.
6. Use code blocks for examples, with proper language tags.
7. Be concise but thorough. Avoid filler text.
```

### Architecture Section Prompt

```text
Generate the "System Architecture" documentation section.

Analyze the codebase to identify:
- Major modules and their responsibilities
- How modules interact (dependencies, data flow)
- Architectural patterns used (MVC, microservices, layered, etc.)
- Entry points and main execution flow

Project metadata:
- Primary language: {{ language }}
- Directory structure:
{{ directory_tree }}

Relevant source code:
{% for chunk in chunks %}
--- File: {{ chunk.file_path }} ---
{{ chunk.content }}
{% endfor %}
```

### API Documentation Prompt

```text
Generate API documentation for the following endpoints.

For each endpoint, document:
- HTTP method and path
- Purpose / description
- Request parameters (path, query, body) with types
- Response structure with example JSON
- Error responses
- Authentication requirements

Source code:
{% for chunk in chunks %}
--- File: {{ chunk.file_path }} ---
{{ chunk.content }}
{% endfor %}
```

## 7.3 Context Injection Strategy

The system uses a **multi-query retrieval** approach for each documentation section:

```python
SECTION_QUERIES = {
    "architecture": [
        "main application entry point and initialization",
        "module structure and imports",
        "configuration and settings management",
        "database connection and ORM models"
    ],
    "api_docs": [
        "REST API endpoint definitions and route handlers",
        "request validation schemas and serializers",
        "authentication and authorization middleware",
        "error handling and response formatting"
    ],
    "data_models": [
        "database models and ORM class definitions",
        "data validation schemas and pydantic models",
        "type definitions and interfaces",
        "database migration files"
    ]
}
```

For each section, the system:
1. Runs **all queries** for that section against the vector database
2. Merges and deduplicates results
3. Re-ranks by maximum similarity score across queries
4. Fits within the token budget using `TokenBudgetManager`

## 7.4 Token Management

```
┌──────────────────────────────────────────────────────────────┐
│                    MODEL CONTEXT WINDOW                       │
│                      (128K tokens)                            │
│                                                               │
│  ┌──────────────┐                                            │
│  │ System Prompt │  ~500 tokens                              │
│  ├──────────────┤                                            │
│  │ Section      │                                            │
│  │ Template     │  ~200–500 tokens                           │
│  ├──────────────┤                                            │
│  │              │                                            │
│  │ Retrieved    │                                            │
│  │ Code Context │  ~10K–120K tokens                          │
│  │              │  (dynamically sized to fill available       │
│  │              │   budget)                                   │
│  │              │                                            │
│  ├──────────────┤                                            │
│  │ Reserved for │                                            │
│  │ Output       │  ~4K–8K tokens                             │
│  └──────────────┘                                            │
└──────────────────────────────────────────────────────────────┘
```

**Token budget formula:**

```
available_context = model_max_tokens
                  - system_prompt_tokens
                  - template_tokens
                  - reserved_output_tokens
```

## 7.5 Summarization Strategy

For large documentation sections or complex architectures, the system uses a **hierarchical summarization** approach:

```
Pass 1 (per file):
  Summarize each file's purpose and key entities → file_summaries[]

Pass 2 (per module):
  Combine file_summaries for each module → module_summaries[]

Pass 3 (system-wide):
  Combine module_summaries → architecture overview
```

This approach:
- Stays within token limits at every level
- Preserves detail through progressive summarization
- Costs ~60% less than sending all code directly

## 7.6 LLM Response Post-Processing

After receiving the LLM response, the post-processor:

1. **Validates Markdown syntax** — ensures proper heading hierarchy (no `# H1` inside a section expecting `### H3`)
2. **Strips preamble** — removes "Here is the documentation:" or similar LLM pleasantries
3. **Fixes code blocks** — ensures all code blocks have language tags
4. **Normalizes heading levels** — adjusts heading levels to fit within the overall document structure
5. **Adds anchors** — generates anchor IDs for cross-referencing
6. **Detects hallucinations** — flags generated class/function names that don't exist in the codebase
