import ipaddress
import logging
from time import perf_counter
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from src.rag.pipeline import run_rag_pipeline
from src.rag.universal_pipeline import (
    UniversalGenerationUnavailable,
    UniversalRepositoryUnavailable,
    UniversalSearchUnavailable,
    run_universal_query,
)
from pydantic import BaseModel, Field, field_validator
from src.indexing.indexer import index_codebase
from src.utils.index_status import get_progress
from src.ingestion import import_control
from src.utils.repositories import load_repositories, delete_repository
from src.storage.chroma_store import (
    check_connection,
    delete_chunks_by_repository,
    repository_has_chunks,
    get_repository_chunk_count,
    get_repository_file_count,
    delete_repository_index_data,
    recover_repository_generations,
)
from src.agents.react_agent import ReActAgent
from src.utils.index_status import (
    clear_index_status,
    get_index_status,
    get_index_status_record,
    list_index_statuses,
    recover_interrupted_indexing,
    set_index_status,
)
from src.api.rate_limit import SlidingWindowRateLimiter, client_address
from src.utils.index_state import delete_repository_state, load_repository_state
from src.utils.repository_paths import (
    save_repository_path,
    delete_repository_path,
    get_repository_path,
)
from src.utils.repository_lock import get_repository_lock
from src.embeddings.embedder import get_model_status
from src.utils import repository_indexes
from src.utils.storage import delete_repository_chunks
from src.api.repository_intelligence import router as repository_intelligence_router
from src.ingestion.github_import import (
    GitHubImportError,
    InvalidGitHubUrl,
    cleanup_stale_clone_staging,
    clone_github_repository,
    delete_imported_repository_clone,
    load_imported_repositories,
    managed_clone_path,
    parse_github_repository_url,
    record_imported_repository,
    remove_managed_clone,
)

logger = logging.getLogger(__name__)

get_repo_lock = get_repository_lock
PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALLOWED_REPOSITORY_ROOTS_ENV = "CODEBASE_ALLOWED_REPOSITORY_ROOTS"
PUBLIC_MODE_ENV = "CODEBASE_PUBLIC_MODE"
QUERY_RATE_LIMIT_ENV = "CODEBASE_RATE_LIMIT_PER_MINUTE"
IMPORT_RATE_LIMIT_ENV = "CODEBASE_IMPORT_RATE_LIMIT_PER_10_MINUTES"
DEFAULT_QUERY_RATE_LIMIT = 10
DEFAULT_IMPORT_RATE_LIMIT = 3
PUBLIC_MODE_TRUE_VALUES = {"1", "true", "yes", "on"}
ACTIVE_IMPORT_STATUSES = {"queued", "cloning", "indexing"}
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

query_rate_limiter = SlidingWindowRateLimiter()
import_rate_limiter = SlidingWindowRateLimiter()


def is_public_mode():
    return os.environ.get(PUBLIC_MODE_ENV, "").strip().lower() in PUBLIC_MODE_TRUE_VALUES


def _public_rate_limit(env_name, default):
    try:
        return max(0, int(os.environ.get(env_name, str(default))))
    except ValueError:
        return default

@asynccontextmanager
async def lifespan(_app):
    recover_interrupted_indexing()
    try:
        recover_repository_generations()
    except Exception:
        logger.exception("Could not recover all repository index generations.")
    try:
        pending_deletions = repository_indexes.get_manifest_snapshot()["deleting"]
    except Exception:
        logger.exception("Could not read pending repository deletions.")
        pending_deletions = []
    for repository in pending_deletions:
        try:
            with get_repo_lock(repository):
                _finish_repository_deletion(repository)
        except Exception:
            logger.exception("Repository deletion recovery remains pending: %s", repository)
    try:
        cleanup_stale_clone_staging()
    except Exception:
        logger.exception("Could not clean stale GitHub clone staging directories.")
    yield


