"""Exact SHA-256 deduplication between CCC and Pictures, and within CCC."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from pathlib import Path

from .config import win_long_path

_COPY_SUFFIX_RE = re.compile(r"(\(\d+\)| - Copy| copy)$", re.IGNORECASE)


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a file using long-path-safe opening."""
    h = hashlib.sha256()
    with open(win_long_path(path), "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def _pick_primary_name(paths: list[Path], root: Path) -> Path:
    """Choose the cleanest filename among identical files to keep as primary."""
    def sort_key(p: Path) -> tuple[int, int, str]:
        is_copy = 1 if _COPY_SUFFIX_RE.search(p.stem) else 0
        rel = str(p.relative_to(root))
        return (is_copy, len(rel), rel.lower())

    return sorted(paths, key=sort_key)[0]


def find_duplicates(ccc_dir: Path, pictures_dir: Path) -> dict[str, dict[str, str]]:
    """Find CCC files already present in Pictures and internal duplicates within CCC."""
    pic_by_size: dict[int, list[Path]] = defaultdict(list)
    for p in pictures_dir.rglob("*"):
        try:
            if p.is_file():
                sz = p.stat().st_size
                if sz > 0:
                    pic_by_size[sz].append(p)
        except OSError:
            continue

    ccc_files = sorted(
        (p for p in ccc_dir.rglob("*") if p.is_file()),
        key=lambda p: str(p.relative_to(ccc_dir)).lower(),
    )

    pic_hash_cache: dict[Path, str] = {}
    ccc_hash_cache: dict[Path, str] = {}

    def get_ccc_hash(p: Path) -> str:
        if p not in ccc_hash_cache:
            ccc_hash_cache[p] = sha256_file(p)
        return ccc_hash_cache[p]

    def get_pic_hash(p: Path) -> str:
        if p not in pic_hash_cache:
            pic_hash_cache[p] = sha256_file(p)
        return pic_hash_cache[p]

    in_pictures: dict[str, str] = {}
    remaining_by_size: dict[int, list[Path]] = defaultdict(list)

    for cf in ccc_files:
        try:
            sz = cf.stat().st_size
        except OSError:
            continue
        rel = str(cf.relative_to(ccc_dir))
        if sz > 0 and sz in pic_by_size:
            ch = get_ccc_hash(cf)
            matched_pic: Path | None = None
            for pf in pic_by_size[sz]:
                if get_pic_hash(pf) == ch:
                    matched_pic = pf
                    break
            if matched_pic is not None:
                in_pictures[rel] = str(matched_pic.relative_to(pictures_dir))
                continue
        remaining_by_size[sz].append(cf)

    in_ccc: dict[str, str] = {}
    for sz, group in remaining_by_size.items():
        if sz == 0 or len(group) < 2:
            continue
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for cf in group:
            by_hash[get_ccc_hash(cf)].append(cf)
        for dup_group in by_hash.values():
            if len(dup_group) > 1:
                primary = _pick_primary_name(dup_group, ccc_dir)
                primary_rel = str(primary.relative_to(ccc_dir))
                for cf in dup_group:
                    if cf != primary:
                        in_ccc[str(cf.relative_to(ccc_dir))] = primary_rel

    return {"in_pictures": in_pictures, "in_ccc": in_ccc}
