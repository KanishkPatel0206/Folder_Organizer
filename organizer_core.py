"""
organizer_core.py
------------------
Core logic for the Folder Auto-Organizer.
Handles: scope enforcement, protected-folder detection, heuristic file
classification, dry-run planning, execution, and undo logging.

This module has NO GUI code - it's pure logic so it can be tested and
reused independently of customtkinter.
"""

import os
import re
import json
import shutil
import time
from pathlib import Path
from datetime import datetime


# ---------------------------------------------------------------------------
# Extension category map (fallback / default rule)
# ---------------------------------------------------------------------------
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

# Markers that suggest a folder is a software/program/project folder and
# should be treated as a protected, untouchable unit.
PROTECTED_FOLDER_MARKERS = {
    "node_modules", ".git", "venv", ".venv", "__pycache__", "site-packages",
    "bin", "lib", "dist", "build", ".idea", ".vscode",
}
PROTECTED_FILE_MARKERS = {"uninstall.exe", "uninst.exe", "setup.ini", "unins000.exe"}
APP_LOOKING_EXTENSIONS = {".exe", ".dll", ".sys", ".msi", ".ini", ".dat"}

SCREENSHOT_PATTERNS = [
    re.compile(r"^screenshot", re.IGNORECASE),
    re.compile(r"screen[ _-]?shot", re.IGNORECASE),
    re.compile(r"^\d{4}-\d{2}-\d{2}.*\d{2}[.-]\d{2}[.-]\d{2}", re.IGNORECASE),  # date-time style
]

FINANCE_KEYWORDS = ["invoice", "receipt", "statement", "bill", "payment"]


# ---------------------------------------------------------------------------
# Scope enforcement
# ---------------------------------------------------------------------------
def is_within_root(path: Path, root: Path) -> bool:
    """Return True only if `path` is the root or a genuine subpath of root."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Protected-folder detection
# ---------------------------------------------------------------------------
def is_protected_folder(folder: Path) -> bool:
    """
    Decide whether a top-level subfolder looks like a software / project
    folder that should NOT be reorganized or entered.
    """
    name_lower = folder.name.lower()
    if name_lower in PROTECTED_FOLDER_MARKERS:
        return True

    try:
        entries = list(os.scandir(folder))
    except (PermissionError, FileNotFoundError):
        return True  # can't safely inspect it -> treat as protected

    names_lower = {e.name.lower() for e in entries if e.is_file()}
    subdirs_lower = {e.name.lower() for e in entries if e.is_dir()}

    # Known project-structure subdirectories present
    if subdirs_lower & PROTECTED_FOLDER_MARKERS:
        return True

    # Known uninstaller / installer marker files present
    if names_lower & PROTECTED_FILE_MARKERS:
        return True

    # .exe/.dll present alongside any other file (config, data, resources) -> looks like an app.
    # We treat it as protected if there's an app-looking file AND the folder has more
    # than just that single file (a lone standalone installer is handled separately).
    exts = {os.path.splitext(n)[1] for n in names_lower}
    app_exts_present = exts & APP_LOOKING_EXTENSIONS
    if app_exts_present and len(names_lower) > 1:
        return True

    return False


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
# Planning (dry run)
# ---------------------------------------------------------------------------
def build_plan(root: Path, rules: dict):
    """
    Scan the top level of `root` and build a list of planned moves.
    Returns: list of dicts: {source, dest, rule, skipped_reason (optional)}
    Also returns a list of protected folders that were skipped.
    """
    root = root.resolve()
    plan = []
    protected = []
    now = time.time()

    entries = list(os.scandir(root))
    top_files = [Path(e.path) for e in entries if e.is_file()]
    top_dirs = [Path(e.path) for e in entries if e.is_dir()]

    for d in top_dirs:
        if is_protected_folder(d):
            protected.append(d)

    # Determine related-file groups first (they take priority over
    # individual extension sorting) if the rule is enabled.
    grouped_files = set()
    if rules.get("group_related"):
        groups = find_related_groups(top_files)
        for stem, flist in groups.items():
            # skip grouping if any member is an app-looking extension
            if any(f.suffix.lower() in APP_LOOKING_EXTENSIONS for f in flist):
                continue
            dest_folder = f"Related/{stem}"
            for f in flist:
                plan.append({
                    "source": f,
                    "dest": root / dest_folder / f.name,
                    "rule": "related-group",
                })
                grouped_files.add(f)

    for f in top_files:
        if f in grouped_files:
            continue
        dest_sub = classify_file(f, rules, now=now)
        if dest_sub is None:
            continue
        plan.append({
            "source": f,
            "dest": root / dest_sub / f.name,
            "rule": dest_sub,
        })

    return plan, protected


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def unique_destination(dest: Path) -> Path:
    """If dest already exists, append (1), (2)... before the extension."""
    if not dest.exists():
        return dest
    stem, ext = dest.stem, dest.suffix
    counter = 1
    while True:
        candidate = dest.parent / f"{stem} ({counter}){ext}"
        if not candidate.exists():
            return candidate
        counter += 1


def execute_plan(root: Path, plan: list):
    """
    Perform the moves described in `plan`. Every move is scope-checked
    against `root` before it happens. Returns a log of executed moves
    (for undo) and writes that log to a JSON file inside root.
    """
    root = root.resolve()
    executed = []

    for item in plan:
        src = Path(item["source"]).resolve()
        dest = Path(item["dest"]).resolve()

        # Hard safety check - never operate outside root
        if not is_within_root(src, root) or not is_within_root(dest, root):
            continue
        if not src.exists():
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        final_dest = unique_destination(dest)
        shutil.move(str(src), str(final_dest))
        executed.append({"source": str(src), "dest": str(final_dest)})

    # Write undo log
    if executed:
        log_dir = root / ".organizer_logs"
        log_dir.mkdir(exist_ok=True)
        log_path = log_dir / f"run_{int(time.time())}.json"
        with open(log_path, "w", encoding="utf-8") as fp:
            json.dump(executed, fp, indent=2)
        return executed, log_path

    return executed, None


def remove_empty_folders(root: Path, protected_names: set):
    """Remove empty top-level subfolders that aren't protected."""
    root = root.resolve()
    removed = []
    for entry in os.scandir(root):
        if entry.is_dir() and entry.name not in protected_names:
            p = Path(entry.path)
            try:
                if not any(p.iterdir()):
                    p.rmdir()
                    removed.append(str(p))
            except (PermissionError, OSError):
                continue
    return removed


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------
def list_undo_logs(root: Path):
    log_dir = root / ".organizer_logs"
    if not log_dir.exists():
        return []
    return sorted(log_dir.glob("run_*.json"), reverse=True)


def undo_run(root: Path, log_path: Path):
    """Reverse the moves recorded in a given log file."""
    with open(log_path, "r", encoding="utf-8") as fp:
        moves = json.load(fp)

    root = root.resolve()
    reverted = []
    for move in reversed(moves):
        src = Path(move["dest"])   # currently here
        dest = Path(move["source"])  # goes back here

        if not is_within_root(src, root) or not is_within_root(dest, root):
            continue
        if not src.exists():
            continue

        dest.parent.mkdir(parents=True, exist_ok=True)
        final_dest = unique_destination(dest)
        shutil.move(str(src), str(final_dest))
        reverted.append(str(final_dest))

    log_path.unlink(missing_ok=True)
    return reverted