app = FastAPI(title = "Codebase RAG API", version = "1.0.0", lifespan=lifespan)
app.include_router(repository_intelligence_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def restrict_to_loopback(request, call_next):
    """Reject non-local peers and non-local Host headers at the API boundary."""
    if is_public_mode():
        return await call_next(request)

    peer = request.client.host if request.client is not None else None
    host = request.url.hostname
    try:
        peer_is_loopback = ipaddress.ip_address(peer).is_loopback
        host_is_local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        peer_is_loopback = False
        host_is_local = False

    if not (peer_is_loopback and host_is_local):
        return JSONResponse(
            status_code=403,
            content={"detail": "This API accepts local connections only."},
        )
    return await call_next(request)


@app.middleware("http")
async def protect_public_api(request, call_next):
    """Limit abuse of the Gemini key and GitHub import on the public demo."""
    if not is_public_mode():
        return await call_next(request)

    path = request.url.path
    if request.method == "POST" and path in {"/query", "/query/universal"}:
        limit = _public_rate_limit(QUERY_RATE_LIMIT_ENV, DEFAULT_QUERY_RATE_LIMIT)
        if not query_rate_limiter.allow(client_address(request), limit, 60):
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Too many questions from this connection. Please wait a minute and try again."
                },
                headers={"Retry-After": "60"},
            )
    elif request.method == "POST" and path == "/repositories/import":
        limit = _public_rate_limit(IMPORT_RATE_LIMIT_ENV, DEFAULT_IMPORT_RATE_LIMIT)
        if not import_rate_limiter.allow(client_address(request), limit, 600):
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Too many repository imports from this connection. Please wait and try again."
                },
                headers={"Retry-After": "600"},
            )
        try:
            import_active = any(
                status in ACTIVE_IMPORT_STATUSES
                for status in list_index_statuses().values()
            )
        except Exception:
            import_active = False
        if import_active:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "An import is already in progress on this demo. Please wait until it finishes."
                },
                headers={"Retry-After": "30"},
            )
    return await call_next(request)


def get_allowed_repository_roots():
    """Return canonical configured roots, always including the project root."""
    roots = [PROJECT_ROOT.resolve(strict=True)]
    configured_roots = os.environ.get(ALLOWED_REPOSITORY_ROOTS_ENV, "")

    for configured_root in configured_roots.split(os.pathsep):
        if not configured_root.strip():
            continue
        root = Path(configured_root.strip()).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Configured repository roots must be directories.")
        if root not in roots:
            roots.append(root)
    return roots


def resolve_index_repository_path(repo_path):
    """Canonicalize a requested repository and enforce configured root limits."""
    try:
        candidate = Path(repo_path).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Invalid repository path.") from error

    if not candidate.is_dir():
        raise HTTPException(status_code=400, detail="Invalid repository path.")

    try:
        allowed_roots = get_allowed_repository_roots()
    except (OSError, RuntimeError, ValueError) as error:
        raise HTTPException(
            status_code=500,
            detail="Repository root configuration is invalid.",
        ) from error

    for root in allowed_roots:
        try:
            candidate.relative_to(root)
            return candidate
        except ValueError:
            continue

    raise HTTPException(
        status_code=403,
        detail="Repository path is outside the configured allowed roots.",
    )

@app.get("/")
async def root():
  if is_public_mode() and (FRONTEND_DIST / "index.html").is_file():
      return FileResponse(FRONTEND_DIST / "index.html")
  return {"message": "Codebase RAG API is running."}

@app.get("/health")
async def health():
    try:
        check_connection()

        return {
            "status": "healthy",
            "api": "available",
            "chromadb": "connected",
            "embedding_model": get_model_status(),
        }

    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "api": "available",
                "chromadb": "unavailable",
                "embedding_model": get_model_status(),
                "detail": "ChromaDB unavailable.",
            },
        )

class QueryRequest(BaseModel):
  query : str = Field(..., min_length=1 , max_length=4000)
  repository : str = Field(..., min_length=1)
  agent : bool = False
  retrieval_mode: Literal["vector", "graph"] = "vector"

  @field_validator("query", "repository")
  @classmethod
  def validate_not_blank(cls, value):
    if not value.strip():
      raise ValueError("Field cannot be blank.")
    return value.strip()

class QuerySourceMetadata(BaseModel):
  repository: str | None = None
  file_path: str | None = None
  name: str | None = None
  type: str | None = None
  start_line: int | None = None
  end_line: int | None = None
  parameters: str | None = None
  parent_class: str | None = None
  return_type: str | None = None

