# 5. Detailed Component Breakdown

## 5.1 Project Scanner

### Purpose
Recursively traverses the input project directory, identifies source code files, and builds a file manifest for downstream processing.

### Internal Logic
1. Walk the directory tree using `os.walk()` or `pathlib.Path.rglob()`
2. Filter files by supported extensions (`.py`, `.java`, `.js`, `.ts`, `.go`, `.rs`, `.c`, `.cpp`, `.h`)
3. Respect `.gitignore` patterns using `pathspec` library
4. Skip binary files, vendor directories (`node_modules/`, `venv/`, `.git/`), and files exceeding size thresholds
5. Compute file metadata: language, size, encoding, last modified timestamp
6. Return an ordered `FileManifest` containing all discovered files

### Tools Used
- `pathlib` — cross-platform path handling
- `pathspec` — `.gitignore` pattern matching
- `chardet` — encoding detection for non-UTF-8 files

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `str` | Absolute path to the project root directory |
| **Input** | `ScanConfig` | Configuration: excluded dirs, max file size, allowed extensions |
| **Output** | `FileManifest` | Ordered list of `FileInfo` objects with metadata |

```python
@dataclass
class FileInfo:
    path: Path
    relative_path: str
    language: str          # e.g., "python", "javascript"
    size_bytes: int
    encoding: str          # e.g., "utf-8"
    last_modified: datetime

@dataclass
class FileManifest:
    root_path: Path
    files: list[FileInfo]
    total_size_bytes: int
    language_distribution: dict[str, int]   # language → file count
    scan_duration_ms: float
```

---

## 5.2 Code Reader

### Purpose
Reads the content of each file identified by the Project Scanner, handling encoding issues, large files, and binary detection.

### Internal Logic
1. Open each file using the detected encoding
2. For files exceeding the configurable size limit (default: 500KB), read only the first N lines
3. Detect and skip binary files using magic byte detection
4. Normalize line endings to `\n`
5. Strip BOM markers if present
6. Return raw source code as a string alongside file metadata

### Tools Used
- `aiofiles` — async file I/O for parallel reading
- `python-magic` — binary file detection
- `codecs` — encoding handling

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `FileInfo` | Single file metadata from the scanner |
| **Output** | `SourceFile` | File content with metadata |

```python
@dataclass
class SourceFile:
    info: FileInfo
    content: str
    line_count: int
    is_truncated: bool     # True if file exceeded max size
```

---

## 5.3 Code Parser

### Purpose
Parses the raw source code into an Abstract Syntax Tree (AST) using Tree-sitter, extracting structured representations of classes, functions, imports, and module-level elements.

### Internal Logic
1. Select the appropriate Tree-sitter grammar based on the file language
2. Parse the source code into an AST
3. Walk the AST to extract:
   - **Classes**: name, methods, properties, inheritance, decorators
   - **Functions**: name, parameters, return type, docstring, decorators
   - **Imports**: module, imported names, aliases
   - **Comments**: standalone comments and inline comments
   - **Module-level code**: global variables, constants, type aliases
4. Resolve symbol relationships within the file (e.g., method belongs to class)
5. Return a `ParsedFile` with structured code entities

### Tools Used
- `tree-sitter` — multi-language parser generator
- `tree-sitter-python`, `tree-sitter-javascript`, etc. — language grammars
- Custom AST walkers per language

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `SourceFile` | Raw source code with metadata |
| **Output** | `ParsedFile` | Structured code entities |

```python
@dataclass
class CodeEntity:
    entity_type: str       # "class", "function", "import", "variable"
    name: str
    start_line: int
    end_line: int
    source_code: str       # raw source of this entity
    docstring: str | None
    parent: str | None     # parent class/module name
    decorators: list[str]
    parameters: list[dict] # for functions: [{name, type, default}]
    return_type: str | None

@dataclass
class ParsedFile:
    source: SourceFile
    entities: list[CodeEntity]
    imports: list[ImportInfo]
    ast_parse_time_ms: float
    language_grammar: str
```

### Language Support Matrix

