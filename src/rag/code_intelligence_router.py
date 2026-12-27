"""Targeted code-intelligence evidence for broad repository questions.

Questions such as "How does the application start?", "Which routes exist?" or
"FastAPI" carry little exact-symbol signal for vector retrieval. This module
detects those intents and builds grounded evidence directly from repository
source, symbols, manifests, and the import graph. The vector admission
threshold is never changed; the pipeline uses targeted evidence only for the
detected intents and falls back to vector search when no targeted evidence
exists.
"""

import ast
import os
import re
import time
from collections import OrderedDict
from pathlib import Path

from src.utils.repository_paths import get_repository_path


MAX_ENTRY_FILES = 2
MAX_SETUP_FILES = 2
MAX_ROUTE_SNIPPETS = 12
MAX_ROUTE_FILES = 2
MAX_FRAMEWORK_FILES = 2
MAX_MANIFEST_FILES = 3
MAX_IMPORT_STATEMENTS = 15
MAX_CODE_CHARACTERS = 1800
MAX_FILE_BYTES = 512_000

_IGNORED_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".pytest_cache",
    "tests",
})
_ENTRY_STEMS = frozenset({
    "__main__",
    "main",
    "server",
    "app",
    "run",
    "cli",
    "manage",
    "wsgi",
    "asgi",
    "entrypoint",
})
_APP_SUBJECT = (
    r"(?:app|application|server|system|project|program|service|api|"
    r"backend|backend\s+server)"
)

_FRAMEWORK_ALIASES = {
    "fastapi": ("fastapi",),
    "flask": ("flask",),
    "django": ("django",),
    "starlette": ("starlette",),
    "express": ("express",),
    "next.js": ('"next"', "next/", "next.js"),
    "nextjs": ('"next"', "next/", "next.js"),
    "react": ("react",),
    "vite": ("vite",),
    "streamlit": ("streamlit",),
    "gradio": ("gradio",),
    "chromadb": ("chromadb",),
    "uvicorn": ("uvicorn",),
    "sqlalchemy": ("sqlalchemy",),
    "pydantic": ("pydantic",),
    "tailwind": ("tailwind",),
    "typescript": ("typescript",),
    "sentence-transformers": ("sentence-transformers", "sentence_transformers"),
}
# Frameworks that identify a web/UI stack for generic "which framework" questions.
_CORE_FRAMEWORKS = (
    "fastapi",
    "flask",
    "django",
    "starlette",
    "express",
    "next.js",
    "react",
    "vite",
    "streamlit",
    "gradio",
    "tailwind",
    "sqlalchemy",
)
_MANIFEST_PATHS = (
    "requirements.txt",
    "requirements-deploy.txt",
    "pyproject.toml",
    "setup.cfg",
    "package.json",
    "frontend/package.json",
)
_FRONTEND_EXTENSIONS = frozenset({
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".vue",
    ".svelte",
})

