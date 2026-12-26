"""Build the preloaded demo index inside the deployment image."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.indexing.indexer import index_codebase  # noqa: E402


if __name__ == "__main__":
    index_codebase(str(PROJECT_ROOT))
    print(f"Indexed demo repository: {PROJECT_ROOT.name}")
