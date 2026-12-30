"""Read-only structural overview of one operator-configured local folder.

The tool returns names, sizes and import relationships, never file bodies, and
it is off unless REPO_OVERVIEW_ROOT names a folder on the agent's machine.
"""

import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from langchain.tools import tool

ROOT_ENV = "REPO_OVERVIEW_ROOT"
MAX_FILES = 400
MAX_FILE_BYTES = 1_000_000
MAX_TYPES_PER_FILE = 8
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".vs", ".vscode", ".idea", ".ua", ".understand-anything",
    "node_modules", "bin", "obj", "dist", "build", "out", "target", ".next",
    ".venv", "venv", "__pycache__", ".pytest_cache", ".turbo", "coverage",
}
LANGUAGES = {
    ".cs": "C#", ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".rb": "Ruby",
    ".php": "PHP", ".swift": "Swift", ".c": "C", ".h": "C", ".cpp": "C++", ".hpp": "C++",
    ".csproj": "MSBuild", ".props": "MSBuild", ".sln": "MSBuild", ".slnx": "MSBuild",
    ".json": "JSON", ".yaml": "YAML", ".yml": "YAML", ".toml": "TOML", ".xml": "XML",
    ".md": "Markdown", ".html": "HTML", ".css": "CSS", ".sql": "SQL", ".sh": "Shell",
    ".ps1": "PowerShell",
}
JS_SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/index.ts", "/index.tsx", "/index.js")

CS_NAMESPACE = re.compile(r"^\s*namespace\s+([\w.]+)", re.M)
CS_USING = re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?([\w.]+)\s*;", re.M)
CS_TYPE = re.compile(
    r"^\s*(?:(?:public|internal|private|protected|static|sealed|abstract|partial|readonly|file)\s+)*"
    r"(?:class|interface|record(?:\s+(?:struct|class))?|struct|enum)\s+(\w+)",
    re.M,
)
CS_PROJECT_REF = re.compile(r"<ProjectReference\s+Include=\"([^\"]+)\"")
PY_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M)
PY_TYPE = re.compile(r"^class\s+(\w+)", re.M)
JS_IMPORT = re.compile(r"""(?:from\s+|import\s+|require\(\s*)['"](\.{1,2}/[^'"]+)['"]""")
JS_TYPE = re.compile(r"^\s*export\s+(?:default\s+)?(?:abstract\s+)?(?:class|interface|function)\s+(\w+)", re.M)


def configured_root() -> Path | None:
    value = os.environ.get(ROOT_ENV, "").strip()
    if not value:
        return None
    root = Path(value).expanduser().resolve()
    return root if root.is_dir() else None


def _walk(root: Path):
    """Yield (relative posix path, absolute path) for readable text files inside root."""
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix.lower() not in LANGUAGES or path.is_symlink():
                continue
            try:
                # A junction or link must not let the walk leave the configured root.
                relative = path.resolve().relative_to(root)
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except (OSError, ValueError):
                continue
            yield relative.as_posix(), path


def _folder(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


def build_overview(root: Path) -> dict:
    files, texts = [], {}
    truncated = False
    for relative, path in _walk(root):
        if len(files) >= MAX_FILES:
            truncated = True
            break
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        suffix = path.suffix.lower()
        type_pattern = {".cs": CS_TYPE, ".py": PY_TYPE}.get(suffix) or (
            JS_TYPE if LANGUAGES[suffix] in {"TypeScript", "JavaScript"} else None
        )
        entry = {
            "path": relative,
            "folder": _folder(relative),
            "language": LANGUAGES[suffix],
            "lines": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
        }
        if type_pattern:
            types = list(dict.fromkeys(type_pattern.findall(text)))[:MAX_TYPES_PER_FILE]
            if types:
                entry["types"] = types
        files.append(entry)
        texts[relative] = (suffix, text)

    known = set(texts)
    namespace_files: dict[str, set[str]] = {}
    for relative, (suffix, text) in texts.items():
        if suffix == ".cs":
            for namespace in CS_NAMESPACE.findall(text):
                namespace_files.setdefault(namespace, set()).add(relative)
    python_modules = {
        relative[:-3].replace("/", ".").removesuffix(".__init__"): relative
        for relative in known
        if relative.endswith(".py")
    }

    links: Counter = Counter()
    for relative, (suffix, text) in texts.items():
        targets: set[str] = set()
        if suffix == ".cs":
            for namespace in CS_USING.findall(text):
                targets |= namespace_files.get(namespace, set())
        elif suffix == ".csproj":
            for reference in CS_PROJECT_REF.findall(text):
                target = os.path.normpath(
                    os.path.join(os.path.dirname(relative), reference.replace("\\", "/"))
                ).replace("\\", "/")
                if target in known:
                    targets.add(target)
        elif suffix == ".py":
            for first, second in PY_IMPORT.findall(text):
                module = first or second
                for name, target in python_modules.items():
                    if name == module or name.endswith("." + module):
                        targets.add(target)
        elif LANGUAGES[suffix] in {"TypeScript", "JavaScript"}:
            for specifier in JS_IMPORT.findall(text):
                base = os.path.normpath(
                    os.path.join(os.path.dirname(relative), specifier)
                ).replace("\\", "/")
                match = next((base + s for s in JS_SUFFIXES if base + s in known), None)
                if match:
                    targets.add(match)
        targets.discard(relative)
        for target in targets:
            if _folder(target) != _folder(relative):
                links[(_folder(relative), _folder(target))] += 1

    languages = Counter()
    for entry in files:
        languages[entry["language"]] += entry["lines"]
    return {
        "source": f"Local folder '{root.name}' read from the agent's disk",
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "is_sample": False,
        "contains_file_bodies": False,
        "truncated": truncated,
        "file_count": len(files),
        "total_lines": sum(entry["lines"] for entry in files),
        "lines_by_language": dict(languages.most_common()),
        "files": files,
        "folder_dependencies": [
            {"from": source, "to": target, "references": count}
            for (source, target), count in sorted(links.items(), key=lambda item: -item[1])
        ],
        "notes": (
            "folder_dependencies counts files in 'from' that import or reference files in "
            "'to', found by pattern matching on import statements; it can miss or "
            "over-count links. Paths are relative to the folder."
        ),
    }


@tool
def repo_overview():
    """
    Return the real structure of the one local code folder the operator configured:
    every file with its language, line count and declared type names, plus which
    folders reference which. It returns no file bodies. Use it when the user asks to
    see, map or visualize "my repo" or "the codebase". It takes no arguments and
    cannot read any other folder or fetch remote repositories.
    """
    root = configured_root()
    if root is None:
        return {
            "error": "not_configured",
            "message": f"No local folder is configured. The operator must set {ROOT_ENV} "
            "to an existing folder in the agent environment and restart the agent.",
        }
    return build_overview(root)
