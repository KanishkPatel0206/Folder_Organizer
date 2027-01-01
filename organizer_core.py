"""
organizer_core.py
------------------
Core logic for the folder organizer: what may move, where it goes, moving it,
and undoing it. No GUI code, so it can be tested on its own.

Safety rules:
- build_plan and load_plan only look. They never change anything.
- Files are renamed into place on the same drive. Nothing is copied, deleted
  or overwritten, so a move either happens fully or not at all.
- Every step is written to an undo log before it is done.
"""

import json
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

LOG_DIR = ".organizer_logs"

EXTENSION_CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".heic", ".tiff"},
    "Documents/PDFs": {".pdf"},
    "Documents/Word": {".doc", ".docx", ".odt", ".rtf"},
    "Documents/Spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "Documents/Presentations": {".ppt", ".pptx", ".odp"},
    "Documents/Text": {".txt", ".md"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".iso"},
    "Installers": {".exe", ".msi", ".dmg", ".pkg"},
    "Video": {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".m4a"},
}

# Files that always stay where they are
PROTECTED_NAMES = {"desktop.ini", "thumbs.db", "agents.md", "claude.md"}
PROTECTED_EXTENSIONS = {
    ".code-workspace": "editor workspace",
    ".lnk": "shortcut", ".url": "shortcut",
    ".dll": "program file", ".sys": "program file", ".ini": "program file", ".dat": "program file",
    ".crdownload": "unfinished download", ".part": "unfinished download", ".partial": "unfinished download",
}

# If a folder holds any of these, its files belong together
PROJECT_MARKERS = {
    ".git", ".hg", ".svn", ".idea", ".vscode", ".claude", ".agents", ".env",
    "node_modules", "venv", ".venv", "site-packages", "pyvenv.cfg",
    "package.json", "pyproject.toml", "requirements.txt", "setup.py", "cargo.toml",
    "go.mod", "cmakelists.txt", "makefile",
    "uninstall.exe", "uninst.exe", "unins000.exe",
}
PROJECT_EXTENSIONS = {".sln", ".csproj", ".vcxproj", ".uproject"}
# A folder holding any of these, at any depth, breaks or loses its settings when moved
FIXED_IN_PLACE = {".vscode", ".idea", ".claude", ".agents", ".env", "pyvenv.cfg"}
SYSTEM_FOLDER_NAMES = {"windows", "program files", "program files (x86)", "programdata",
                       "windowsapps", "$recycle.bin", "system volume information", "appdata"}

APP_LOOKING_EXTENSIONS = {".exe", ".dll", ".sys", ".msi", ".ini", ".dat"}

SCREENSHOT_PATTERNS = [
    re.compile(r"^screenshot", re.IGNORECASE),
    re.compile(r"screen[ _-]?shot", re.IGNORECASE),
    re.compile(r"^\d{4}-\d{2}-\d{2}.*\d{2}[.-]\d{2}[.-]\d{2}", re.IGNORECASE),  # date-time style
]

FINANCE_KEYWORDS = ["invoice", "receipt", "statement", "bill", "payment"]


# ---------------------------------------------------------------------------
# What must be left alone
# ---------------------------------------------------------------------------
class UnsafeFolder(Exception):
    """The folder should not be sorted. The message says why."""


def is_within_root(path: Path, root: Path) -> bool:
    """True if `path` is inside `root`. Checks the entry itself, not what a link points to."""
    path = Path(os.path.abspath(path))
    try:
        (path.parent.resolve() / path.name).relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def _is_link(path: Path) -> bool:
    try:
        junction = os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except FileNotFoundError:
        return False
    return junction or os.path.islink(path)


def _is_hidden(path: Path) -> bool:
    attrs = os.lstat(path).st_file_attributes
    return bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def protected_reason(path: Path):
    """Why this file must stay where it is, or None if it may move."""
    name = path.name.lower()
    try:
        if _is_link(path):
            return "link to another place"
        if _is_hidden(path):
            return "hidden or system file"
    except OSError:
        return "can't be read"
    if name.startswith("."):
        return "settings file"
    if name in PROTECTED_NAMES:
        return "used by Windows or a tool"
    return PROTECTED_EXTENSIONS.get(path.suffix.lower())


def project_reason(folder: Path):
    """Why the files in this folder belong together, or None."""
    try:
        names = {n.lower() for n in os.listdir(folder)}
    except OSError:
        return "it can't be read"
    found = sorted(names & PROJECT_MARKERS) or sorted(
        n for n in names if os.path.splitext(n)[1] in PROJECT_EXTENSIONS)
    if found:
        return f"it looks like a project or program (it contains {found[0]})"
    extensions = {os.path.splitext(n)[1] for n in names}
    if {".exe", ".dll"} <= extensions:
        return "it looks like an installed program"
    return None