class QuerySource(BaseModel):
  code: str
  metadata: QuerySourceMetadata
  distance: float
  similarity: float
  ranking_score: float
  source_origin: Literal["vector", "graph"] = "vector"

class QueryResponse(BaseModel):
  answer : str
  sources : list[QuerySource]
  repository: str | None = None
  retrieval_time_ms: float | None = None
  retrieval_mode: Literal["vector", "graph"] | None = None
  retrieval_fallback: str | None = None

class UniversalQueryRequest(BaseModel):
  query: str = Field(..., min_length=1, max_length=4000)
  repository_choice: str | None = Field(default=None, min_length=1)

  @field_validator("query")
  @classmethod
  def validate_query_not_blank(cls, value):
    if not value.strip():
      raise ValueError("Field cannot be blank.")
    return value.strip()

  @field_validator("repository_choice")
  @classmethod
  def validate_repository_choice(cls, value):
    if value is not None and not value.strip():
      raise ValueError("Repository choice cannot be blank.")
    return value.strip() if value is not None else None

class UniversalQueryResponse(BaseModel):
  query: str
  search_origin: Literal["universal"]
  result_kind: Literal["general", "grounded", "clarification", "no_evidence"]
  answer: str | None = None
  repository: str | None = None
  repositories: list[str] = Field(default_factory=list)
  sources: list[QuerySource] = Field(default_factory=list)
  retrieval_time_ms: float | None = None
  retrieval_mode: Literal["vector", "graph"] | None = None
  clarification_question: str | None = None
  partial: bool = False
  failed_repositories: list[str] = Field(default_factory=list)

@app.post(
    "/query",
    response_model=QueryResponse,
    response_model_exclude_none=True,
)
def query_rag(request: QueryRequest):

  try:
    if request.agent and is_public_mode():
      raise HTTPException(
          status_code=400,
          detail="Agent mode is disabled on the public demo. Ask a normal question instead.",
      )
    with get_repo_lock(request.repository):
      repositories = load_repositories()
      if request.repository not in repositories:
          raise HTTPException(status_code=404, detail=f"Repository {request.repository} is not indexed.")
      if request.agent:
          return {
              "answer": ReActAgent(request.repository).run(request.query),
              "sources": [],
              "repository": request.repository,
          }
      if request.retrieval_mode == "graph":
          result = run_rag_pipeline(
              request.query,
              request.repository,
              graph_aware=True,
          )
      else:
          result = run_rag_pipeline(request.query, request.repository)
      return {**result, "repository": request.repository}

  except HTTPException:
    raise 

  except Exception:
    raise HTTPException(
        status_code=500,
        detail="Internal server error.",
    )


@app.post(
    "/query/universal",
    response_model=UniversalQueryResponse,
    response_model_exclude_none=True,
)
def query_universal(request: UniversalQueryRequest):
  try:
    return run_universal_query(request.query, repository_choice=request.repository_choice)
  except UniversalRepositoryUnavailable:
    raise HTTPException(
        status_code=404,
        detail="The selected repository is no longer available for search.",
    ) from None
  except UniversalSearchUnavailable:
    raise HTTPException(
        status_code=503,
        detail="Repository search is temporarily unavailable.",
    ) from None
  except UniversalGenerationUnavailable:
    raise HTTPException(
        status_code=502,
        detail="The answer service is temporarily unavailable.",
    ) from None
  except Exception:
    raise HTTPException(
        status_code=500,
        detail="Universal query failed.",
    ) from None

def run_indexing_task(repo_path, repo_name):
    try:
        with get_repo_lock(repo_name):  
          if get_index_status(repo_name) != "queued":
              return
          set_index_status(repo_name, "indexing")

          canonical_repo_path = resolve_index_repository_path(repo_path)
          index_codebase(str(canonical_repo_path), acquire_lock=False)

          set_index_status(repo_name, "completed")

    except Exception:
          with get_repo_lock(repo_name):
              if get_index_status(repo_name) != "not_found":
                  set_index_status(repo_name, "failed")

