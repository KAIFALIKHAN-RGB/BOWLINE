import json
import os
from filelock import FileLock
from src.utils.atomic_json import atomic_write_json

REPO_FILE = "data/repositories.json"

LOCK_FILE = "data/repositories.lock"


def load_repositories():
    if not os.path.exists(REPO_FILE):
        return []

    with open(REPO_FILE, "r") as f:
        return json.load(f)


def save_repository(repo_name):
    with FileLock(LOCK_FILE):
      repos = load_repositories()

      if repo_name not in repos:
        repos.append(repo_name)
        atomic_write_json(REPO_FILE, repos)

def delete_repository(repo_name):
    with FileLock(LOCK_FILE):
        repos = load_repositories()

        if repo_name not in repos:
            return False

        repos.remove(repo_name)
        atomic_write_json(REPO_FILE, repos)

        return True