def folder_move_reason(folder: Path):
    """Why this whole folder must stay where it is, or None if it may move."""
    if folder.name.lower() in SYSTEM_FOLDER_NAMES:
        return "Windows or program folder"
    errors = []
    for current, folders, files in os.walk(folder, onerror=errors.append):
        for name in folders + files:
            path = Path(current, name)
            if name.lower() in FIXED_IN_PLACE or path.suffix.lower() == ".code-workspace":
                return f"it contains {path.relative_to(folder)}"
            if _is_link(path):
                return f"it contains a link, {path.relative_to(folder)}"
    return "part of it can't be read" if errors else None


def unsafe_reason(folder: Path):
    """Why files must not be moved into or out of this folder, or None."""
    folder = Path(folder).resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    if not folder.is_relative_to(temp):
        for part in folder.parts:
            if part.lower() in SYSTEM_FOLDER_NAMES:
                return f"{part} is a Windows or program folder"
    # A folder inside a project is part of that project. The home folder is skipped
    # because tools keep .vscode and similar there; it is only checked when chosen itself.
    for current in (folder, *folder.parents):
        if current != folder and (current == Path.home() or current == Path(current.anchor)):
            break
        if current.exists():
            reason = project_reason(current)
            if reason:
                return reason if current == folder else f"it is inside {current.name}, and {reason}"
    return None


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def classify_file(file_path: Path, rules: dict, now: float = None):
    """
    Decide the destination sub-path (relative to root) for a single file,
    or return None if the file should be left alone.

    `rules` is a dict of booleans/values controlling which heuristics are
    active, e.g.:
        {
            "group_related": True,
            "screenshots": True,
            "finance": True,
            "large_files": True,
            "large_file_mb": 1024,
            "age_archive": True,
            "age_days": 90,
            "extension_sort": True,
        }
    """
    if now is None:
        now = time.time()

    name = file_path.name
    stem_lower = file_path.stem.lower()
    ext_lower = file_path.suffix.lower()

    try:
        stat = file_path.stat()
    except (PermissionError, FileNotFoundError):
        return None

    # 1. Large file check (highest priority - safety/visibility)
    if rules.get("large_files"):
        size_mb = stat.st_size / (1024 * 1024)
        if size_mb >= rules.get("large_file_mb", 1024):
            return "Large Files"

    # 2. Screenshot detection
    if rules.get("screenshots"):
        for pattern in SCREENSHOT_PATTERNS:
            if pattern.search(name):
                return "Screenshots"

    # 3. Finance / invoice / receipt detection (by filename keyword)
    if rules.get("finance"):
        for kw in FINANCE_KEYWORDS:
            if kw in stem_lower:
                return "Finance"

    # 4. Age-based archiving
    if rules.get("age_archive"):
        age_days = (now - stat.st_mtime) / 86400
        if age_days >= rules.get("age_days", 90):
            dt = datetime.fromtimestamp(stat.st_mtime)
            return f"Archive/{dt.year}/{dt.strftime('%m-%B')}"

    # 5. Extension-based default sort
    if rules.get("extension_sort"):
        for category, extset in EXTENSION_CATEGORIES.items():
            if ext_lower in extset:
                return category

    # 6. Nothing matched
    return "Other" if rules.get("catch_all_other") else None


def find_related_groups(files: list):
    """
    Group files that share the same stem (base filename) but different
    extensions - e.g. report.docx + report.pdf + report_notes.txt (loosely).
    Returns dict: stem -> list of Path objects (only for stems with 2+ files).
    """
    groups = {}
    for f in files:
        stem = f.stem.lower()
        groups.setdefault(stem, []).append(f)
    return {stem: flist for stem, flist in groups.items() if len(flist) >= 2}


# ---------------------------------------------------------------------------
# Planning (changes nothing)
# ---------------------------------------------------------------------------
@dataclass
class Plan:
    moves: list = field(default_factory=list)          # {source, dest, rule, renamed, folder}
    staying: list = field(default_factory=list)        # (path, reason)
    empty_folders: list = field(default_factory=list)  # folders that are, or would become, empty


def _free_name(dest: Path, taken: set, folder=False) -> Path:
    """`dest`, or `name (1).ext` and so on if that name is used on disk or in this plan."""
    candidate, n = dest, 0
    while os.path.lexists(candidate) or str(candidate).lower() in taken:
        n += 1
        candidate = dest.with_name(f"{dest.name} ({n})" if folder else f"{dest.stem} ({n}){dest.suffix}")
    taken.add(str(candidate).lower())
    return candidate


