# BOWLINE Frontend

React, TypeScript, and Vite interface for the Codebase RAG System. It provides universal and repository-scoped questions, grounded answers with source inspection, repository browsing, and an architecture graph.

## Requirements

- Node.js 24 or newer
- npm
- The FastAPI backend running at `http://127.0.0.1:8000`

## Local development

Start the backend from the repository root:

```powershell
.\.venv\Scripts\python.exe -m src.api.server
```

Then start the frontend:

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1
```

Open `http://localhost:5173`. Vite proxies `/api` requests to `http://127.0.0.1:8000` during development.

## Environment variables

Copy `.env.example` to `.env.local` if you need to change the defaults.

- `VITE_API_BASE_URL`: optional API base URL. The development default is the same-origin `/api` proxy.
- `VITE_GITHUB_OWNER`: optional GitHub owner for the public repository carousel. The default is `KAIFALIKHAN-RGB`.

Public GitHub repositories in the carousel are not local indexes. Index a repository through the API before you query it.

## Checks

```powershell
npm run build
npm run lint
```

`npm run build` runs the TypeScript build and produces the production bundle in `dist/`.
