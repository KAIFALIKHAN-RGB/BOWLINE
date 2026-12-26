# Codebase RAG System

Codebase RAG System is a Python-focused retrieval-augmented generation application for asking natural-language questions about indexed repositories. It parses Python source code into AST-based semantic chunks, embeds those chunks for vector search, stores them in persistent ChromaDB, builds grounded context, and generates answers with Gemini.

The project includes a FastAPI service for indexing repositories, querying indexed code, checking index status, listing repositories, and removing repository data. A React/Vite interface in `frontend/` provides repository browsing, grounded answers, code inspection, and import graph views.

## What is implemented

### Repository ingestion and indexing

The indexing pipeline:

1. Recursively discovers Python files under a repository.
2. Skips `.venv`, `venv`, `__pycache__`, `.git`, and `tests` directories.
3. Parses each file with Python's `ast` module.
4. Extracts semantic chunks for classes, regular functions, and asynchronous functions.
5. Records chunk metadata including:
   - repository name
   - symbol name and AST type
   - file path
   - start and end line numbers
   - function parameters
   - docstring
   - containing class, when applicable
   - return annotation, when available
6. Generates embeddings with Sentence Transformers using `all-MiniLM-L6-v2`.
7. Stores code, embeddings, and metadata in a private ChromaDB generation for that repository. Existing indexes in the shared `code_chunks` collection remain readable until the repository is successfully migrated.

Reindexing writes to a staging collection and publishes it by atomically updating the local active-generation manifest only after the stored records are verified. Queries use only the active generation. Unchanged files reuse their existing vectors; changed files are embedded again. File hashes use repository-relative keys, and legacy absolute-path keys are normalized during reindexing. Repository indexing runs as a FastAPI background task and exposes `queued`, `indexing`, `completed`, and `failed` status values.

### Retrieval

The vector retriever:

- embeds the natural-language query with the same Sentence Transformers model;
- retrieves an over-fetched candidate set from ChromaDB;
- converts cosine distance into a semantic similarity percentage;
- applies the configured similarity threshold before any path preference;
- adds a bounded symbol bonus when a specific normalized symbol name appears in the query;
- ranks admitted results with a small preference for production `src` files over test files;
- removes duplicate chunks;
- applies deterministic ordering and returns up to `k` results.

Each result contains the code plus metadata, vector distance, `similarity`, and `ranking_score`. Path preference affects ranking only and cannot admit a result below the threshold.

### RAG answer generation

The standard RAG pipeline is:

```text
Question
  -> vector retrieval
  -> structured context building
  -> Gemini answer generation
  -> answer, sources, and retrieval time
```

The context builder formats each retrieved chunk with its source number, file, symbol, line range, and Python code. The Gemini client uses the `GEMINI_API_KEY` environment variable and the `gemini-3.1-flash-lite` model. The prompt instructs Gemini to use only the supplied code context and to say when the context is insufficient.

### FastAPI service

The application is defined in `src/api/app.py` and can be run with Uvicorn. The service uses persistent local files and ChromaDB under `data/`. Local runs stay on loopback only. A public demo deployment uses `CODEBASE_PUBLIC_MODE=true`, as described in "Deploy a public demo" below.

## API

### `GET /`

Returns a basic service message:

```json
{
  "message": "Codebase RAG API is running."
}
```

### `GET /health`

Checks API availability and ChromaDB connectivity without opening or creating
the `code_chunks` collection. It also reports whether the embedding model is
`loaded`, `not_loaded`, or `unavailable`; a basic health check does not load the
model.

Successful response:

```json
{
  "status": "healthy",
  "api": "available",
  "chromadb": "connected",
  "embedding_model": "not_loaded"
}
```

The embedding model is loaded only for embedding work, not for startup or
health checks. If ChromaDB is unavailable, the endpoint returns HTTP 503 with
`api: "available"`, `chromadb: "unavailable"`, the model state, and a `detail`
message.

### `POST /query`

Queries an indexed repository and generates an answer from retrieved code.

Request body:

```json
{
  "query": "Where is the command execution logic implemented?",
  "repository": "python-dotenv"
}
```