_STARTUP_PATTERN = re.compile(
    rf"\b(?:entry[\s-]?point|startup|start[\s-]?up|bootstrap(?:ping)?|"
    rf"how\s+(?:does|do)\s+(?:the\s+|this\s+|my\s+|our\s+)?{_APP_SUBJECT}\s+"
    rf"(?:start|starts|boot|boots|run|runs|launch|launches|begin|begins|"
    rf"initialize|initializes|initialise|initialises)\b|"
    rf"how\s+(?:is|are)\s+(?:the\s+|this\s+|my\s+|our\s+)?{_APP_SUBJECT}\s+"
    rf"(?:started|booted|launched|initialized|initialised|run)\b|"
    rf"where\s+(?:does|do|is)\s+(?:the\s+|this\s+)?{_APP_SUBJECT}\s+"
    rf"(?:start|starts|begin|begins|boot)\b|"
    rf"how\s+(?:do|can|should)\s+(?:i|you|we)\s+(?:start|run|launch)\s+"
    rf"(?:the\s+|this\s+)?{_APP_SUBJECT}\b|"
    rf"how\s+to\s+(?:start|run|launch)\s+(?:the\s+|this\s+)?{_APP_SUBJECT}\b|"
    rf"where\s+is\s+the\s+main\s+(?:function|entry|file)\b|"
    rf"main\s+entry\s+point\b)\b",
    re.IGNORECASE,
)
_ROUTING_PATTERN = re.compile(
    r"\b(?:routes?|routing|route\s+handlers?|endpoints?|api\s+routes?|url\s+paths?|"
    r"http\s+paths?|request\s+han(?:dler|dlers|dling)s?|api\s+router|include_router|"
    r"which\s+urls?|what\s+urls?)\b",
    re.IGNORECASE,
)
_FRAMEWORK_PATTERN = re.compile(
    r"\b(?:what|which)\s+(?:[a-z][\w.-]*\s+){0,2}(?:frameworks?|tech\s+stack|stack|libraries)\b|"
    r"\btech\s+stack\b|\b(?:"
    + "|".join(re.escape(name) for name in _FRAMEWORK_ALIASES)
    + r")\b",
    re.IGNORECASE,
)
_ROUTE_DECORATOR_BASES = frozenset({"app", "router", "application", "api", "bp", "blueprint"})
_ROUTE_DECORATOR_METHODS = frozenset({
    "get",
    "post",
    "put",
    "delete",
    "patch",
    "options",
    "head",
    "websocket",
    "route",
    "api_route",
})
_APP_FACTORIES = frozenset({"FastAPI", "Flask", "Starlette"})


def detect_code_intelligence_intents(question):
    """Return the targeted intents that apply to a repository question."""
    if not isinstance(question, str) or not question.strip():
        return []
    text = question.strip()
    intents = []
    if _STARTUP_PATTERN.search(text):
        intents.append("startup")
    if _ROUTING_PATTERN.search(text):
        intents.append("routing")
    if _FRAMEWORK_PATTERN.search(text):
        intents.append("framework")
    return intents


def is_code_intelligence_question(question):
    """Return True when a question should use targeted code intelligence."""
    return bool(detect_code_intelligence_intents(question))


def _make_chunk(repository, file_path, name, chunk_type, start_line, end_line, code):
    return {
        "code": code,
        "metadata": {
            "repository": repository,
            "file_path": file_path,
            "name": name,
            "type": chunk_type,
            "start_line": start_line,
            "end_line": end_line,
            "parameters": "",
            "parent_class": "None",
            "return_type": "None",
        },
        "distance": 0.0,
        "semantic_similarity": 100.0,
        "similarity": 100.0,
        "admission_score": 100.0,
        "symbol_match": "none",
        "symbol_bonus": 0.0,
        "path_adjustment": 0.0,
        "ranking_score": 100.0,
        "source_origin": "vector",
    }


def _read_python_source(relative, path):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size == 0 or path.stat().st_size > MAX_FILE_BYTES:
            return None
        code = path.read_text(encoding="utf-8")
        tree = ast.parse(code)
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
        return None
    return {
        "relative": relative,
        "code": code,
        "lines": code.splitlines(),
        "tree": tree,
    }


def _walk_files(root, extensions=None):
    for current_root, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            name
            for name in dirs
            if name not in _IGNORED_DIRS and not name.startswith(".")
        )
        current = Path(current_root)
        for name in sorted(files):
            candidate = current / name
            if extensions is not None and candidate.suffix.lower() not in extensions:
                continue
            yield candidate


def _load_sources(root):
    sources = []
    for candidate in _walk_files(root, {".py"}):
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            relative = candidate.relative_to(root).as_posix()
        except (OSError, RuntimeError, ValueError):
            continue
        source = _read_python_source(relative, candidate)
        if source is not None:
            sources.append(source)
    return sorted(sources, key=lambda item: item["relative"])


def _is_main_guard_test(test):
    if (
        not isinstance(test, ast.Compare)
        or len(test.ops) != 1
        or len(test.comparators) != 1
    ):
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    matched = []
    for side in (test.left, test.comparators[0]):
        if isinstance(side, ast.Name) and side.id == "__name__":
            matched.append("__name__")
        elif isinstance(side, ast.Constant) and side.value == "__main__":
            matched.append("__main__")
    return sorted(matched) == ["__main__", "__name__"]


