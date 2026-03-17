# 3. System Architecture

## 3.1 Architectural Style

The system follows a **pipeline architecture** with a **modular, service-oriented design**. Each processing stage is encapsulated in an independent module with well-defined inputs and outputs. This design enables:

- **Independent testing** of each stage
- **Parallel development** across teams
- **Hot-swapping** of components (e.g., switching from FAISS to ChromaDB)
- **Horizontal scaling** of compute-intensive stages

## 3.2 Architecture Layers

The system is organized into five distinct layers, each with a clear responsibility boundary:

```
┌─────────────────────────────────────────────────────────────┐
│                    USER INTERFACE LAYER                      │
│  ┌─────────────┐  ┌──────────────┐  ┌────────────────────┐ │
│  │  Web UI      │  │  CLI Tool    │  │  CI/CD Webhook     │ │
│  └──────┬──────┘  └──────┬───────┘  └────────┬───────────┘ │
│         │                │                    │              │
├─────────┼────────────────┼────────────────────┼──────────────┤
│         ▼                ▼                    ▼              │
│                     API LAYER                                │
│  ┌──────────────────────────────────────────────────────┐   │
│  │              FastAPI Application                      │   │
│  │  POST /upload-project    POST /generate-docs          │   │
│  │  GET  /status/{job_id}   GET  /download-docs/{id}     │   │
│  └──────────────────────┬───────────────────────────────┘   │
│                         │                                    │
├─────────────────────────┼────────────────────────────────────┤
│                         ▼                                    │
│                  PROCESSING ENGINE                           │
│  ┌────────┐ ┌────────┐ ┌─────────┐ ┌──────────┐ ┌───────┐ │
│  │Scanner │→│Parser  │→│Chunker  │→│Embedder  │→│Indexer │ │
│  └────────┘ └────────┘ └─────────┘ └──────────┘ └───────┘ │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│                       AI LAYER                               │
│  ┌──────────┐  ┌──────────────┐  ┌────────────────────────┐│
│  │Retriever │  │Prompt Builder│  │LLM Analyzer (GPT-4o /  ││
│  │(Vector   │→ │(Template     │→ │Ollama+Llama3)          ││
│  │ Search)  │  │ Engine)      │  │                        ││
│  └──────────┘  └──────────────┘  └────────────────────────┘│
│                                                              │
├──────────────────────────────────────────────────────────────┤
│                    STORAGE LAYER                             │
│  ┌──────────┐  ┌──────────────┐  ┌────────────────────────┐│
│  │FAISS /   │  │File System   │  │SQLite / PostgreSQL     ││
│  │ChromaDB  │  │(Temp + Docs) │  │(Job Metadata)          ││
│  └──────────┘  └──────────────┘  └────────────────────────┘│
└──────────────────────────────────────────────────────────────┘
```

### Layer Responsibilities

| Layer | Responsibility | Key Technologies |
|-------|---------------|-----------------|
| **User Interface** | Accept project input via web, CLI, or webhook | React (optional), Click (CLI), FastAPI webhooks |
| **API Layer** | Route requests, validate input, manage job lifecycle | FastAPI, Pydantic, Celery (task queue) |
| **Processing Engine** | Scan, parse, chunk, embed, and index source code | Tree-sitter, Sentence Transformers, FAISS |
| **AI Layer** | Retrieve relevant code, build prompts, invoke LLM | OpenAI SDK, Ollama, Jinja2 templates |
| **Storage Layer** | Persist embeddings, job state, and generated docs | FAISS/ChromaDB, SQLite/PostgreSQL, filesystem |

## 3.3 Module Dependency Graph

```
                    ┌─────────────┐
                    │  API Router  │
                    └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │  Job Manager│
                    └──────┬──────┘
                           │
              ┌────────────┼────────────────┐
              │            │                │
       ┌──────▼──────┐    │    ┌───────────▼────────────┐
       │  Project     │    │    │  Documentation         │
       │  Scanner     │    │    │  Generator             │
       └──────┬──────┘    │    └───────────┬────────────┘
              │            │                │
       ┌──────▼──────┐    │    ┌───────────▼────────────┐
       │  Code Reader │    │    │  Output Manager        │
       └──────┬──────┘    │    └────────────────────────┘
              │            │
       ┌──────▼──────┐    │
       │  Code Parser │    │
       │  (Tree-sitter)   │
       └──────┬──────┘    │
              │            │
       ┌──────▼──────┐    │
       │  Chunking    │    │
       │  System      │    │
       └──────┬──────┘    │
              │            │
       ┌──────▼──────┐    │
       │  Embedding   │    │
       │  Generator   │    │
       └──────┬──────┘    │
              │            │
       ┌──────▼──────┐    │
       │  Vector DB   │◄──┘
       │  (FAISS)     │
       └──────┬──────┘
              │
       ┌──────▼──────┐
       │  Retriever   │
       └──────┬──────┘
              │
       ┌──────▼──────┐
       │  Prompt      │
       │  Builder     │
       └──────┬──────┘
              │
       ┌──────▼──────┐
       │  LLM         │
       │  Analyzer     │
       └──────────────┘
```

