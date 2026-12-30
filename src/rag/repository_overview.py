"""Whole-repository overview evidence for repository-scoped questions."""

import ast
import re
from pathlib import Path

from src.ingestion.loader import load_python_file
from src.utils.repository_paths import get_repository_path


MAX_README_CHARS = 6000
MAX_MANIFEST_CHARS = 1500
MAX_LISTED_FILES = 60
MAX_FILE_BYTES = 64_000
MAX_SYMBOL_LIST_CHARS = 6000
MAX_SOURCE_FILES = 3
MAX_SOURCE_CHARS = 1200

_README_NAMES = ("readme.md", "readme.rst", "readme.txt", "readme")
_MANIFEST_NAMES = ("pyproject.toml", "requirements.txt", "package.json", "setup.cfg")

_SUBJECT = (
    r"(?:(?:this|that|the|our|my)\s+)?"
    r"(?:repository|repo|project|codebase|code\s+base|application|app|system)"
)
_TARGET = rf"(?:{_SUBJECT}|it|this|that)"
_LEAD = r"^\s*(?:so\s+|hey[, ]+|okay[, ]+|ok[, ]+)?"
_OVERVIEW_PATTERN = re.compile(
    rf"{_LEAD}(?:"
    rf"what(?:'s|\s+is|\s+are)?\s+{_TARGET}"
    rf"(?:\s+(?:about|for|used\s+for|built\s+for|built\s+to\s+do|meant\s+for))?\s*\??\s*$"
    rf"|what(?:'s|\s+is|\s+are)\s+{_TARGET}\s+(?:about|for|used\s+for|built\s+for)\b"
    rf"|what\s+(?:does|do)\s+{_TARGET}\s+"
    rf"(?:do|does|contain|contains|have|has|include|includes|perform|performs|"
    rf"provide|provides|offer|offers|cover|covers|support|supports)\b"
    rf"|what\s+(?:can|does|do)\s+{_TARGET}\s+"
    rf"(?:do|perform|provide|offer|contain|include|support|build|implement|solve)\b"
    rf"|what\s+{_TARGET}\s+"
    rf"(?:does|do|is|are|contains?|has|have|includes?|provides?|offers?|performs?)\b"
    rf"|what\s+{_TARGET}\s+can\s+(?:do|perform|provide|offer)\b"
    rf"|what\s+(?:is|are)\s+(?:the\s+)?(?:purpose|goal|overview|summary)\s+of\s+{_TARGET}\b"
    rf"|(?:describe|explain|summari[sz]e|overview\s+of|summary\s+of|"
    rf"tell\s+me\s+about|talk\s+about)\s+{_TARGET}\b"
    rf"|give\s+(?:me\s+)?(?:an?\s+)?(?:overview|summary|idea|explanation)"
    rf"(?:\s+(?:of|about))?\s+{_TARGET}\b"
    rf")",
    re.IGNORECASE,
)


def is_repository_overview_question(question):
    """Return True for whole-repository overview questions."""
    if not isinstance(question, str):
        return False
    return bool(_OVERVIEW_PATTERN.search(question.strip()))


def _find_root_file(root, names):
    try:
        entries = {
            entry.name.lower(): entry
            for entry in root.iterdir()
            if entry.is_file() and not entry.is_symlink()
        }
    except OSError:
        return None
    for name in names:
        entry = entries.get(name)
        if entry is not None:
            return entry
    return None


def _read_text_file(path, limit):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size == 0 or path.stat().st_size > 4 * 1024 * 1024:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    text = text.strip()
    if not text:
        return None
    return text[:limit]