def _would_be_empty(folder: Path, leaving: set) -> bool:
    try:
        if _is_link(folder) or _is_hidden(folder) or folder.name.startswith("."):
            return False
        for name in os.listdir(folder):
            path = folder / name
            if path in leaving:
                continue
            if not path.is_dir() or not _would_be_empty(path, leaving):
                return False
    except OSError:
        return False
    return True


def _receiving(plan: Plan) -> set:
    """Folders that files are about to move into, at any depth."""
    return {folder for move in plan.moves for folder in move["dest"].parents}


def build_plan(root: Path, rules: dict) -> Plan:
    """Plan where the loose files at the top of `root` would go. Folders never move."""
    root = Path(root).resolve()
    reason = unsafe_reason(root)
    if reason:
        raise UnsafeFolder(f"{root} can't be sorted because {reason}.")

    plan, files, folders = Plan(), [], []
    for entry in sorted(os.scandir(root), key=lambda e: e.name.lower()):
        path = Path(entry.path)
        if entry.is_dir():
            folders.append(path)
            continue
        reason = protected_reason(path)
        if reason:
            plan.staying.append((path, reason))
        else:
            files.append(path)

    related = {}
    if rules.get("group_related"):
        for stem, group in find_related_groups(files).items():
            if any(f.suffix.lower() in APP_LOOKING_EXTENSIONS for f in group):
                continue
            related.update((f, f"Related/{stem.strip(' .') or 'files'}") for f in group)

    now, taken = time.time(), set()
    for f in files:
        sub = related.get(f) or classify_file(f, rules, now=now)
        if sub is None:
            plan.staying.append((f, "no rule matches it"))
            continue
        wanted = root / sub / f.name
        dest = _free_name(wanted, taken)
        plan.moves.append({"source": f, "dest": dest, "rule": sub, "renamed": dest != wanted})

    receiving = _receiving(plan)
    plan.empty_folders = [d for d in folders if d not in receiving and _would_be_empty(d, set())]
    return plan


def load_plan(list_path: Path):
    """
    Read a saved list: {"root": "D:/", "moves": [{"source": "a.txt", "dest": "Docs/a.txt"}]}.
    Paths are relative to root. A source may be a file or a whole folder.
    Every line must pass the same safety rules.
    Returns (root, plan); refused lines are in plan.staying with the reason.
    """
    data = json.loads(Path(list_path).read_text(encoding="utf-8"))
    root = Path(data["root"]).resolve()
    plan, taken, checked = Plan(), set(), {}

    def folder_reason(folder):
        if folder not in checked:
            checked[folder] = unsafe_reason(folder)
        return checked[folder]

    lines = [(Path(os.path.abspath(root / item["source"])), Path(os.path.abspath(root / item["dest"])))
             for item in data["moves"]]
    moving_folders = {source for source, _ in lines if source.is_dir()}
    # Folders go first, so files can then be added to them in their new place
    for source, wanted in sorted(lines, key=lambda line: line[0] not in moving_folders):
        if not is_within_root(source, root) or not is_within_root(wanted, root):
            reason = f"outside {root}"
        elif not os.path.lexists(source):
            reason = "not found"
        elif source == root:
            reason = "it's the folder being tidied"
        elif moving_folders & {*source.parents, *wanted.parents}:
            reason = "it would go into or out of a folder that is also moving"
        else:
            reason = (protected_reason(source) or folder_reason(source.parent)
                      or folder_reason(wanted.parent)
                      or (folder_move_reason(source) if source in moving_folders else None))
        if reason:
            plan.staying.append((source, reason))
            continue
        dest = _free_name(wanted, taken, folder=source in moving_folders)
        plan.moves.append({"source": source, "dest": dest, "renamed": dest != wanted,
                           "folder": source in moving_folders,
                           "rule": str(wanted.parent.relative_to(root))})

    leaving = {m["source"] for m in plan.moves}
    receiving = _receiving(plan)
    emptied = {folder for source in leaving for folder in source.parents
               if folder != root and folder.is_relative_to(root)
               and folder not in receiving and _would_be_empty(folder, leaving)}
    plan.empty_folders = sorted(emptied)
    return root, plan


# ---------------------------------------------------------------------------
# Moving
# ---------------------------------------------------------------------------
@dataclass
class MoveResult:
    moved: list = field(default_factory=list)    # (source, dest)
    failed: list = field(default_factory=list)   # (path, reason)
    removed_folders: list = field(default_factory=list)
    log_path: Path = None


def _explain(error: OSError) -> str:
    if isinstance(error, FileNotFoundError):
        return "it's no longer there"
    if isinstance(error, FileExistsError):
        return "something with that name is already there"
    if isinstance(error, PermissionError):
        return "it's open in another program, or you don't have permission"
    return error.strerror or str(error)


