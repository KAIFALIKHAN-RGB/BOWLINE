# BOWLINE — Codebase RAG System

📂 **Repository:** [KAIFALIKHAN-RGB/BOWLINE](https://github.com/KAIFALIKHAN-RGB/BOWLINE)<br>
🚀 **Deployment:** A public Render demo configuration is included; see [Live demo](https://codebase-rag-system.onrender.com/).

⭐ An AI-powered codebase assistant for exploring Python repositories. Index a local project or import a public GitHub repository, ask questions in natural language, and inspect answers with source files and code context.

---

## ✨ Features

- 📚 **Index Python repositories** from a local folder or a public GitHub URL.
- 💬 **Ask grounded questions** and get answers based on retrieved code, with source files, symbols, and line ranges.
- 🌐 **Search across repositories** or limit a question to one selected repository.
- 🧭 **Understand a repository** with grounded project overviews using its README, common project files, and indexed Python symbols.
- 🔎 **Inspect code** by browsing indexed files and symbols.
- 🕸️ **Explore imports** with file-level architecture graphs.
- 💡 **Get question suggestions** based on indexed symbols.
- ♻️ **Re-index incrementally** while reusing vectors for unchanged files.
- 🛡️ **Publish indexes safely** using per-repository generations so an incomplete re-index does not replace the active one.

---

## 🛠️ Tech Stack

- **Backend:** Python, FastAPI, Pydantic
- **Frontend:** React, TypeScript, Vite
- **Parsing:** Python `ast`
- **Vector database:** ChromaDB
- **Embeddings:** Sentence Transformers `all-MiniLM-L6-v2` locally; ChromaDB ONNX embeddings in the deployment image
- **Answer generation:** Google Gemini (`gemini-3.1-flash-lite`)
- **Deployment:** Docker and Render

---

## 🧠 How It Works

```text
Local folder or public GitHub repository
                  │
                  ▼
       Python file discovery and AST parsing
                  │
                  ▼
    Semantic chunks → embeddings → ChromaDB
                  │
                  ▼
       Question → retrieval → grounded context
                  │
                  ▼
       Gemini answer + code sources
```

The indexer extracts classes and synchronous or asynchronous functions from Python files. Retrieval filters candidates by similarity before ranking them, removes duplicate chunks, and builds source-aware context. The answer prompt tells Gemini to use the supplied repository evidence and to say when that evidence is insufficient.

---

## 📸 Screenshots

| Landing page | Ask & Understand |
| --- | --- |
| ![Codebase RAG landing page](./Codebase%20Intelligence%20Hero%20Page.png) | ![Ask and Understand workspace](./Codebase%20RAG_%20Ask%20and%20Understand-1.png) |

| Grounded code explorer | Code inspection |
| --- | --- |
| ![Grounded answers and code explorer](./Grounded%20Answers%20Codebase%20Explorer-2.png) | ![Code inspection interface](./Inspect%20the%20Codebase%20RAG%20Interface-3.png) |

| Architecture graph | Repository carousel |
| --- | --- |
| ![Codebase architecture graph](./Codebase%20RAG_%20See%20the%20Bigger%20Picture.png) | ![Repository carousel](./Codebase%20Repositories%20Carousel.png) |

---

## ⚙️ Run Locally

### Requirements

- Python 3.13
- Node.js 24 and npm
- Git on the API server's `PATH` to import GitHub repositories
- A Gemini API key to generate answers

### Install

In PowerShell, clone the repository and install the backend dependencies:

```powershell
git clone https://github.com/KAIFALIKHAN-RGB/BOWLINE.git
cd BOWLINE
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
Copy-Item .env.example .env
```

Add your key to `.env`:

```text
GEMINI_API_KEY=your-gemini-api-key
```

The key is used by the backend and should never be added to frontend code or committed to Git.

### Start the app

Open two PowerShell terminals from the repository root.

**Terminal 1 — API**

```powershell
.\.venv\Scripts\python.exe -m src.api.server
```

**Terminal 2 — frontend**

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open [http://localhost:5173](http://localhost:5173). The frontend sends API requests through Vite's local proxy to `http://127.0.0.1:8000`.

By default, local-folder indexing is limited to the project directory. To allow additional folders, set `CODEBASE_ALLOWED_REPOSITORY_ROOTS` in the API terminal before starting the server. On Windows, separate paths with semicolons:

```powershell
$env:CODEBASE_ALLOWED_REPOSITORY_ROOTS = "C:\Users\you\source;D:\work"
```

---

## ▶️ How to Use

1. Open **Repositories** and index a local repository, or go to **Ask & Understand** and paste a public GitHub repository URL.
2. Wait for indexing to finish.
3. Select the repository and ask a question, or use universal search across available repositories.
4. Open a source to inspect the relevant code, or explore file relationships in the architecture view.

GitHub imports accept public HTTPS URLs in the form `https://github.com/owner/repository`. Private repositories are not supported. The repository is cloned and indexed on the machine running the API.

---

## 🔌 API Overview

Run the API locally, then open `http://127.0.0.1:8000/docs` for the interactive OpenAPI documentation.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Check API and ChromaDB health without loading the embedding model |
| `POST /index` | Start indexing a local repository folder |
| `POST /repositories/import` | Clone and index a public GitHub repository |
| `GET /index/status/{repo_name}` | Read the indexing or import status |
| `POST /query` | Query one selected repository |
| `POST /query/universal` | Search all indexed repositories or select one |
| `GET /repositories` | List registered repositories |
| `GET /repositories/details` | Read repository status, file counts, and chunk counts |
| `GET /repositories/{repo_name}/files` | List indexed Python files |
| `GET /repositories/{repo_name}/file?path=...` | Read a file from an indexed repository |
| `GET /repositories/{repo_name}/graph` | Get its file-level import graph |
| `GET /repositories/{repo_name}/suggestions` | Get question suggestions based on indexed symbols |
| `DELETE /repositories/{repo_name}` | Remove a repository and its index (disabled in public mode) |

`POST /query` uses vector retrieval by default. Set `"retrieval_mode": "graph"` to request experimental graph-aware retrieval. Set `"agent": true` to use the experimental ReAct agent locally; agent mode is disabled in the public demo and does not return source records.

---

<a id="deploy-a-public-demo"></a>
## 🚀 Deploy a Public Demo

The repository includes a Docker image and a Render Blueprint in `render.yaml`.

1. Push the repository to GitHub.
2. In Render, create a **Blueprint** from this repository.
3. Set `GEMINI_API_KEY` as a secret environment variable for the service.
4. Deploy and open the HTTPS URL assigned by Render.

The image builds the frontend and API together. It indexes BOWLINE and five pinned public GitHub snapshots listed in `scripts/build_demo_index.py` using ChromaDB's ONNX backend. The build needs access to GitHub. Update the pinned revisions and rebuild to refresh those snapshots. Managed GitHub imports also index Java, HTML, CSS, JavaScript, README.md and Python scripts without functions as line ranges. Symbol suggestions and the import graph remain Python-specific.

**Public demo limitations:**

- There is no login or authorization. Rate limits help reduce Gemini API abuse but are not a replacement for authentication.
- Public imports are limited to one at a time and use temporary container storage; imported repositories may be lost when the service restarts or sleeps.
- The six preloaded indexes are part of the image and return after a restart. The carousel lists only usable indexes. Scroll to browse and click a card to select it for Ask.
- Render Free may sleep when idle, so the first request can take longer.
- The public demo disables local-folder indexing, repository deletion, and agent mode. Run one API worker.

---

## 🧪 Tests and Checks

Run the backend tests from the repository root:

```powershell
python -m pytest
```

Run frontend checks from `frontend/`:

```powershell
npm ci
npm run build
npm run lint
```

GitHub Actions runs the backend test suite, frontend production build, and frontend lint on pushes to `main` and pull requests.

---

## 📂 Project Structure

```text
BOWLINE/
├── frontend/       # React/Vite application
├── src/
│   ├── agents/     # Bounded codebase agent
│   ├── api/        # FastAPI routes and public-mode controls
│   ├── chunking/   # Semantic Python chunks
│   ├── embeddings/ # Embedding backends
│   ├── generation/ # Context building and Gemini client
│   ├── indexing/   # Incremental indexing and publication
│   ├── ingestion/  # Repository discovery, reading, and GitHub import
│   ├── rag/        # Query and repository overview pipelines
│   ├── retrieval/  # Vector and graph-aware retrieval
│   ├── storage/    # ChromaDB persistence
│   └── utils/      # Repository and index state
├── tests/          # Backend tests and evaluation scripts
├── data/           # Local indexes and runtime state (not committed)
├── Dockerfile
├── render.yaml
├── requirements.txt
└── README.md
```

---

## ⚠️ Current Limitations

- Repository indexing currently supports Python source files.
- Local ChromaDB indexes and repository state live under `data/`.
- Gemini answer generation requires a valid API key and network access.
- The API has no authentication layer. Do not expose a self-hosted instance to untrusted users without adding authentication and stronger resource controls.
- Background indexing uses in-process tasks rather than a persistent job queue; repository locks and recovery assume a single API process.
- Graph-aware retrieval is experimental and is not the default query path.

---

## 🔮 Future Improvements

- Add authentication and stronger public usage controls.
- Add persistent hosted storage and durable background jobs.
- Expand language support beyond Python.
- Evaluate graph-aware retrieval against broader retrieval-quality benchmarks.

---

## 🤝 Contributing

Contributions are welcome. Open an issue to discuss a larger change, then submit a pull request with focused tests and documentation updates.

## 👨‍💻 Author

**Kaif** — [GitHub](https://github.com/KAIFALIKHAN-RGB)

If you find this project useful, consider giving the repository a ⭐.
