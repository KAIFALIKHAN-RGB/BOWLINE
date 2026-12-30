"""Build the preloaded demo index inside the deployment image."""

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.indexing.indexer import index_codebase  # noqa: E402
from src.ingestion import github_import  # noqa: E402
from src.storage.chroma_store import repository_has_chunks  # noqa: E402


# Only these reviewed, immutable public snapshots are bundled with the demo.
# Never execute scripts, install packages, or follow submodules from a snapshot.
SNAPSHOTS = {
    "100-days-of-python": "737f8100a09940075d32189d8bdcb7a958cc1b01",
    "AI-RESUME-ANALYZER": "bfb53aca9020739e4094da4fa421733972553d21",
    "hotel-project": "92002c38b99b9c725d06c194966b51710d02fa30",
    "KAIFALIKHAN-RGB": "713202fe0e915bbd04c59f0daa77fbf712d96444",
    "OIBSIP": "2b9be8b581667be85934851cf54ba7616b20fb0a",
}


def preload():
    if Path("data").exists() or PROJECT_ROOT.name != "BOWLINE":
        raise RuntimeError("Build demo indexes only in a fresh deployment workspace.")
    github_import.MANAGED_DIR.mkdir(parents=True)
    index_codebase(str(PROJECT_ROOT))
    for name, revision in SNAPSHOTS.items():
        repo = github_import.parse_github_repository_url(f"https://github.com/KAIFALIKHAN-RGB/{name}")
        target = github_import.managed_clone_path(repo)
        target.mkdir()
        for args in (["init", "-q"], ["fetch", "--depth=1", "--no-tags", repo.clone_url, revision],
                     ["checkout", "-q", "--detach", revision]):
            subprocess.run(["git", *args], cwd=target, check=True, timeout=120)
        index_codebase(str(target))
        if not repository_has_chunks(name):
            raise RuntimeError(f"No searchable chunks in {name}")
        github_import.record_imported_repository(repo, target)
        print(f"Indexed {name} at {revision}", flush=True)


if __name__ == "__main__":
    preload()