class _Log:
    """One JSON object per line, forced to disk before the step it describes."""

    def __init__(self, root: Path):
        folder = root / LOG_DIR
        folder.mkdir(exist_ok=True)
        stamp, n = int(time.time()), 0
        while True:
            self.path = folder / f"run_{stamp}_{n:03}.jsonl"
            try:
                self.file = open(self.path, "x", encoding="utf-8")
                return
            except FileExistsError:
                n += 1

    def write(self, **entry):
        self.file.write(json.dumps(entry) + "\n")
        self.file.flush()
        os.fsync(self.file.fileno())


def _make_folders(folder: Path, log: _Log):
    missing = []
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for f in reversed(missing):
        log.write(op="mkdir", path=str(f))
        f.mkdir()


def execute_plan(root: Path, moves: list, remove_folders=()) -> MoveResult:
    """
    Do the planned moves. A file that can't move is reported and the rest carry on.
    `remove_folders` are deleted only if they are empty by then.
    """
    root = Path(root).resolve()
    result = MoveResult()
    log = _Log(root)     # if this fails, nothing has moved yet
    try:
        for item in moves:
            source, dest = Path(item["source"]), Path(item["dest"])
            if not is_within_root(source, root) or not is_within_root(dest, root):
                result.failed.append((source, f"outside {root}"))
                continue
            try:
                if not os.path.lexists(source):
                    raise FileNotFoundError
                if os.path.lexists(dest):
                    raise FileExistsError
                _make_folders(dest.parent, log)
                log.write(op="move", source=str(source), dest=str(dest))
                os.rename(source, dest)   # on Windows this refuses to overwrite
                result.moved.append((source, dest))
            except OSError as error:
                result.failed.append((source, _explain(error)))

        for folder in sorted(map(Path, remove_folders), key=lambda p: -len(p.parts)):
            if folder == root or not is_within_root(folder, root):
                result.failed.append((folder, f"outside {root}"))
                continue
            try:
                if os.listdir(folder):
                    result.failed.append((folder, "it isn't empty"))
                    continue
                log.write(op="rmdir", path=str(folder))
                os.rmdir(folder)          # Windows refuses if it isn't empty
                result.removed_folders.append(folder)
            except OSError as error:
                result.failed.append((folder, _explain(error)))
    finally:
        log.file.close()

    result.log_path = log.path
    if not result.moved and not result.removed_folders:
        undo_run(root, log.path)          # clears any folders made for moves that failed
        result.log_path = None
    return result


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------
@dataclass
class UndoResult:
    restored: list = field(default_factory=list)
    problems: list = field(default_factory=list)  # (path, reason)
    complete: bool = True                         # False: the log is kept, so undo can run again


def list_undo_logs(root: Path) -> list:
    """Runs that can still be undone, newest first."""
    def order(path):
        return [int(n) for n in re.findall(r"\d+", path.stem)]
    return sorted((Path(root) / LOG_DIR).glob("run_*.json*"), key=order, reverse=True)


def _read_log(log_path: Path) -> list:
    text = Path(log_path).read_text(encoding="utf-8")
    if Path(log_path).suffix == ".json":          # written by the first version of this app
        return [{"op": "move", **move} for move in json.loads(text)]
    entries = []
    for line in text.splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            break      # power was lost while writing this line, so its step never started
    return entries


def undo_run(root: Path, log_path: Path) -> UndoResult:
    """
    Put everything from one run back. Never overwrites. When finished the log is
    renamed to undone_...; if something is still blocked, the log stays for another try.
    """
    root, log_path = Path(root).resolve(), Path(log_path)
    result = UndoResult()
    for entry in reversed(_read_log(log_path)):
        paths = [Path(entry[k]) for k in ("source", "dest", "path") if k in entry]
        if not all(is_within_root(p, root) for p in paths):
            result.problems.append((paths[0], f"outside {root}"))
            continue
        try:
            if entry["op"] == "mkdir":
                try:
                    os.rmdir(paths[0])
                except OSError:
                    pass    # already gone, or you have since put something in it
            elif entry["op"] == "rmdir":
                paths[0].mkdir(parents=True, exist_ok=True)
            else:
                original, current = paths
                if not os.path.lexists(current):
                    if not os.path.lexists(original):
                        result.problems.append((current, "it's no longer there, so it can't be put back"))
                    continue    # otherwise it never moved, or is already back
                if os.path.lexists(original):
                    raise FileExistsError
                original.parent.mkdir(parents=True, exist_ok=True)
                os.rename(current, original)
                result.restored.append(original)
        except OSError as error:
            result.problems.append((paths[-1], _explain(error)))
            result.complete = False
    if result.complete:
        os.replace(log_path, log_path.with_name("undone_" + log_path.name))
    return result