Both fields are required non-empty strings. Whitespace-only values are rejected. The repository must already be indexed; otherwise the endpoint returns HTTP 404.

Successful response fields:

```json
{
  "answer": "Generated answer text",
  "repository": "python-dotenv",
  "retrieval_time_ms": 12.34,
  "sources": [
    {
      "code": "def example(): ...",
      "metadata": {
        "name": "example",
        "start_line": 1,
        "end_line": 2,
        "type": "FunctionDef",
        "repository": "python-dotenv",
        "file_path": "..."
      },
      "distance": 0.2,
      "similarity": 80.0,
      "ranking_score": 83.0
    }
  ]
}
```

The response retains `answer` and `sources` and adds the optional top-level `repository` and `retrieval_time_ms` fields. Each normal retrieval source is typed with `code`, `metadata`, `distance`, `similarity`, and `ranking_score`. Metadata fields are repository, file path, name, type, start and end lines, parameters, parent class, and return type. Optional fields can be omitted when unavailable.

Normal API queries use vector-only retrieval by default. Set `"retrieval_mode": "graph"` to request graph-aware retrieval; the response then reports `retrieval_mode` and `retrieval_fallback` when the pipeline falls back to vector retrieval.

Whole-repository overview questions in Layer 3 (for example “What does this repo do?”, “What does this repo contain?”, “What can it perform?”, “What is this repo about?”, “Describe this repository”) use repository overview evidence instead of vector search. The API reads the README, common project files, and the indexed Python files with their module docstrings and top-level classes and functions from the selected repository folder, then asks the model for a grounded overview. Overview sources are Python module file headers from the same repository. If the repository has no readable files, the request keeps the normal search path and still returns no evidence when nothing matches.

For an explicitly requested experimental ReAct query, set `"agent": true` in the same request. This invokes the bounded agent with the repository-bound code tools and returns its final answer with an empty `sources` list because tool results are not exposed as API source records. The default `"agent": false` path remains the standard vector-only RAG pipeline. Agent requests require `GEMINI_API_KEY`.

Agent responses include the selected `repository` but keep `sources` empty. The API does not create citations from agent tool activity.

### `POST /query/universal`

Searches all usable indexed repositories when no repository is selected. Use `repository_choice` to limit the search to one repository.

Request body:

```json
{
  "query": "Where is the command execution logic implemented?"
}
```

The response includes `result_kind` (`general`, `grounded`, `clarification`, or `no_evidence`), optional `answer`, matched `repository` and `repositories`, `sources`, and retrieval metadata. General questions are routed to a non-repository answer. Questions without enough repository evidence return `no_evidence` instead of an ungrounded answer.

### `POST /repositories/import`

Imports a public GitHub repository by cloning it into a managed local folder and indexing it with the existing indexing pipeline. Layer 3 (“Ask & Understand”) has an “Import and index” form that calls this endpoint.

Request body:

```json
{
  "url": "https://github.com/owner/repository"
}
```

Only HTTPS `github.com` repository root URLs are accepted. The API rejects other hosts, embedded credentials, ports, query or fragment parts, extra path segments, malformed URLs, and encoded characters with HTTP 400. Private repositories are not supported.

Successful response: HTTP 202

```json
{
  "success": true,
  "repository": "repository",
  "status": "queued",
  "already_imported": false,
  "message": "Import started for 'repository'. The repository will be cloned and indexed on this machine."
}
```

Cloning and indexing happen locally on the machine that runs the API. Git runs without shell interpolation in a staging folder inside `data/imported_repositories/`, and the finished clone is moved to `data/imported_repositories/<repository>`. Clone paths stay inside that managed folder. Status values are `queued`, `cloning`, `indexing`, `completed`, and `failed`; the status endpoint returns a `detail` message for failures. Failed clones or indexing runs remove the managed copy and report HTTP failure statuses through the status endpoint, so a failed import is never reported as complete.

Importing the same GitHub URL again does not create a conflicting copy: if the repository is already imported and indexed, the API returns `already_imported: true` and the existing repository is selected in Layer 3. A different GitHub URL that uses an existing repository name, or a name already registered from a local folder, returns HTTP 409 with an actionable message. The import uses the repository name as the index name, matching the local indexing behavior.