def run_github_import_task(url, repository_name, target):
    try:
        repository = parse_github_repository_url(url)
    except InvalidGitHubUrl:
        set_index_status(
            repository_name,
            "failed",
            detail="The GitHub repository URL is not valid.",
        )
        return

    with get_repo_lock(repository_name):
        cloned = False
        try:
            if get_index_status(repository_name) != "queued":
                return
            import_control.check_import_cancelled()
            set_index_status(repository_name, "cloning")
            started = perf_counter()
            clone_github_repository(repository, target)
            logging.getLogger("uvicorn.error").info(
                "Cloned %s in %.2fs", repository_name, perf_counter() - started
            )
            cloned = True
            import_control.check_import_cancelled()
            canonical_repo_path = resolve_index_repository_path(target)
            set_index_status(repository_name, "indexing")
            index_codebase(str(canonical_repo_path), acquire_lock=False)
            set_index_status(repository_name, "completed")
            record_imported_repository(repository, canonical_repo_path)
        except import_control.ImportCancelled:
            try:
                if cloned:
                    if get_repository_path(repository_name) == str(Path(target).resolve()):
                        delete_repository_path(repository_name)
                    remove_managed_clone(repository_name, target)
            except Exception:
                logger.exception("Cancelled import cleanup failed for %s", repository_name)
                set_index_status(repository_name, "failed", detail="Import stopped but cleanup failed.")
                return
            set_index_status(repository_name, "cancelled")
        except Exception as error:
            try:
                remove_managed_clone(repository_name, target)
            except Exception:
                logger.exception(
                    "Could not clean failed GitHub import for %s", repository_name
                )
            if isinstance(error, GitHubImportError):
                detail = str(error)
            elif isinstance(error, HTTPException):
                detail = (
                    error.detail
                    if isinstance(error.detail, str)
                    else "The repository path is not allowed for indexing."
                )
            else:
                detail = (
                    "Indexing failed. Check the server log for details and try again."
                )
            if get_index_status(repository_name) != "not_found":
                set_index_status(repository_name, "failed", detail=detail)


class IndexRequest(BaseModel):
  repo_path : str

class IndexResponse(BaseModel):
  success : bool
  repositories : str
  message : str

class IndexProgress(BaseModel):
    stage: str
    processed: int
    total: int


class IndexStatusResponse(BaseModel):
  progress: IndexProgress | None = None
  repository : str
  status : str
  detail : str | None = None


class GitHubImportRequest(BaseModel):
  url : str


class GitHubImportResponse(BaseModel):
  success : bool
  repository : str
  status : str
  message : str
  already_imported : bool = False
  cancel_token: str | None = None


class StopImportRequest(BaseModel):
    repository: str
    cancel_token: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")


@app.post("/repositories/import/cancel", status_code=202)
async def cancel_github_import(request: StopImportRequest):
    status = import_control.request_stop(request.repository, request.cancel_token)
    if status == "unavailable":
        raise HTTPException(409, "This import is no longer active or belongs to another session.")
    if status == "committing":
        raise HTTPException(409, "The index is being finalized and can no longer be stopped.")
    return {"repository": request.repository, "status": status}

class RepositoryListResponse(BaseModel):
  repositories : list[str]

class RepositoryDetail(BaseModel):
  repository: str
  registered: bool
  index_usable: bool
  status: str
  file_count: int
  chunk_count: int

class RepositoryDetailResponse(BaseModel):
  repositories: list[RepositoryDetail]

class RepositoryAvailability(BaseModel):
  repository: str
  registered: bool
  index_usable: bool

class RepositoryAvailabilityResponse(BaseModel):
  repositories: list[RepositoryAvailability]