| Language | Grammar Package | Entity Extraction |
|----------|----------------|-------------------|
| Python | `tree-sitter-python` | Classes, functions, decorators, type hints |
| JavaScript | `tree-sitter-javascript` | Classes, functions, arrow functions, JSX |
| TypeScript | `tree-sitter-typescript` | Interfaces, types, generics, decorators |
| Java | `tree-sitter-java` | Classes, interfaces, annotations, generics |
| Go | `tree-sitter-go` | Structs, functions, interfaces, methods |
| Rust | `tree-sitter-rust` | Structs, impl blocks, traits, macros |
| C/C++ | `tree-sitter-c` / `tree-sitter-cpp` | Structs, functions, classes, templates |

---

## 5.4 Chunking System

### Purpose
Splits parsed code into semantically meaningful chunks optimized for embedding generation and LLM context windows. Unlike naive line-based splitting, the chunking system preserves logical boundaries.

### Internal Logic

**Chunking Strategy Hierarchy** (applied in order of preference):
1. **Entity-level chunking** — Each class or top-level function becomes one chunk
2. **Method-level chunking** — If a class exceeds the chunk size limit, split into individual methods
3. **Block-level chunking** — For very large functions, split at logical block boundaries (loops, conditionals)
4. **Sliding window fallback** — For unstructured code (scripts), use overlapping windows

**Chunk sizing rules:**
- Target chunk size: **512 tokens** (configurable)
- Maximum chunk size: **1024 tokens**
- Minimum chunk size: **64 tokens** (smaller chunks are merged with adjacent content)
- Overlap: **50 tokens** for sliding window chunks

### Tools Used
- `tiktoken` — accurate token counting for OpenAI models
- Custom AST-aware splitter

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `ParsedFile` | Structured code entities |
| **Input** | `ChunkConfig` | Target size, overlap, strategy |
| **Output** | `list[CodeChunk]` | Semantically bounded code chunks |

```python
@dataclass
class CodeChunk:
    chunk_id: str          # UUID
    file_path: str
    language: str
    chunk_type: str        # "class", "function", "block", "window"
    content: str           # the actual code
    context: str           # surrounding context (parent class name, imports)
    token_count: int
    start_line: int
    end_line: int
    entity_name: str | None
    metadata: dict         # additional info for retrieval filtering
```

---

## 5.5 Embedding Generator

### Purpose
Converts code chunks into dense vector representations (embeddings) suitable for similarity search. Uses a pre-trained Sentence Transformer model optimized for code.

### Internal Logic
1. Prepare chunks for embedding: prepend language and entity type as metadata prefix
   - Example: `"python function: def calculate_total(items: list[Item]) -> float: ..."`
2. Batch chunks into groups of configurable size (default: 32)
3. Run inference through the Sentence Transformer model
4. Normalize output vectors to unit length (for cosine similarity)
5. Return embedding vectors alongside chunk metadata

### Tools Used
- `sentence-transformers` — pre-trained embedding models
- Model: `all-MiniLM-L6-v2` (384-dimensional, 22M parameters, fast inference)
- Alternative: `codeBERT-base` for higher code-specific accuracy
- `torch` — GPU acceleration when available

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `list[CodeChunk]` | Code chunks from the chunking system |
| **Input** | `EmbeddingConfig` | Model name, batch size, device |
| **Output** | `list[ChunkEmbedding]` | Vectors paired with chunk metadata |

```python
@dataclass
class ChunkEmbedding:
    chunk_id: str
    vector: np.ndarray     # shape: (384,) for MiniLM
    metadata: dict         # file_path, language, entity_name, chunk_type
```

### Performance Characteristics

| Metric | Value |
|--------|-------|
| Model | `all-MiniLM-L6-v2` |
| Dimensions | 384 |
| Inference speed (CPU) | ~1000 chunks/sec |
| Inference speed (GPU) | ~10,000 chunks/sec |
| Memory footprint | ~80 MB |

---

## 5.6 Vector Database

### Purpose
Stores and indexes embedding vectors for fast approximate nearest-neighbor (ANN) search. Provides the retrieval backbone for RAG.

### FAISS Implementation

```python
class FAISSVectorStore:
    def __init__(self, dimension: int = 384):
        self.index = faiss.IndexFlatIP(dimension)   # Inner product (cosine sim)
        self.metadata_store: dict[int, dict] = {}

    def add(self, embeddings: list[ChunkEmbedding]):
        vectors = np.stack([e.vector for e in embeddings])
        faiss.normalize_L2(vectors)
        start_id = self.index.ntotal
        self.index.add(vectors)
        for i, emb in enumerate(embeddings):
            self.metadata_store[start_id + i] = emb.metadata

    def search(self, query_vector: np.ndarray, top_k: int = 10):
        faiss.normalize_L2(query_vector.reshape(1, -1))
        scores, indices = self.index.search(query_vector.reshape(1, -1), top_k)
        return [
            SearchResult(
                chunk_id=self.metadata_store[idx]["chunk_id"],
                score=float(score),
                metadata=self.metadata_store[idx]
            )
            for score, idx in zip(scores[0], indices[0]) if idx != -1
        ]
```