### `POST /index`

Starts indexing for a local repository path as a background task.

Request body:

```json
{
  "repo_path": "C:\\Users\\you\\Projects\\my-repository"
}
```

The path must exist. The repository name is derived from the final directory name.

Successful response: HTTP 202

```json
{
  "success": true,
  "repositories": "my-repository",
  "message": "Repository indexing started."
}
```

The response field is named `repositories` in the implemented `IndexResponse` model, even though it contains one repository name.

### `GET /index/status/{repo_name}`

Returns the current indexing status:

```json
{
  "repository": "my-repository",
  "status": "completed"
}
```

If no status exists for the name, the endpoint returns HTTP 404.

Index statuses are persisted in `data/index_status.json`. On application startup, statuses left `queued` or `indexing` are changed to `failed` with an interruption detail. A missing status remains distinct and returns 404. Status is tracked per repository; the API does not expose job IDs or job history. Recovery assumes a single API process; run the local service with one worker.

### `GET /repositories`

Lists repository names recorded by the application:

```json
{
  "repositories": [
    "my-repository"
  ]
}
```

This endpoint continues to return registered repository names; registration alone does not guarantee that ChromaDB contains usable chunks. `GET /repositories/availability` adds an explicit check:

```json
{
  "repositories": [
    {"repository": "my-repository", "registered": true, "index_usable": true}
  ]
}
```

An empty index is reported with `index_usable: false`. If ChromaDB cannot be checked, the endpoint returns HTTP 503 instead of reporting an empty index.

### `GET /repositories/details`

Returns registration and index details for each registered repository: `registered`, `index_usable`, `status`, `file_count`, and `chunk_count`. If storage cannot be read, the endpoint returns HTTP 503.

### Read-only repository inspection

These endpoints expose data from an indexed repository without accepting absolute paths:

- `GET /repositories/{repo_name}/files` lists indexed Python files.
- `GET /repositories/{repo_name}/file?path=...` returns one UTF-8 Python source file from the repository.
- `GET /repositories/{repo_name}/graph` returns the repository-local, file-level import graph.
- `GET /repositories/{repo_name}/suggestions` returns up to six question prompts based on indexed symbols.

### Local frontend development

The React/Vite frontend lives in `frontend/`. Start the API as described below, then open a second PowerShell terminal from the repository root:

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open `http://localhost:5173`. During Vite development, requests use the same-origin `/api` proxy to `http://localhost:8000`. Set `VITE_API_BASE_URL` to override the API URL when needed; direct browser requests to the API are allowed only from `http://localhost:5173`. The Layer 2 carousel also reads public repositories from `KAIFALIKHAN-RGB` (override with `VITE_GITHUB_OWNER`); those public GitHub projects are not local indexes and must be indexed locally before they can be queried.

To import a public GitHub repository in Layer 3 (“Ask & Understand”), paste a URL such as `https://github.com/owner/repository` into the “Import a public GitHub repository” field and select “Import and index”. The API clones a copy into `data/imported_repositories/` on the local machine and indexes it there; the repository is then selected automatically for questions. Importing requires the `git` command on the API server PATH and network access to GitHub. Private repositories are not supported.

### `DELETE /repositories/{repo_name}`

Removes a repository from the application. Deletion removes its active and obsolete ChromaDB generations, exported chunks, file hashes, index status, repository registration, and saved path. For repositories imported from GitHub, deletion also removes the managed clone under `data/imported_repositories/` and the import record. Local repositories that were indexed from a user folder are never deleted from disk. A durable deletion marker hides the repository from queries while cleanup is in progress; if a cleanup step fails, API startup retries it safely.

Successful response:

```json
{
  "success": true,
  "message": "Repository 'my-repository' deleted successfully."
}
```

An unknown repository returns HTTP 404. Deletion failures return HTTP 500 with a `detail` message.

## Public demo deployment