@app.post("/repositories/import", response_model=GitHubImportResponse, status_code=202)
async def import_github_repository(request: GitHubImportRequest, background_tasks: BackgroundTasks):
  try:
    repository = parse_github_repository_url(request.url)
  except InvalidGitHubUrl as error:
    raise HTTPException(status_code=400, detail=str(error))

  if (is_public_mode() and repository.url.casefold() == "https://github.com/kaifalikhan-rgb/bowline"
          and PROJECT_ROOT.name == "BOWLINE" and get_repository_path("BOWLINE") == str(PROJECT_ROOT)
          and repository_has_chunks("BOWLINE")):
      return {"success": True, "repository": "BOWLINE", "status": "completed",
              "already_imported": True, "message": "BOWLINE is already indexed."}

  target = managed_clone_path(repository)
  repository_name = repository.name
  try:
    with get_repo_lock(repository_name):
        if repository_name in repository_indexes.get_manifest_snapshot()["deleting"]:
            raise HTTPException(
                status_code=409,
                detail="Repository deletion is pending recovery.",
            )
        status = get_index_status(repository_name)
        if status in {"queued", "cloning", "indexing"}:
            raise HTTPException(
                status_code=409,
                detail="Repository import or indexing is already in progress.",
            )
        entry = load_imported_repositories().get(repository_name)
        if entry and entry.get("url") == repository.url:
            if status == "completed" and repository_name in load_repositories() and target.is_dir():
                return {
                    "success": True,
                    "repository": repository_name,
                    "status": "completed",
                    "already_imported": True,
                    "message": f"Repository '{repository_name}' is already imported and indexed.",
                }
            remove_managed_clone(repository_name, target)
        elif entry:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Repository name '{repository_name}' is already used by an "
                    "imported repository from another GitHub URL."
                ),
            )
        elif repository_name in load_repositories() or get_repository_path(repository_name):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Repository name '{repository_name}' is already registered from "
                    "another source. Unregister it before importing this GitHub repository."
                ),
            )
        elif target.exists():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"A managed copy named '{repository_name}' already exists. "
                    "Remove it before importing."
                ),
            )
        job = import_control.reserve_import(repository_name, is_public_mode())
        if job is None:
            raise HTTPException(429, "An import is already in progress. Please wait until it finishes.")
        try:
            set_index_status(repository_name, "queued")
            background_tasks.add_task(
                import_control.run_import, job, run_github_import_task,
                repository.url, repository_name, str(target),
            )
        except Exception:
            import_control.release_import(repository_name, job)
            raise
  except HTTPException:
    raise
  except GitHubImportError as error:
    raise HTTPException(status_code=409, detail=str(error))
  except Exception:
    logger.exception("Could not start GitHub repository import for %s.", repository_name)
    raise HTTPException(
        status_code=500,
        detail="Could not start the GitHub repository import.",
    )

  return {
    "success": True,
    "repository": repository_name,
    "status": "queued",
    "already_imported": False,
    "cancel_token": job.token,
    "message": (
        f"Import started for '{repository_name}'. "
        "The repository will be cloned and indexed on this machine."
    ),
  }


@app.post("/index", response_model=IndexResponse, status_code=202)
async def index_repository(request: IndexRequest, background_tasks: BackgroundTasks):
  if is_public_mode():
    raise HTTPException(
        status_code=403,
        detail="Local folder indexing is disabled on the public demo. Import a public GitHub repository instead.",
    )
  try:
    canonical_repo_path = resolve_index_repository_path(request.repo_path)
    repository_name = canonical_repo_path.name
    with get_repo_lock(repository_name):
        if repository_name in repository_indexes.get_manifest_snapshot()["deleting"]:
            raise HTTPException(
                status_code=409,
                detail="Repository deletion is pending recovery.",
            )
        if get_index_status(repository_name) in {"queued", "indexing"}:
            raise HTTPException(
                status_code=409,
                detail="Repository indexing is already in progress.",
            )
        save_repository_path(repository_name, str(canonical_repo_path))
        set_index_status(repository_name, "queued")
        background_tasks.add_task(
            run_indexing_task,
            str(canonical_repo_path),
            repository_name,
        )
    return {"success": True, "repositories": repository_name, "message": "Repository indexing started."}

  except HTTPException:
        raise

  except ValueError as e:
        raise HTTPException(
            status_code=409,
            detail=str(e),
        )

  except Exception:
        raise HTTPException(
            status_code=500,
            detail="Internal server error.",
        )