### ChromaDB Alternative

```python
class ChromaVectorStore:
    def __init__(self, collection_name: str = "codebase"):
        self.client = chromadb.Client()
        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"}
        )

    def add(self, embeddings: list[ChunkEmbedding]):
        self.collection.add(
            ids=[e.chunk_id for e in embeddings],
            embeddings=[e.vector.tolist() for e in embeddings],
            metadatas=[e.metadata for e in embeddings],
            documents=[e.metadata.get("content", "") for e in embeddings]
        )

    def search(self, query_vector: np.ndarray, top_k: int = 10):
        results = self.collection.query(
            query_embeddings=[query_vector.tolist()],
            n_results=top_k
        )
        return results
```

### Comparison

| Feature | FAISS | ChromaDB |
|---------|-------|----------|
| Speed | Faster (C++ core) | Moderate (Python) |
| Persistence | Manual save/load | Built-in |
| Filtering | Manual | Built-in metadata filtering |
| Scalability | Billions of vectors | Millions of vectors |
| Setup complexity | Low | Low |
| Best for | Production, large repos | Prototyping, small-medium repos |

---

## 5.7 Retriever

### Purpose
Given a documentation query (e.g., "Explain the authentication module"), retrieves the most relevant code chunks from the vector database using semantic search.

### Internal Logic
1. Encode the documentation query into an embedding vector using the same Sentence Transformer model
2. Perform ANN search in the vector database
3. Apply post-retrieval filters:
   - Deduplicate overlapping chunks
   - Remove chunks below a similarity threshold (default: 0.3)
   - Re-rank results using cross-encoder (optional, for higher accuracy)
4. Apply metadata filters (e.g., only Python files, only classes)
5. Return top-K ranked chunks with similarity scores

### Inputs & Outputs

| Direction | Type | Description |
|-----------|------|-------------|
| **Input** | `str` | Natural language query |
| **Input** | `RetrievalConfig` | top_k, min_score, filters |
| **Output** | `list[RetrievedChunk]` | Ranked chunks with scores |

```python
@dataclass
class RetrievedChunk:
    chunk_id: str
    content: str
    score: float
    file_path: str
    language: str
    entity_name: str | None
    chunk_type: str
```

---

## 5.8 Prompt Builder

### Purpose
Constructs structured prompts for the LLM by combining documentation section templates with retrieved code context. Manages token budgets to stay within model limits.

### Internal Logic
1. Select the appropriate prompt template for the documentation section being generated
2. Inject retrieved code chunks into the template's context window
3. Compute total token count and trim context if necessary (prioritize highest-similarity chunks)
4. Add system instructions for output formatting (Markdown, heading levels, etc.)
5. Return a complete prompt ready for LLM invocation

### Prompt Template Example

```jinja2
{% raw %}
SYSTEM:
You are a senior software architect generating technical documentation.
Analyze the provided code and generate detailed documentation for the
"{{ section_name }}" section.

Rules:
- Write in professional technical English
- Use Markdown formatting
- Include code examples where relevant
- Explain design decisions and trade-offs
- Do not fabricate information not present in the code

USER:
## Documentation Section: {{ section_name }}
## Section Description: {{ section_description }}

## Project Context:
- Primary Language: {{ primary_language }}
- Total Files: {{ total_files }}
- Key Dependencies: {{ dependencies | join(', ') }}

## Relevant Source Code:

{% for chunk in retrieved_chunks %}
### File: {{ chunk.file_path }} ({{ chunk.language }})
```{{ chunk.language }}
{{ chunk.content }}
```

{% endfor %}

Generate the "{{ section_name }}" documentation section now.
{% endraw %}
```

### Token Budget Management