`Dockerfile` builds one container that serves the React frontend and the API from the same origin. The image preloads this project as the demo repository by running `scripts/build_demo_index.py` during the build. The deployment image uses ChromaDB's ONNX `all-MiniLM-L6-v2` embeddings (`CODEBASE_EMBEDDING_BACKEND=onnx`) instead of PyTorch so it fits small free-tier memory limits. Local runs keep the default Sentence Transformers backend.

The repository includes a `render.yaml` blueprint for Render Free:

1. Push the repository to GitHub.
2. In Render, choose **New → Blueprint**, select the GitHub repository, and apply `render.yaml`.
3. Add `GEMINI_API_KEY` as a secret environment variable in the service settings.
4. Deploy. Render gives a public HTTPS URL such as `https://codebase-rag-system.onrender.com`.

Public mode behavior (`CODEBASE_PUBLIC_MODE=true`):

- The server binds to `0.0.0.0` and uses the `PORT` environment variable (default `8000`).
- The loopback-only request check is skipped so the hosting proxy can forward requests.
- The built frontend is served at `/`, and unknown non-API GET paths return the frontend index.
- Question endpoints are rate limited per visitor: `CODEBASE_RATE_LIMIT_PER_MINUTE` (default `10`) for `/query` and `/query/universal`, and `CODEBASE_IMPORT_RATE_LIMIT_PER_10_MINUTES` (default `3`) for `/repositories/import`.
- Only one GitHub import can run at a time, and `POST /index`, `DELETE /repositories/{repo_name}`, and `agent: true` are disabled.
- Imported repositories live on the container's temporary disk and are lost when the service restarts or sleeps. The preloaded demo repository is part of the image and always returns after a restart.
- Render Free sleeps after 15 minutes without traffic, wakes in about one minute, and has 512 MB RAM and 0.1 CPU. Run a single worker. There is no login; the rate limits are the only protection for the Gemini key.

The frontend production build calls the API on the same origin by default. Set `VITE_API_BASE_URL` at build time only when the frontend and API are hosted on different domains. For a local production-style preview, build with `VITE_API_BASE_URL=http://localhost:8000`.

## Windows PowerShell setup

From the repository root:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -r requirements-dev.txt
```

If PowerShell blocks script activation for the current user, allow locally created scripts and activate again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
```

The runtime dependencies are pinned in `requirements.txt`. Development and test dependencies are pinned in `requirements-dev.txt`.

## Configure Gemini

The Gemini client loads environment variables with `python-dotenv` and requires `GEMINI_API_KEY` when an answer is generated.

For the current PowerShell session:

```powershell
$env:GEMINI_API_KEY = "your-api-key"
```

Alternatively, create a local `.env` file in the repository root:

```text
GEMINI_API_KEY=your-api-key
```

Do not commit API keys or machine-specific environment files. Copy `.env.example` to `.env` and fill in your own values.

## Run the application

Start the FastAPI service with the local-only Uvicorn entry point:

```powershell
.\.venv\Scripts\python.exe -m src.api.server
```