def _has_main_guard(tree):
    return any(
        isinstance(node, ast.If) and _is_main_guard_test(node.test)
        for node in tree.body
    )


def _entry_rank(source):
    relative = source["relative"]
    stem = Path(relative).stem.lower()
    guarded = _has_main_guard(source["tree"])
    if stem in _ENTRY_STEMS and guarded:
        tier = 0
    elif stem in _ENTRY_STEMS:
        tier = 1
    elif guarded:
        tier = 2
    else:
        return None
    return (tier, len(Path(relative).parts), relative)


def _module_setup_text(source, max_chars=MAX_CODE_CHARACTERS):
    """Return imports and top-level statements, skipping function bodies."""
    lines = source["lines"]
    selected = []
    used = 0
    import_statements = 0
    for node in source["tree"].body:
        is_import = isinstance(node, (ast.Import, ast.ImportFrom))
        if is_import and import_statements >= MAX_IMPORT_STATEMENTS:
            continue
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = node.lineno
        end = getattr(node, "end_lineno", node.lineno) or node.lineno
        text = "\n".join(lines[start - 1:end]).rstrip()
        if not text.strip():
            continue
        if used + len(text) + 1 > max_chars:
            continue
        selected.append((start, end, text))
        used += len(text) + 1
        if is_import:
            import_statements += 1
    if not selected:
        return None
    return {
        "code": "\n".join(item[2] for item in selected),
        "start_line": selected[0][0],
        "end_line": selected[-1][1],
    }


def _trim_code(code, limit=MAX_CODE_CHARACTERS):
    return code[:limit].rstrip()


def _defines_app(tree):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        value = node.value
        if not isinstance(value, ast.Call):
            continue
        func = value.func
        if isinstance(func, ast.Name) and func.id in _APP_FACTORIES:
            return True
        if isinstance(func, ast.Attribute) and func.attr in _APP_FACTORIES:
            return True
    return False


def _decorator_parts(decorator):
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
        return target.value.id, target.attr
    return None, None


def _is_route_decorator(decorator):
    base, attr = _decorator_parts(decorator)
    if attr is None:
        return False
    if attr in {"route", "api_route", "websocket"}:
        return True
    return attr in _ROUTE_DECORATOR_METHODS and base.lower() in _ROUTE_DECORATOR_BASES


def _route_entries(source):
    """Return compact route-map entries as (start_line, text)."""
    lines = source["lines"]
    entries = []
    for node in ast.walk(source["tree"]):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(_is_route_decorator(d) for d in node.decorator_list):
            continue
        decorator_lines = []
        start_line = node.lineno
        for decorator in node.decorator_list:
            end = getattr(decorator, "end_lineno", decorator.lineno) or decorator.lineno
            start_line = min(start_line, decorator.lineno)
            for number in range(decorator.lineno, end + 1):
                decorator_lines.append(lines[number - 1].strip())
        signature_end = node.lineno
        while signature_end <= len(lines) and not lines[signature_end - 1].rstrip().endswith(":"):
            signature_end += 1
        signature = " ".join(
            line.strip() for line in lines[node.lineno - 1:signature_end]
        )
        text = "\n".join(decorator_lines + [signature])
        entries.append((start_line, text))
    entries.sort(key=lambda item: item[0])
    return entries