## 3.4 Service Communication

All components communicate via **in-process function calls** in the default deployment. For scaled deployments, the architecture supports:

| Communication Pattern | Use Case | Implementation |
|-----------------------|----------|---------------|
| **Synchronous in-process** | Default single-node deployment | Direct Python function calls |
| **Async task queue** | Large repository processing | Celery + Redis/RabbitMQ |
| **Event-driven** | Real-time status updates | WebSocket via FastAPI |
| **REST API** | External integrations, webhooks | FastAPI HTTP endpoints |

## 3.5 Concurrency Model

```python
# Simplified concurrency architecture
class PipelineOrchestrator:
    async def process_project(self, project_path: str, job_id: str):
        # Stage 1: Scan (I/O bound) — async file system walk
        files = await self.scanner.scan_async(project_path)

        # Stage 2: Parse (CPU bound) — process pool
        parsed = await asyncio.gather(*[
            self.run_in_executor(self.parser.parse, f) for f in files
        ])

        # Stage 3: Chunk (CPU bound) — process pool
        chunks = await asyncio.gather(*[
            self.run_in_executor(self.chunker.chunk, p) for p in parsed
        ])

        # Stage 4: Embed (GPU/CPU bound) — batched
        embeddings = await self.embedder.embed_batch(chunks)

        # Stage 5: Index (I/O bound) — async
        await self.vector_db.index_async(embeddings)

        # Stage 6: Generate docs (I/O bound — LLM API calls) — async
        docs = await self.doc_generator.generate_async(job_id)

        return docs
```

- **I/O-bound tasks** (file scanning, LLM API calls): Python `asyncio` with `aiofiles` and `httpx.AsyncClient`
- **CPU-bound tasks** (parsing, chunking): `concurrent.futures.ProcessPoolExecutor`
- **GPU-bound tasks** (embedding generation): Batched inference with configurable batch sizes

---

# 4. High-Level Architecture Diagram

## 4.1 End-to-End Request Flow

```
   USER                API                PROCESSING              AI                    STORAGE
    │                   │                     │                    │                       │
    │  Upload Project   │                     │                    │                       │
    │──────────────────▶│                     │                    │                       │
    │                   │  Validate & Store   │                    │                       │
    │                   │────────────────────▶│                    │                       │
    │  Job ID           │                     │                    │                       │
    │◀──────────────────│                     │                    │                       │
    │                   │                     │  Scan Files        │                       │
    │                   │                     │──────────┐         │                       │
    │                   │                     │◀─────────┘         │                       │
    │                   │                     │                    │                       │
    │                   │                     │  Parse AST         │                       │
    │                   │                     │──────────┐         │                       │
    │                   │                     │◀─────────┘         │                       │
    │                   │                     │                    │                       │
    │                   │                     │  Chunk Code        │                       │
    │                   │                     │──────────┐         │                       │
    │                   │                     │◀─────────┘         │                       │
    │                   │                     │                    │                       │
    │                   │                     │  Generate          │                       │
    │                   │                     │  Embeddings        │  Store Embeddings     │
    │                   │                     │────────────────────┼──────────────────────▶│
    │                   │                     │                    │                       │
    │                   │                     │                    │  Vector Search        │
    │                   │                     │                    │◀──────────────────────│
    │                   │                     │                    │                       │
    │                   │                     │                    │  Build Prompt         │
    │                   │                     │                    │──────────┐            │
    │                   │                     │                    │◀─────────┘            │
    │                   │                     │                    │                       │
    │                   │                     │                    │  Call LLM             │
    │                   │                     │                    │──────────┐            │
    │                   │                     │                    │◀─────────┘            │
    │                   │                     │                    │                       │
    │                   │                     │                    │  Save Docs            │
    │                   │                     │                    │──────────────────────▶│
    │                   │                     │                    │                       │
    │  Poll Status      │                     │                    │                       │
    │──────────────────▶│  Return Progress    │                    │                       │
    │◀──────────────────│                     │                    │                       │
    │                   │                     │                    │                       │
    │  Download Docs    │                     │                    │                       │
    │──────────────────▶│  Stream File        │                    │                       │
    │◀──────────────────│                     │                    │                       │
```

## 4.2 Data Transformation Pipeline

Each stage transforms the data into a progressively more structured representation:

```
Raw Files (.py, .java, .js, ...)
        │
        ▼
File Metadata Objects
  { path, language, size, encoding }
        │
        ▼
Abstract Syntax Trees (AST)
  { classes, functions, imports, docstrings }
        │
        ▼
Semantic Code Chunks
  { chunk_id, type, content, context, language }
        │
        ▼
Embedding Vectors
  { chunk_id, vector[384], metadata }
        │
        ▼
FAISS / ChromaDB Index
  { indexed vectors with metadata }
        │
        ▼
Retrieved Context (per doc section)
  { relevant_chunks[], query }
        │
        ▼
LLM Prompts
  { system_prompt, user_prompt, context }
        │
        ▼
Generated Documentation
  { markdown_sections[], metadata }
        │
        ▼
Final Output (.md / .html files)
```