The server binds to `127.0.0.1`. The API also rejects non-loopback requests;
CORS settings do not provide authentication. For the public demo deployment
configuration, see [Public demo deployment](#public-demo-deployment). Render
assigns the live service URL after deployment; no fixed production URL is
checked into this repository.

`POST /index` accepts paths inside the project root by default. To index
repositories elsewhere, set `CODEBASE_ALLOWED_REPOSITORY_ROOTS` to a
platform-separated list of existing directories before starting the API. On
Windows, separate roots with semicolons:

```powershell
$env:CODEBASE_ALLOWED_REPOSITORY_ROOTS = "C:\Users\you\source;D:\work"
```

Requested roots and indexed files are canonicalized before use. Paths outside
the configured roots and file symlinks that resolve outside a repository are
rejected.

For a simple command-line indexing run, `main.py` accepts an optional repository path and defaults to `sample_repo`:

```powershell
.\.venv\Scripts\python.exe main.py .\sample_repo
```

For an interactive command-line question-and-answer demo:

```powershell
.\.venv\Scripts\python.exe rag_pipeline_demo.py
```

## Run tests

Pytest is configured in `pytest.ini` to discover tests under `tests` with `test_*.py` filenames.

Run the complete test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Run a focused test module:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_retriever.py
```

The repository also contains retrieval and graph benchmark scripts under `tests`. These are evaluation scripts, not API endpoints, and they are run manually rather than by pytest.

GitHub Actions runs the backend test suite, frontend production build, and frontend lint on pushes to `main` and on pull requests.

## Implemented, experimental, and planned work

### Implemented

- Python repository discovery and AST parsing
- Semantic class and function chunking
- Rich chunk metadata extraction
- Sentence Transformers embeddings
- Persistent ChromaDB storage
- Incremental indexing state and repository deletion
- Vector retrieval with thresholding and deterministic ranking
- Structured context construction
- Gemini-based grounded answer generation
- FastAPI indexing, scoped querying, universal querying, health, status, listing, details, and deletion endpoints
- Read-only repository file, import graph, and symbol suggestion endpoints
- Experimental bounded ReAct agent (`agent: true`) and optional graph-aware retrieval (`retrieval_mode: "graph"`)
- React/Vite frontend for grounded answers, code inspection, and architecture views
- Pytest unit and integration coverage
- Standalone retrieval-quality benchmark scripts

### Experimental and on hold

The repository contains an import-graph implementation and an optional graph-aware retriever. It can expand candidates through imported files and dependents, merge candidates, and rank them using existing retrieval scores when available.

Graph-aware retrieval is experimental. It is not the default query mode, and the current benchmark does not demonstrate an accuracy, MRR, Hit@K, or context-recall improvement over vector-only retrieval. It remains available through the Python pipeline with `graph_aware=True` or through the API with `"retrieval_mode": "graph"` for relationship-focused evaluation.

### Future plans

Potential future work includes broader relationship-focused evaluation, consistent chunk citations for agent mode, and additional production hardening. These are plans, not currently implemented features.

## Project layout

```text
Codebase-RAG-System/
├── data/                    # Persistent local index and repository state
├── docs/                    # Screenshots and supporting project assets
├── frontend/                # React/Vite user interface
├── src/
│   ├── api/                 # FastAPI application and schemas
│   ├── chunking/            # AST-derived semantic chunks
│   ├── embeddings/          # Sentence Transformers embeddings
│   ├── generation/          # Context builder and Gemini client
│   ├── indexing/            # Repository indexing workflow
│   ├── ingestion/           # Python file discovery and reading
│   ├── parser/              # Python AST parsing
│   ├── rag/                 # End-to-end retrieval and generation pipeline
│   ├── relationships/       # Import graph and graph expansion
│   ├── retrieval/           # Vector and graph-aware retrieval
│   ├── storage/             # ChromaDB persistence
│   └── utils/               # Repository, state, and status utilities
├── tests/                   # Unit, API, retrieval, graph, and benchmark code
├── main.py                  # Command-line indexing entry point
├── rag_pipeline_demo.py     # Interactive pipeline demo
├── requirements.txt         # Runtime dependencies
├── requirements-dev.txt     # Development and test dependencies
├── .env.example             # Environment variable template
├── pytest.ini               # Pytest discovery configuration
└── README.md
```

## Current limitations

- The system currently indexes Python source files only.
- ChromaDB, index state, repository registrations, and locks are stored locally under `data/`.
- Gemini answer generation requires a configured API key and network access to the Google GenAI service.
- The API has no authentication or authorization layer in the implemented code.
- Indexing is performed as a background task, but no persistent job queue is implemented.
- Repository locks, active-generation manifests, and deletion recovery assume one local API process. Run Uvicorn with a single worker; distributed locking is not implemented.
- Legacy absolute-path hashes are removed only when the canonical repository root is known. If an older command-line index has no saved root, deletion stays pending until the path is registered; the system will not guess and risk removing another repository's hashes.
- Graph-aware retrieval has not demonstrated a benefit in the current benchmark and is not part of the default query path.
- The public demo has no login. Rate limits reduce Gemini key abuse but do not replace authentication.
- The public demo runs with ephemeral storage. Only the preloaded demo repository is guaranteed after a restart.