def _module_map(sources):
    mapping = {}
    for source in sources:
        parts = list(Path(source["relative"]).with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            mapping[".".join(parts)] = source["relative"]
    return mapping


def _resolve_module(name, module_map):
    parts = name.split(".")
    while parts:
        candidate = ".".join(parts)
        if candidate in module_map:
            return module_map[candidate]
        parts.pop()
    return None


def _imported_relative_files(source, module_map):
    """Resolve repository-local imports of one file using the module map."""
    targets = []
    package_parts = list(Path(source["relative"]).with_suffix("").parts)[:-1]
    for node in ast.walk(source["tree"]):
        if isinstance(node, ast.Import):
            for alias in node.names:
                target = _resolve_module(alias.name, module_map)
                if target and target not in targets:
                    targets.append(target)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if not node.module:
                    continue
                target = _resolve_module(node.module, module_map)
            else:
                if node.level > len(package_parts) + 1:
                    continue
                base = package_parts[: len(package_parts) - node.level + 1]
                if node.module:
                    base = base + node.module.split(".")
                if not base:
                    continue
                target = _resolve_module(".".join(base), module_map)
            if target and target not in targets:
                targets.append(target)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Server runners such as uvicorn use "package.module:attribute".
            text = node.value.strip()
            if ":" in text and " " not in text:
                target = _resolve_module(text.split(":", 1)[0], module_map)
                if target and target not in targets:
                    targets.append(target)
    return targets


def _startup_evidence(repository, root, sources):
    chunks = []
    ranked = []
    for source in sources:
        rank = _entry_rank(source)
        if rank is not None:
            ranked.append((rank, source))
    ranked.sort(key=lambda item: item[0])
    entries = []
    if ranked:
        best_tier = ranked[0][0][0]
        entries = [
            source for rank, source in ranked if rank[0] == best_tier
        ][:MAX_ENTRY_FILES]

    related = []
    if entries:
        module_map = _module_map(sources)
        by_relative = {source["relative"]: source for source in sources}
        seen_related = {entry["relative"] for entry in entries}
        # Follow one imported setup file per entry first, so each entry point
        # keeps its own evidence before a second import is added.
        candidates = [
            _imported_relative_files(entry, module_map) for entry in entries
        ]
        depth = 0
        while len(related) < MAX_SETUP_FILES and any(
            depth < len(items) for items in candidates
        ):
            for items in candidates:
                if depth >= len(items):
                    continue
                target = items[depth]
                if target in by_relative and target not in seen_related:
                    seen_related.add(target)
                    related.append(by_relative[target])
                if len(related) >= MAX_SETUP_FILES:
                    break
            depth += 1

    for entry in entries:
        code = _trim_code(entry["code"])
        chunks.append(
            _make_chunk(
                repository,
                entry["relative"],
                Path(entry["relative"]).stem,
                "module",
                1,
                max(1, len(code.splitlines())),
                code,
            )
        )
    # Prefer imported setup files that create the application object.
    related.sort(key=lambda source: 0 if _defines_app(source["tree"]) else 1)
    for source in related:
        setup = _module_setup_text(source)
        if setup:
            chunks.append(
                _make_chunk(
                    repository,
                    source["relative"],
                    Path(source["relative"]).stem,
                    "module",
                    setup["start_line"],
                    setup["end_line"],
                    setup["code"],
                )
            )
    if not chunks:
        for source in sources:
            if _defines_app(source["tree"]):
                setup = _module_setup_text(source)
                if setup:
                    chunks.append(
                        _make_chunk(
                            repository,
                            source["relative"],
                            Path(source["relative"]).stem,
                            "module",
                            setup["start_line"],
                            setup["end_line"],
                            setup["code"],
                        )
                    )
                break
    return chunks


def _routing_evidence(repository, sources):
    chunks = []
    app_source = None
    grouped = OrderedDict()
    for source in sources:
        if app_source is None and _defines_app(source["tree"]):
            app_source = source
        entries = _route_entries(source)
        if entries:
            grouped[source["relative"]] = entries

    ordered_files = list(grouped)
    if app_source is not None and app_source["relative"] in grouped:
        ordered_files.sort(key=lambda path: 0 if path == app_source["relative"] else 1)

    for relative in ordered_files[:MAX_ROUTE_FILES]:
        entries = grouped[relative][:MAX_ROUTE_SNIPPETS]
        code = f"# {relative}\n" + "\n".join(text for _line, text in entries)
        chunks.append(
            _make_chunk(
                repository,
                relative,
                "routes",
                "module",
                entries[0][0],
                entries[-1][0],
                _trim_code(code),
            )
        )

    if app_source is not None:
        setup = _module_setup_text(app_source)
        if setup:
            chunks.append(
                _make_chunk(
                    repository,
                    app_source["relative"],
                    Path(app_source["relative"]).stem,
                    "module",
                    setup["start_line"],
                    setup["end_line"],
                    setup["code"],
                )
            )
    return chunks


def _manifest_paths(root):
    paths = []
    seen = set()
    candidates = [root / relative for relative in _MANIFEST_PATHS]
    try:
        candidates.extend(sorted(root.glob("requirements*.txt")))
    except OSError:
        pass
    for candidate in candidates:
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            relative = candidate.resolve().relative_to(root).as_posix()
        except (OSError, RuntimeError, ValueError):
            continue
        if relative in seen:
            continue
        seen.add(relative)
        paths.append((relative, candidate))
    return paths


def _read_text_lines(path):
    try:
        if path.stat().st_size == 0 or path.stat().st_size > MAX_FILE_BYTES:
            return []
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _line_matches_framework(line, framework):
    lowered = line.lower()
    return any(alias in lowered for alias in _FRAMEWORK_ALIASES[framework])


def _named_frameworks(question):
    lowered = question.lower()
    found = []
    for framework in _FRAMEWORK_ALIASES:
        for alias in _FRAMEWORK_ALIASES[framework]:
            token = alias.strip('"').strip("/")
            if not token:
                continue
            if re.search(rf"(?<![\w.-]){re.escape(token)}(?![\w-])", lowered):
                if framework not in found:
                    found.append(framework)
                break
    return found


def _matches_module(module_name, import_names):
    lowered = (module_name or "").lower()
    return any(
        lowered == name or lowered.startswith(name + ".")
        for name in import_names
    )


def _import_names(framework):
    names = []
    for alias in _FRAMEWORK_ALIASES[framework]:
        candidate = alias.replace("-", "_")
        if candidate.startswith('"') or "/" in candidate or "." in candidate:
            continue
        if candidate not in names:
            names.append(candidate)
    return names


def _python_imports_framework(source, import_names):
    for node in ast.walk(source["tree"]):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _matches_module(alias.name, import_names):
                    return True
        elif isinstance(node, ast.ImportFrom) and node.module:
            if _matches_module(node.module, import_names):
                return True
    return False


def _frontend_import_evidence(repository, root, framework):
    chunks = []
    aliases = [
        alias.strip('"').rstrip("/")
        for alias in _FRAMEWORK_ALIASES[framework]
    ]
    aliases = [alias for alias in aliases if alias]
    if not aliases:
        return chunks
    chosen = "|".join(re.escape(alias) for alias in aliases)
    pattern = re.compile(
        rf"(?:from\s+['\"](?:{chosen})(?:[-/][^'\"]*)?['\"]|"
        rf"require\(\s*['\"](?:{chosen})(?:[-/][^'\"]*)?['\"]|"
        rf"import\s+['\"](?:{chosen})(?:[-/][^'\"]*)?['\"])"
    )
    found = []
    for candidate in _walk_files(root, _FRONTEND_EXTENSIONS):
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            relative = candidate.relative_to(root).as_posix()
            if candidate.stat().st_size > MAX_FILE_BYTES:
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        lines = _read_text_lines(candidate)
        matches = [
            (number, line.strip())
            for number, line in enumerate(lines, 1)
            if pattern.search(line)
        ]
        if matches:
            found.append((relative, matches))
        if len(found) >= MAX_FRAMEWORK_FILES:
            break
    for relative, matches in found:
        matches = matches[:3]
        code = "\n".join(line for _number, line in matches)
        chunks.append(
            _make_chunk(
                repository,
                relative,
                "imports",
                "module",
                matches[0][0],
                matches[-1][0],
                _trim_code(code),
            )
        )
    return chunks


def _framework_manifest_evidence(repository, manifests, named, frameworks):
    """Return dependency chunks and the frameworks detected in manifests."""
    per_file = []
    detected = []
    targets = list(named) if named else list(frameworks)
    manifest_lines = [
        (relative, _read_text_lines(path)) for relative, path in manifests
    ]
    for framework in targets:
        for relative, lines in manifest_lines:
            if any(_line_matches_framework(line, framework) for line in lines):
                if framework not in detected:
                    detected.append(framework)
                break
    if named:
        # One manifest is enough per named framework; prefer the first one.
        chosen_files = []
        for framework in named:
            for relative, lines in manifest_lines:
                if any(_line_matches_framework(line, framework) for line in lines):
                    if relative not in chosen_files:
                        chosen_files.append(relative)
                    break
    else:
        chosen_files = [
            relative
            for relative, lines in manifest_lines
            if any(
                _line_matches_framework(line, framework)
                for framework in targets
                for line in lines
            )
        ]
    for relative, lines in manifest_lines:
        if relative not in chosen_files:
            continue
        selected = []
        for framework in targets:
            for number, line in enumerate(lines, 1):
                if _line_matches_framework(line, framework):
                    selected.append((number, line.rstrip()))
        if not selected:
            continue
        selected = sorted(set(selected))[:MAX_ROUTE_SNIPPETS]
        per_file.append((relative, selected))
    chunks = []
    for relative, selected in per_file[:MAX_MANIFEST_FILES]:
        code = "\n".join(line for _number, line in selected)
        chunks.append(
            _make_chunk(
                repository,
                relative,
                "dependencies",
                "manifest",
                selected[0][0],
                selected[-1][0],
                _trim_code(code),
            )
        )
    return chunks, detected


def _framework_evidence(repository, root, question, sources):
    named = _named_frameworks(question)
    manifests = _manifest_paths(root)
    manifest_chunks, _detected = _framework_manifest_evidence(
        repository, manifests, named, _CORE_FRAMEWORKS
    )
    if named:
        target_frameworks = named
    else:
        # No framework was named: use what the dependency manifests contain.
        detected = []
        for _relative, path in manifests:
            lines = _read_text_lines(path)
            for framework in _CORE_FRAMEWORKS:
                if framework not in detected and any(
                    _line_matches_framework(line, framework) for line in lines
                ):
                    detected.append(framework)
        target_frameworks = detected

    chunks = list(manifest_chunks)

    for framework in target_frameworks:
        import_names = _import_names(framework)
        matching = []
        if import_names:
            for source in sources:
                if _python_imports_framework(source, import_names):
                    matching.append(source)
            matching.sort(
                key=lambda source: (
                    0 if _defines_app(source["tree"]) else 1,
                    0 if _route_entries(source) else 1,
                    source["relative"],
                )
            )
            for source in matching[:MAX_FRAMEWORK_FILES]:
                setup = _module_setup_text(source)
                if setup:
                    chunks.append(
                        _make_chunk(
                            repository,
                            source["relative"],
                            Path(source["relative"]).stem,
                            "module",
                            setup["start_line"],
                            setup["end_line"],
                            setup["code"],
                        )
                    )
        chunks.extend(_frontend_import_evidence(repository, root, framework))

    return chunks


def _dedupe(chunks):
    seen = set()
    unique = []
    for chunk in chunks:
        metadata = chunk["metadata"]
        key = (
            metadata.get("file_path"),
            metadata.get("start_line"),
            metadata.get("end_line"),
            metadata.get("name"),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(chunk)
    return unique


def build_code_intelligence_evidence(question, repository, k=3, intents=None):
    """Build targeted evidence chunks for one repository question."""
    if not repository:
        return None
    intents = (
        list(intents)
        if intents is not None
        else detect_code_intelligence_intents(question)
    )
    if not intents:
        return None
    repository_path = get_repository_path(repository)
    if not repository_path:
        return None
    try:
        root = Path(repository_path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not root.is_dir():
        return None

    started = time.perf_counter()
    sources = _load_sources(root)
    chunks = []
    if "startup" in intents:
        chunks.extend(_startup_evidence(repository, root, sources))
    if "routing" in intents:
        chunks.extend(_routing_evidence(repository, sources))
    if "framework" in intents:
        chunks.extend(_framework_evidence(repository, root, question, sources))
    chunks = _dedupe(chunks)
    if not chunks:
        return None
    return {
        "sources": chunks,
        "intents": intents,
        "retrieval_time_ms": round((time.perf_counter() - started) * 1000, 2),
    }
