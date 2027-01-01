"""Replace old folder paths inside text files after a move, with a backup of every file changed."""
import hashlib
import json
import os
import re
from pathlib import Path

END = rb"""(?=[\\/"'\s`,;:<>|)\]}]|$)"""


def _parts(path: str) -> list:
    return [p for p in path.replace("\\", "/").split("/")[1:] if p]


def _pattern(moves):
    drives, new = {}, {}
    for old, dest in moves:
        parts = [p.encode() for p in _parts(old)]
        drive = old[0].lower().encode()
        drives.setdefault(drive, []).append(parts)
        new[drive, b"/".join(parts).lower()] = dest[0].encode(), [p.encode() for p in _parts(dest)]
    choices = []
    for drive, names in drives.items():
        names.sort(key=lambda parts: -len(b"/".join(parts)))     # longest first
        body = b"|".join(rb"[\\/]+".join(re.escape(p) for p in parts) for parts in names)
        start = rb"(?<![A-Za-z0-9])" + drive + rb":|/mnt/" + drive + rb"(?=/)"
        choices.append(rb"(?:" + start + rb")[\\/]+(?:" + body + rb")")
    return re.compile(rb"(" + b"|".join(choices) + rb")" + END, re.IGNORECASE), new


SPLIT = re.compile(rb"(/mnt/)?([A-Za-z])(:?)([\\/]+)(.+)", re.DOTALL)


def update_bytes(data: bytes, moves: list, compiled=None):
    """Return (new data, number of paths changed). Keeps the file's own slash style."""
    pattern, new = compiled or _pattern(moves)

    def swap(match):
        mount, letter, colon, slash, old = SPLIT.fullmatch(match.group(1)).groups()
        drive, parts = new[letter.lower(), re.sub(rb"[\\/]+", b"/", old).lower()]
        drive = drive.lower() if letter.islower() else drive.upper()
        return (mount or b"") + drive + colon + slash + slash.join(parts)

    return pattern.subn(swap, data)


def apply_updates(files, moves: list, backup: Path) -> dict:
    """Change the files, after saving each original in `backup`. Returns {file: paths changed}."""
    backup, compiled, done = Path(backup), _pattern(moves), {}
    backup.mkdir(parents=True)
    with open(backup / "updates.jsonl", "x", encoding="utf-8") as log:
        for n, path in enumerate(map(Path, files)):
            before = path.read_bytes()
            after, count = update_bytes(before, moves, compiled)
            if not count:
                continue
            saved = backup / f"{n:04}_{path.name}"
            saved.write_bytes(before)
            log.write(json.dumps({"file": str(path), "saved": saved.name,
                                  "after": hashlib.sha256(after).hexdigest()}) + "\n")
            log.flush()
            os.fsync(log.fileno())
            path.write_bytes(after)
            done[path] = count
    return done


def restore(backup: Path):
    """Put the originals back. Returns (restored, left alone because they changed since)."""
    restored, left = [], []
    for line in (Path(backup) / "updates.jsonl").read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        path = Path(entry["file"])
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == entry["after"]:
            path.write_bytes((Path(backup) / entry["saved"]).read_bytes())
            restored.append(path)
        else:
            left.append(path)
    return restored, left
