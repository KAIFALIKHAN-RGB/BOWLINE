"""Uvicorn entry point for the Codebase RAG API.

Local runs bind to loopback only. Deployment mode (CODEBASE_PUBLIC_MODE=true)
binds to all interfaces and uses the host-provided PORT (default 8000).
"""

import os

PUBLIC_MODE_ENV = "CODEBASE_PUBLIC_MODE"
PUBLIC_MODE_TRUE_VALUES = {"1", "true", "yes", "on"}


def _is_public_mode():
    return os.environ.get(PUBLIC_MODE_ENV, "").strip().lower() in PUBLIC_MODE_TRUE_VALUES


def main():
    import uvicorn

    if _is_public_mode():
        host = "0.0.0.0"
        port = int(os.environ.get("PORT", "8000"))
    else:
        host = "127.0.0.1"
        port = 8000

    uvicorn.run(
        "src.api.app:app",
        host=host,
        port=port,
        reload=False,
    )


if __name__ == "__main__":
    main()