def _module_summary(path, relative_path):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        code = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    docstring = ""
    classes = []
    functions = []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        tree = None
    if tree is not None:
        docstring = " ".join((ast.get_docstring(tree) or "").split())[:300]
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes.append(node.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append(node.name)
    return {
        "relative_path": relative_path,
        "docstring": docstring,
        "classes": classes[:10],
        "functions": functions[:15],
        "code": code,
    }


def _file_priority(relative_path):
    path = Path(relative_path)
    stem = path.stem.lower()
    important = {"main", "app", "server", "cli", "__main__", "run", "manage", "core"}
    return (
        0 if stem in important else 1,
        len(path.parts),
        relative_path.lower(),
    )


def _source_from_summary(repository, summary):
    code = summary["code"].strip()
    if not code:
        return None
    snippet = code[:MAX_SOURCE_CHARS].rstrip()
    relative_path = summary["relative_path"]
    return {
        "code": snippet,
        "metadata": {
            "repository": repository,
            "file_path": relative_path,
            "name": Path(relative_path).stem,
            "type": "module",
            "start_line": 1,
            "end_line": max(1, len(snippet.splitlines())),
            "parameters": "",
            "parent_class": "None",
            "return_type": "None",
        },
        "distance": 0.0,
        "similarity": 100.0,
        "ranking_score": 100.0,
        "source_origin": "vector",
    }


def build_repository_overview(repository):
    """Build overview context and Python sources for one registered repository."""
    root_path = get_repository_path(repository)
    if not root_path:
        return None
    try:
        root = Path(root_path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not root.is_dir():
        return None

    sections = [f"Repository name: {repository}"]

    readme = _find_root_file(root, _README_NAMES)
    readme_text = None
    if readme is not None:
        readme_text = _read_text_file(readme, MAX_README_CHARS)
        if readme_text:
            sections.append(f"README ({readme.name}):\n{readme_text}")

    manifest_sections = []
    for name in _MANIFEST_NAMES:
        manifest = _find_root_file(root, (name,))
        if manifest is None:
            continue
        manifest_text = _read_text_file(manifest, MAX_MANIFEST_CHARS)
        if manifest_text:
            manifest_sections.append(f"{manifest.name}:\n{manifest_text}")
    if manifest_sections:
        sections.append("PROJECT FILES:\n" + "\n\n".join(manifest_sections))

    relative_paths = []
    try:
        python_files = load_python_file(root)
    except Exception:
        python_files = []
    for file_path in python_files:
        try:
            resolved = Path(file_path).resolve(strict=True)
            relative_paths.append(resolved.relative_to(root).as_posix())
        except (OSError, RuntimeError, ValueError):
            continue

    summaries = []
    for relative_path in sorted(set(relative_paths), key=_file_priority):
        if len(summaries) >= MAX_LISTED_FILES:
            break
        summary = _module_summary(root / relative_path, relative_path)
        if summary is not None:
            summaries.append(summary)

    symbol_lines = []
    used_chars = 0
    for summary in sorted(summaries, key=lambda item: _file_priority(item["relative_path"])):
        parts = [summary["relative_path"]]
        if summary["docstring"]:
            parts.append(f"docstring: {summary['docstring']}")
        if summary["classes"]:
            parts.append("classes: " + ", ".join(summary["classes"]))
        if summary["functions"]:
            parts.append("functions: " + ", ".join(summary["functions"]))
        line = " | ".join(parts)
        if used_chars + len(line) + 1 > MAX_SYMBOL_LIST_CHARS:
            break
        symbol_lines.append(line)
        used_chars += len(line) + 1
    if symbol_lines:
        sections.append("PYTHON FILES AND SYMBOLS:\n" + "\n".join(symbol_lines))

    if len(sections) == 1:
        return None

    sources = []
    for summary in sorted(summaries, key=lambda item: _file_priority(item["relative_path"])):
        if len(sources) >= MAX_SOURCE_FILES:
            break
        source = _source_from_summary(repository, summary)
        if source is not None:
            sources.append(source)

    overview = {"context": "\n\n".join(sections), "sources": sources}
    if not sources and readme is not None and readme_text:
        overview["readme"] = readme.name
    return overview