```python
class TokenBudgetManager:
    def __init__(self, model: str = "gpt-4o-mini", max_context: int = 128000):
        self.encoder = tiktoken.encoding_for_model(model)
        self.max_context = max_context
        self.reserved_for_system = 500
        self.reserved_for_output = 4096

    @property
    def available_for_context(self) -> int:
        return self.max_context - self.reserved_for_system - self.reserved_for_output

    def fit_chunks(self, chunks: list[RetrievedChunk], template_tokens: int):
        budget = self.available_for_context - template_tokens
        selected = []
        used = 0
        for chunk in chunks:  # already sorted by relevance
            chunk_tokens = len(self.encoder.encode(chunk.content))
            if used + chunk_tokens <= budget:
                selected.append(chunk)
                used += chunk_tokens
            else:
                break
        return selected
```

---

## 5.9 LLM Analyzer

### Purpose
Invokes the LLM (OpenAI GPT-4o-mini or Ollama/Llama3) with the constructed prompt and returns the generated documentation section.

### Internal Logic
1. Select the LLM provider based on configuration
2. Apply rate limiting and retry logic
3. Send the prompt via the provider's API
4. Parse the response and validate Markdown formatting
5. Cache the response keyed by a hash of the prompt for idempotency
6. Return the generated documentation text

### Provider Abstraction

```python
class LLMProvider(ABC):
    @abstractmethod
    async def generate(self, prompt: LLMPrompt) -> LLMResponse:
        pass

class OpenAIProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = "gpt-4o-mini"):
        self.client = AsyncOpenAI(api_key=api_key)
        self.model = model

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=60))
    async def generate(self, prompt: LLMPrompt) -> LLMResponse:
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=prompt.to_messages(),
            temperature=0.3,
            max_tokens=prompt.max_output_tokens,
        )
        return LLMResponse(
            content=response.choices[0].message.content,
            usage=TokenUsage(
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
            )
        )

class OllamaProvider(LLMProvider):
    def __init__(self, base_url: str = "http://localhost:11434", model: str = "llama3"):
        self.base_url = base_url
        self.model = model

    async def generate(self, prompt: LLMPrompt) -> LLMResponse:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json={"model": self.model, "messages": prompt.to_messages()},
                timeout=120.0
            )
            data = response.json()
            return LLMResponse(content=data["message"]["content"])
```

---

## 5.10 Documentation Generator

### Purpose
Orchestrates the generation of all documentation sections by iterating through the documentation template, invoking the Retriever → Prompt Builder → LLM Analyzer pipeline for each section.

### Internal Logic
1. Load the documentation section template (defines which sections to generate)
2. For each section:
   a. Formulate retrieval queries based on section topic
   b. Retrieve relevant code chunks
   c. Build the prompt
   d. Call the LLM
   e. Validate and post-process the output
3. Assemble all sections into a complete document
4. Generate table of contents
5. Add cross-references between sections
6. Pass to Output Manager

### Section Generation Order

| # | Section | Retrieval Query Strategy |
|---|---------|------------------------|
| 1 | Project Overview | README, config files, entry points |
| 2 | Architecture | Folder structure, main modules, imports |
| 3 | API Documentation | Route handlers, endpoint definitions |
| 4 | Data Models | Classes, schemas, database models |
| 5 | Business Logic | Service layer, core algorithms |
| 6 | Configuration | Config files, environment variables |
| 7 | Dependencies | requirements.txt, package.json, imports |
| 8 | Testing | Test files, test configurations |

---

## 5.11 Output Manager

### Purpose
Takes the assembled documentation and writes it to the final output format (Markdown files, HTML, or a combined PDF).

### Internal Logic
1. Receive the complete documentation as structured sections
2. Apply output formatting based on configuration:
   - **Markdown**: Write individual `.md` files per section + an index file
   - **HTML**: Convert Markdown to HTML using `markdown2` with code highlighting via `pygments`
   - **Single file**: Concatenate all sections into one document
3. Copy any generated diagrams or assets to the output directory
4. Generate a `manifest.json` listing all output files with metadata
5. Create a ZIP archive for download via API

### Output Directory Structure

```
output/
├── index.md                   # Table of contents with links
├── 01_project_overview.md
├── 02_architecture.md
├── 03_api_documentation.md
├── 04_data_models.md
├── 05_business_logic.md
├── 06_configuration.md
├── 07_dependencies.md
├── 08_testing.md
├── assets/
│   ├── architecture_diagram.png
│   └── data_flow_diagram.png
├── manifest.json
└── documentation.zip          # All files archived
```