@app.get(
    "/index/status/{repo_name}",
    response_model=IndexStatusResponse,
    response_model_exclude_none=True,
)
async def indexing_status(repo_name: str):
    status = get_index_status(repo_name)

    if status == "not_found":
        raise HTTPException(
            status_code=404,
            detail=f"No indexing status found for repository '{repo_name}'."
        )

    payload = {
        "repository": repo_name,
        "status": status
    }
    if status == "indexing":
        payload["progress"] = get_progress(repo_name)
    record = get_index_status_record(repo_name)
    if isinstance(record, dict) and record.get("detail"):
        payload["detail"] = record["detail"]
    return payload

@app.get("/capabilities")
async def capabilities():
    return {"local_indexing": not is_public_mode()}


@app.get("/repositories", response_model=RepositoryListResponse)
async def get_repositories():
    return {
        "repositories": load_repositories()
    }

@app.get(
    "/repositories/availability",
    response_model=RepositoryAvailabilityResponse,
)
async def get_repository_availability():
    repositories = load_repositories()
    try:
        return {
            "repositories": [
                {
                    "repository": repository,
                    "registered": True,
                    "index_usable": repository_has_chunks(repository),
                }
                for repository in repositories
            ]
        }
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="ChromaDB unavailable.",
        )

@app.get("/repositories/details", response_model=RepositoryDetailResponse)
async def get_repository_details():
    repositories = load_repositories()
    details = []

    try:
        for repository in repositories:
            chunk_count = get_repository_chunk_count(repository)
            indexed_file_count = get_repository_file_count(repository)
            # Retain file-state counts when an indexed file has no retrievable
            # chunks, while using Chroma metadata for absolute-path indexes.
            file_count = max(
                indexed_file_count,
                len(load_repository_state(repository)),
            )
            details.append(
                {
                    "repository": repository,
                    "registered": True,
                    "index_usable": chunk_count > 0,
                    "status": get_index_status(repository),
                    "file_count": file_count,
                    "chunk_count": chunk_count,
                }
            )
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="Repository storage unavailable.",
        )

    return {"repositories": details}

@app.delete("/repositories/{repo_name}")
async def remove_repository(repo_name: str):
    if is_public_mode():
        raise HTTPException(
            status_code=403,
            detail="Repository deletion is disabled on the public demo.",
        )
    try:
        with get_repo_lock(repo_name):
            if get_index_status(repo_name) in {"queued", "indexing"}:
                raise HTTPException(
                    status_code=409,
                    detail="Repository indexing is in progress.",
                )
            manifest = repository_indexes.get_manifest_snapshot()
            already_deleting = repo_name in manifest["deleting"]
            if repo_name not in load_repositories() and not already_deleting:
                raise HTTPException(
                    status_code=404,
                    detail="Repository not found."
                )
            repository_indexes.mark_deleting(repo_name)
            _finish_repository_deletion(repo_name)

        return {
            "success": True,
            "message": f"Repository '{repo_name}' deleted successfully."
        }

    except HTTPException:
        raise

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Failed to delete repository."
        )


def _finish_repository_deletion(repo_name):
    """Idempotently finish a deletion whose durable marker is already set."""
    root = get_repository_path(repo_name)
    delete_repository_index_data(repo_name)
    delete_repository_state(repo_name, root)
    delete_repository_chunks(repo_name)
    delete_repository(repo_name)
    delete_repository_path(repo_name)
    clear_index_status(repo_name)
    repository_indexes.complete_deletion(repo_name)
    if delete_imported_repository_clone(repo_name):
        logger.info("Removed managed clone for imported repository %s.", repo_name)


if (FRONTEND_DIST / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=FRONTEND_DIST / "assets"),
        name="frontend-assets",
    )


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_frontend(full_path: str):
    """Serve the built React app on the public deployment."""
    if not is_public_mode():
        raise HTTPException(status_code=404, detail="Not Found.")
    if full_path:
        candidate = (FRONTEND_DIST / full_path).resolve()
        try:
            candidate.relative_to(FRONTEND_DIST.resolve())
        except ValueError:
            raise HTTPException(status_code=404, detail="Not Found.") from None
        if candidate.is_file():
            return FileResponse(candidate)
    index_file = FRONTEND_DIST / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    raise HTTPException(status_code=404, detail="Frontend build is not available.")
