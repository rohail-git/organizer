"""Safe, reversible execution and undo of approved sort plans."""

from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import CCC_DIR, OUTPUT_DIR, PICTURES_DIR, win_long_path
from .dedup import sha256_file

_INVALID_FOLDER_CHARS_RE = re.compile(r'[<>:"/\\|?*]')


def _safe_folder_name(name: str) -> str:
    cleaned = _INVALID_FOLDER_CHARS_RE.sub("", name).strip().strip(".")
    if not cleaned or cleaned in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError(f"Unsafe target folder name: {name!r}")
    return cleaned


def _resolve_collision(dest: Path, src: Path) -> tuple[Path | None, str]:
    """Return `(final_dest, status)` handling existing destination files safely."""
    if not dest.exists():
        return dest, "move"
    try:
        if os.stat(win_long_path(dest)).st_size == os.stat(win_long_path(src)).st_size:
            if sha256_file(dest) == sha256_file(src):
                return None, "skip_identical_at_dest"
    except OSError:
        pass
    stem, suffix = dest.stem, dest.suffix
    idx = 1
    while True:
        cand = dest.with_name(f"{stem}_{idx}{suffix}")
        if not cand.exists():
            return cand, "move_renamed"
        idx += 1


def apply_plan(
    plan_path: Path,
    ccc_dir: Path = CCC_DIR,
    pictures_dir: Path = PICTURES_DIR,
    execute: bool = False,
) -> Path | None:
    """Validate and dry-run or execute approved moves from `plan.json`."""
    with open(plan_path, "r", encoding="utf-8") as f:
        plan = json.load(f)

    items = plan.get("items", [])
    approved = [
        it for it in items
        if it.get("approved") is True and it.get("action") == "move" and str(it.get("target_folder", "")).strip()
    ]

    print(f"Plan: {plan_path}")
    print(f"Total items in plan: {len(items)} | Approved moves: {len(approved)}")
    if not approved:
        print("Nothing approved to move.")
        return None

    created_folders: list[str] = []
    seen_new_folders: set[str] = set()
    moves_log: list[dict[str, str]] = []
    skipped = 0
    missing = 0

    for it in approved:
        src = ccc_dir / it["rel_path"]
        if not src.exists():
            missing += 1
            print(f"[skip-missing] {src}")
            continue

        folder_name = _safe_folder_name(str(it["target_folder"]))
        dest_dir = pictures_dir / folder_name
        if not dest_dir.exists() and folder_name not in seen_new_folders:
            seen_new_folders.add(folder_name)
            created_folders.append(folder_name)

        final_dest, status = _resolve_collision(dest_dir / src.name, src)
        if final_dest is None:
            skipped += 1
            print(f"[skip-identical] {it['rel_path']} -> {folder_name}")
            continue

        if execute:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(win_long_path(src), win_long_path(final_dest))
            moves_log.append(
                {
                    "src": str(src),
                    "dest": str(final_dest),
                    "target_folder": folder_name,
                }
            )
        else:
            print(f"[dry-run] {it['rel_path']}  -->  {folder_name}\\{final_dest.name}")

    print(
        f"Summary ({'EXECUTED' if execute else 'DRY-RUN'}): "
        f"planned={len(approved)}, moved={len(moves_log) if execute else len(approved) - skipped - missing}, "
        f"new_folders={len(created_folders)}, skipped_identical={skipped}, missing={missing}"
    )

    if execute:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        undo_path = OUTPUT_DIR / f"undo_{ts}.json"
        undo_path.parent.mkdir(parents=True, exist_ok=True)
        with open(undo_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "executed_at": datetime.now().isoformat(timespec="seconds"),
                    "pictures_dir": str(pictures_dir),
                    "ccc_dir": str(ccc_dir),
                    "created_folders": created_folders,
                    "moves": moves_log,
                },
                f,
                indent=2,
            )
        print(f"Undo log written to: {undo_path}")
        return undo_path
    return None


def undo_moves(undo_log_path: Path, execute: bool = False) -> None:
    """Reverse file moves recorded in an undo JSON log."""
    with open(undo_log_path, "r", encoding="utf-8") as f:
        log = json.load(f)

    moves = log.get("moves", [])
    created_folders = log.get("created_folders", [])
    pictures_dir = Path(log["pictures_dir"])

    print(f"Undo log: {undo_log_path} ({len(moves)} moves)")
    restored = 0
    for m in reversed(moves):
        src = Path(m["src"])
        dest = Path(m["dest"])
        if not dest.exists():
            print(f"[skip-missing] {dest}")
            continue
        if execute:
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(win_long_path(dest), win_long_path(src))
            restored += 1
        else:
            print(f"[dry-run-undo] {dest}  -->  {src}")

    if execute:
        removed_dirs = 0
        for folder in created_folders:
            d = pictures_dir / folder
            try:
                if d.exists() and not any(d.iterdir()):
                    d.rmdir()
                    removed_dirs += 1
            except OSError:
                pass
        print(f"Restored {restored} files and removed {removed_dirs} newly created empty folders.")
