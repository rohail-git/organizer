"""Local HTTP companion server for live move, undo, folder browsing, scanning, and media preview."""

from __future__ import annotations

import atexit
import json
import mimetypes
import os
import re
import shutil
import socket
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .applier import _resolve_collision, _safe_folder_name
from .classifier import BUCKET_ORDER
from .config import (
    CCC_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_REF_PER_FOLDER,
    MEDIA_EXTS,
    OUTPUT_DIR,
    PICTURES_DIR,
    THUMBS_DIR,
    WEB_DIR,
    win_long_path,
)

_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
_PERSIST_DELAY_SEC = 0.35


@dataclass
class AppState:
    ccc_dir: Path = CCC_DIR
    pictures_dir: Path = PICTURES_DIR
    secondary_dir: Path | None = None
    output_dir: Path = OUTPUT_DIR
    thumbs_dir: Path = THUMBS_DIR
    web_dir: Path = WEB_DIR
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    lock: threading.RLock = field(default_factory=threading.RLock)
    scan_lock: threading.Lock = field(default_factory=threading.Lock)
    persist_lock: threading.Lock = field(default_factory=threading.Lock)
    persist_timer: threading.Timer | None = None
    scan_state: dict[str, Any] = field(default_factory=dict)
    cached_plan: dict[str, Any] | None = None
    cached_undo: list[dict[str, Any]] | None = None
    cached_dismissed: list[str] | None = None
    cached_dismissed_set: set[str] | None = None
    cached_recent_elsewhere: list[dict[str, str]] | None = None
    cached_existing_folders: list[str] | None = None
    cached_secondary_folders: list[str] | None = None
    cached_plan_mtime_ns: int = -1
    dirty_plan: bool = False
    dirty_undo: bool = False
    dirty_dismissed: bool = False
    dirty_recent: bool = False

    def __post_init__(self) -> None:
        if not self.scan_state:
            self.scan_state = {
                "running": False,
                "stage": "idle",
                "current": 0,
                "total": 0,
                "message": "",
                "error": None,
                "source_dir": str(self.ccc_dir),
                "pictures_dir": str(self.pictures_dir),
                "secondary_dir": str(self.secondary_dir) if self.secondary_dir else "",
                "finished_at": None,
            }

    @property
    def plan_path(self) -> Path:
        return self.output_dir / "plan.json"

    @property
    def undo_path(self) -> Path:
        return self.output_dir / "undo_live.json"

    @property
    def dismissed_path(self) -> Path:
        return self.output_dir / "dismissed.json"

    @property
    def server_state_path(self) -> Path:
        return self.output_dir / "server_state.json"

    @property
    def recent_elsewhere_path(self) -> Path:
        return self.output_dir / "recent_elsewhere.json"


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    tmp.replace(path)


def _file_sig(path: Path) -> tuple[int, int]:
    try:
        st = os.stat(win_long_path(path))
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (-1, -1)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _live_folders(pictures_dir: Path) -> list[str]:
    if not pictures_dir.exists():
        return []
    try:
        with os.scandir(win_long_path(pictures_dir)) as it:
            names = [e.name for e in it if e.is_dir(follow_symlinks=True)]
    except OSError:
        return []
    return sorted(names, key=str.lower)


def _insert_folder_sorted(folders: list[str], name: str) -> bool:
    if name in folders:
        return False
    low = name.lower()
    for i, existing in enumerate(folders):
        if existing.lower() > low:
            folders.insert(i, name)
            return True
    folders.append(name)
    return True


def _recompute_summary(items: list[dict[str, Any]], existing_folders: list[str]) -> dict[str, Any]:
    counts = {b: 0 for b in BUCKET_ORDER}
    existing_set = set(existing_folders)
    new_folders: set[str] = set()
    for it in items:
        b = it.get("bucket", "review_needed")
        counts[b] = counts.get(b, 0) + 1
        tf = str(it.get("target_folder", "")).strip()
        is_new = bool(tf) and tf not in existing_set
        it["is_new_folder"] = is_new
        if is_new:
            new_folders.add(tf)
    return {
        "total_files": len(items),
        "counts": counts,
        "proposed_new_folders": sorted(new_folders),
    }


def _safe_child_path(base_dir: Path, rel: str) -> Path | None:
    try:
        base_resolved = base_dir.resolve()
        candidate = (base_resolved / rel.lstrip("/\\")).resolve()
        if candidate == base_resolved or not candidate.is_relative_to(base_resolved):
            return None
        return candidate
    except Exception:
        return None


def _fast_item_exists(base_resolved: Path, rel: str) -> bool:
    if not rel:
        return False
    norm = os.path.normpath(rel.lstrip("/\\"))
    if not norm or norm == "." or norm.startswith("..") or os.path.isabs(norm):
        return False
    if os.name == "nt" and ":" in norm:
        return False
    return os.path.isfile(win_long_path(base_resolved / norm))


def _cancel_persist_timer(state: AppState) -> None:
    with state.persist_lock:
        if state.persist_timer is not None:
            state.persist_timer.cancel()
            state.persist_timer = None


def _invalidate_cache(state: AppState) -> None:
    with state.lock:
        _cancel_persist_timer(state)
        state.cached_plan = None
        state.cached_undo = None
        state.cached_dismissed = None
        state.cached_dismissed_set = None
        state.cached_recent_elsewhere = None
        state.cached_existing_folders = None
        state.cached_secondary_folders = None
        state.cached_plan_mtime_ns = -1
        state.dirty_plan = False
        state.dirty_undo = False
        state.dirty_dismissed = False
        state.dirty_recent = False


def _flush_dirty(state: AppState) -> None:
    try:
        with state.lock:
            _cancel_persist_timer(state)
            if state.dirty_dismissed and state.cached_dismissed is not None:
                _atomic_write_json(state.dismissed_path, state.cached_dismissed)
                state.dirty_dismissed = False
            if state.dirty_recent and state.cached_recent_elsewhere is not None:
                _atomic_write_json(state.recent_elsewhere_path, state.cached_recent_elsewhere)
                state.dirty_recent = False
            if state.dirty_undo and state.cached_undo is not None:
                _atomic_write_json(state.undo_path, state.cached_undo)
                state.dirty_undo = False
            if state.dirty_plan and state.cached_plan is not None:
                _atomic_write_json(state.plan_path, state.cached_plan)
                state.cached_plan_mtime_ns = _file_sig(state.plan_path)[0]
                state.dirty_plan = False
    except Exception:
        pass


def _schedule_persist(state: AppState, delay: float = _PERSIST_DELAY_SEC) -> None:
    with state.persist_lock:
        if state.persist_timer is not None:
            state.persist_timer.cancel()
        timer = threading.Timer(delay, _flush_dirty, args=(state,))
        timer.daemon = True
        timer.start()
        state.persist_timer = timer


def _browse_directory(state: AppState, raw_path: str) -> dict[str, Any]:
    raw_path = raw_path.strip()
    if not raw_path:
        if os.name == "nt":
            drives = [
                {"name": f"{ch}:\\", "path": f"{ch}:\\"}
                for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                if os.path.exists(f"{ch}:\\")
            ]
        else:
            drives = [{"name": "/", "path": "/"}]

        shortcuts: list[dict[str, str]] = []
        seen: set[str] = set()
        candidates = [
            ("Current Source", state.ccc_dir),
            ("Current Library", state.pictures_dir),
            ("Home", Path.home()),
            ("Downloads", Path.home() / "Downloads"),
            ("Pictures", Path.home() / "Pictures"),
        ]
        for label, p in candidates:
            try:
                if p.is_dir():
                    resolved = str(p.resolve())
                    if resolved not in seen:
                        seen.add(resolved)
                        shortcuts.append({"name": f"{label} ({p.name or resolved})", "path": resolved})
            except OSError:
                continue

        return {
            "ok": True,
            "path": "",
            "parent": "",
            "dirs": drives,
            "shortcuts": shortcuts,
            "media_count": 0,
        }

    target = Path(raw_path)
    if not target.is_dir():
        raise FileNotFoundError(f"Directory not found: {raw_path}")
    resolved = target.resolve()
    parent = "" if resolved.parent == resolved else str(resolved.parent)

    dirs: list[dict[str, str]] = []
    media_count = 0
    try:
        for entry in os.scandir(win_long_path(resolved)):
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith("$") or entry.name.lower() == "system volume information":
                        continue
                    dirs.append({"name": entry.name, "path": str(resolved / entry.name)})
                elif entry.is_file(follow_symlinks=False):
                    if Path(entry.name).suffix.lower() in MEDIA_EXTS:
                        media_count += 1
            except OSError:
                continue
    except PermissionError as exc:
        raise PermissionError(f"Access denied: {resolved}") from exc

    dirs.sort(key=lambda d: d["name"].lower())
    return {
        "ok": True,
        "path": str(resolved),
        "parent": parent,
        "dirs": dirs,
        "shortcuts": [],
        "media_count": media_count,
    }


def _ensure_loaded(state: AppState, refresh_fs: bool = False) -> dict[str, Any]:
    with state.lock:
        disk_mtime_ns = _file_sig(state.plan_path)[0]
        needs_reload = (
            refresh_fs
            or state.cached_plan is None
            or (not state.dirty_plan and disk_mtime_ns != state.cached_plan_mtime_ns)
        )
        if not needs_reload:
            return state.cached_plan  # type: ignore[return-value]

        if state.dirty_plan or state.dirty_undo or state.dirty_dismissed or state.dirty_recent:
            _flush_dirty(state)
            disk_mtime_ns = _file_sig(state.plan_path)[0]

        plan = _read_json(
            state.plan_path,
            {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "metadata": {},
                "summary": {"total_files": 0, "counts": {}, "proposed_new_folders": []},
                "existing_folders": [],
                "items": [],
            },
        )
        dismissed_raw = _read_json(state.dismissed_path, [])
        dismissed_list = [str(x) for x in dismissed_raw] if isinstance(dismissed_raw, list) else []
        dismissed_set = set(dismissed_list)
        existing = _live_folders(state.pictures_dir)
        ccc_resolved = state.ccc_dir.resolve()

        live_items: list[dict[str, Any]] = []
        for it in plan.get("items", []):
            rel = it.get("rel_path", "")
            if not rel or rel in dismissed_set:
                continue
            if not _fast_item_exists(ccc_resolved, rel):
                continue
            if it.get("bucket") not in BUCKET_ORDER:
                it["bucket"] = "unidentified"
            if "subject_score" not in it:
                legacy_keys = [k for k in list(it.keys()) if k.endswith("_score") and k != "subject_score"]
                it["subject_score"] = it.pop(legacy_keys[0], 0.0) if legacy_keys else 0.0
            live_items.append(it)

        undo_raw = _read_json(state.undo_path, [])
        undo_stack = undo_raw if isinstance(undo_raw, list) else []
        secondary_folders = (
            _live_folders(state.secondary_dir)
            if state.secondary_dir and state.secondary_dir.is_dir()
            else []
        )
        recent_elsewhere = _read_recent_elsewhere_from_disk(state)

        plan["existing_folders"] = existing
        plan["secondary_folders"] = secondary_folders
        plan["recent_elsewhere"] = recent_elsewhere
        plan["items"] = live_items
        plan["summary"] = _recompute_summary(live_items, existing)
        plan["undo_count"] = len(undo_stack)
        plan["source_name"] = state.ccc_dir.name or str(state.ccc_dir)
        plan["library_name"] = state.pictures_dir.name or str(state.pictures_dir)
        plan["secondary_name"] = state.secondary_dir.name if state.secondary_dir else ""
        plan["ccc_dir"] = str(state.ccc_dir)
        plan["pictures_dir"] = str(state.pictures_dir)
        plan["secondary_dir"] = str(state.secondary_dir) if state.secondary_dir else ""

        state.cached_plan = plan
        state.cached_undo = undo_stack
        state.cached_dismissed = dismissed_list
        state.cached_dismissed_set = dismissed_set
        state.cached_recent_elsewhere = recent_elsewhere
        state.cached_existing_folders = existing
        state.cached_secondary_folders = secondary_folders
        state.cached_plan_mtime_ns = disk_mtime_ns
        state.dirty_plan = False
        state.dirty_undo = False
        state.dirty_dismissed = False
        state.dirty_recent = False
        return plan


def _build_live_plan(state: AppState) -> dict[str, Any]:
    return _ensure_loaded(state, refresh_fs=True)


def _save_server_state(state: AppState) -> None:
    _atomic_write_json(
        state.server_state_path,
        {
            "ccc_dir": str(state.ccc_dir),
            "pictures_dir": str(state.pictures_dir),
            "secondary_dir": str(state.secondary_dir) if state.secondary_dir else "",
        },
    )


def _read_recent_elsewhere_from_disk(state: AppState) -> list[dict[str, str]]:
    raw = _read_json(state.recent_elsewhere_path, [])
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for entry in raw:
        p_str = str(entry.get("path", "")).strip()
        if p_str and Path(p_str).is_dir():
            out.append({"name": str(entry.get("name") or Path(p_str).name or p_str), "path": p_str})
    return out[:8]


def _load_recent_elsewhere(state: AppState) -> list[dict[str, str]]:
    if state.cached_recent_elsewhere is not None:
        return state.cached_recent_elsewhere
    out = _read_recent_elsewhere_from_disk(state)
    state.cached_recent_elsewhere = out
    return out


def _record_recent_elsewhere(state: AppState, dest_path: Path, defer_write: bool = True) -> list[dict[str, str]]:
    resolved = str(dest_path.resolve())
    label = dest_path.name or resolved
    existing = [e for e in _load_recent_elsewhere(state) if e["path"].lower() != resolved.lower()]
    updated = [{"name": label, "path": resolved}, *existing][:8]
    state.cached_recent_elsewhere = updated
    if state.cached_plan is not None:
        state.cached_plan["recent_elsewhere"] = updated
    if defer_write:
        state.dirty_recent = True
    else:
        _atomic_write_json(state.recent_elsewhere_path, updated)
        state.dirty_recent = False
    return updated


def _fast_move_file(src: Path, dest: Path) -> None:
    src_w = win_long_path(src)
    dest_w = win_long_path(dest)
    try:
        os.rename(src_w, dest_w)
    except OSError:
        shutil.move(src_w, dest_w)


def _execute_single_move(
    state: AppState,
    plan: dict[str, Any],
    undo_stack: list[dict[str, Any]],
    rel_path: str,
    target_folder: str = "",
    dest_dir_raw: str = "",
    target_root: str = "primary",
    remove_from_plan: bool = True,
    defer_recent_write: bool = True,
) -> dict[str, Any]:
    src = _safe_child_path(state.ccc_dir, rel_path)
    if src is None or not src.is_file():
        raise FileNotFoundError(f"Source file not found in {state.ccc_dir}: {rel_path}")

    is_elsewhere = bool(dest_dir_raw.strip())
    if is_elsewhere:
        dest_path = Path(dest_dir_raw.strip()).resolve()
        if dest_path == src.parent.resolve():
            raise ValueError("Destination folder cannot be the same as the source file's folder.")
        if not dest_path.is_dir() and not dest_path.parent.is_dir():
            raise ValueError(f"Parent folder does not exist: {dest_path.parent}")
        dest_dir = dest_path
        folder_name = dest_path.name or str(dest_path)
    elif target_root == "secondary":
        if state.secondary_dir is None or not state.secondary_dir.is_dir():
            raise ValueError("Secondary library folder is not configured.")
        folder_name = _safe_folder_name(target_folder)
        dest_dir = state.secondary_dir / folder_name
    else:
        folder_name = _safe_folder_name(target_folder)
        dest_dir = state.pictures_dir / folder_name

    created_folder = not dest_dir.exists()

    final_dest, status = _resolve_collision(dest_dir / src.name, src)

    items = plan.get("items", [])
    item_idx = -1
    item_snapshot = None
    for idx, it in enumerate(items):
        if it.get("rel_path") == rel_path:
            item_idx = idx
            item_snapshot = it
            break

    if final_dest is None:
        if remove_from_plan and item_idx >= 0:
            items.pop(item_idx)
        dismissed = state.cached_dismissed if state.cached_dismissed is not None else _read_json(state.dismissed_path, [])
        if state.cached_dismissed_set is None:
            state.cached_dismissed_set = set(dismissed)
        if rel_path not in state.cached_dismissed_set:
            dismissed.append(rel_path)
            state.cached_dismissed_set.add(rel_path)
            state.cached_dismissed = dismissed
            state.dirty_dismissed = True
        return {
            "ok": True,
            "skipped_identical": True,
            "rel_path": rel_path,
            "target_folder": folder_name,
            "dest": str(dest_dir / src.name),
            "created_folder": False,
        }

    if created_folder:
        dest_dir.mkdir(parents=True, exist_ok=True)
    _fast_move_file(src, final_dest)

    move_id = uuid.uuid4().hex[:12]
    record = {
        "id": move_id,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "rel_path": rel_path,
        "src": str(src),
        "dest": str(final_dest),
        "dest_dir": str(dest_dir),
        "target_root": "elsewhere" if is_elsewhere else target_root,
        "target_folder": folder_name,
        "created_folder": created_folder,
        "item_snapshot": item_snapshot,
    }
    undo_stack.append(record)
    if remove_from_plan and item_idx >= 0:
        items.pop(item_idx)
    if is_elsewhere:
        _record_recent_elsewhere(state, dest_dir, defer_write=defer_recent_write)
    elif target_root == "secondary":
        sec_list = plan.setdefault("secondary_folders", [])
        if _insert_folder_sorted(sec_list, folder_name):
            state.cached_secondary_folders = sec_list
    else:
        pri_list = plan.setdefault("existing_folders", [])
        if _insert_folder_sorted(pri_list, folder_name):
            state.cached_existing_folders = pri_list

    return {
        "ok": True,
        "id": move_id,
        "skipped_identical": False,
        "status": status,
        "rel_path": rel_path,
        "target_root": "elsewhere" if is_elsewhere else target_root,
        "target_folder": folder_name,
        "dest": str(final_dest),
        "dest_dir": str(dest_dir),
        "created_folder": created_folder,
    }


def _start_background_scan(
    state: AppState,
    source_dir: Path,
    pictures_dir: Path,
    secondary_dir: Path | None = None,
    force_full: bool = False,
) -> dict[str, Any]:
    with state.scan_lock:
        if state.scan_state.get("running"):
            raise RuntimeError("Scan already in progress")

        with state.lock:
            _flush_dirty(state)
            prev_source = state.ccc_dir.resolve()
            state.ccc_dir = source_dir
            state.pictures_dir = pictures_dir
            if secondary_dir is not None:
                state.secondary_dir = secondary_dir
            _save_server_state(state)
            if source_dir != prev_source and state.dismissed_path.exists():
                try:
                    state.dismissed_path.unlink()
                except OSError:
                    pass
            _invalidate_cache(state)

        state.scan_state = {
            "running": True,
            "stage": "starting",
            "current": 0,
            "total": 0,
            "message": f"Starting scan of {source_dir}...",
            "error": None,
            "source_dir": str(source_dir),
            "pictures_dir": str(pictures_dir),
            "finished_at": None,
        }
        snapshot = dict(state.scan_state)

    def on_progress(info: dict[str, Any]) -> None:
        with state.scan_lock:
            state.scan_state["stage"] = info.get("stage", state.scan_state["stage"])
            state.scan_state["current"] = info.get("current", 0)
            state.scan_state["total"] = info.get("total", 0)
            state.scan_state["message"] = info.get("message", "")

    def worker() -> None:
        try:
            from .cli import run_scan

            run_scan(
                pictures_dir=pictures_dir,
                ccc_dir=source_dir,
                max_ref_per_folder=MAX_REF_PER_FOLDER,
                limit=None,
                progress_cb=on_progress,
                output_dir=state.output_dir,
                force_full=force_full,
            )
            _invalidate_cache(state)
            with state.scan_lock:
                state.scan_state["running"] = False
                state.scan_state["stage"] = "done"
                state.scan_state["finished_at"] = datetime.now().isoformat(timespec="seconds")
        except Exception as exc:
            with state.scan_lock:
                state.scan_state["running"] = False
                state.scan_state["stage"] = "error"
                state.scan_state["error"] = str(exc)
                state.scan_state["message"] = f"Scan failed: {exc}"
                state.scan_state["finished_at"] = datetime.now().isoformat(timespec="seconds")

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return snapshot


def make_handler(state: AppState) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to `state`."""

    class OrganizerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_cors_headers(self, cache_control: str = "no-store") -> None:
            origin = self.headers.get("Origin")
            self.send_header("Access-Control-Allow-Origin", origin or "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Cache-Control", cache_control)

        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(code)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def _serve_file(
            self,
            file_path: Path,
            support_range: bool = False,
            cache_control: str = "no-store",
            send_etag: bool = False,
        ) -> None:
            if not file_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "File not found"})
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            if file_path.suffix.lower() == ".svg":
                ctype = "image/svg+xml"
            elif file_path.suffix.lower() == ".json":
                ctype = "application/manifest+json; charset=utf-8" if file_path.name == "manifest.json" else "application/json"
            else:
                ctype = mime or "application/octet-stream"
            st = os.stat(win_long_path(file_path))
            file_size = st.st_size
            etag = f'"{st.st_mtime_ns}-{file_size}"' if send_etag else ""

            range_hdr = self.headers.get("Range") if support_range else None
            if send_etag and not range_hdr:
                inm = self.headers.get("If-None-Match", "").strip()
                if inm and (inm == etag or etag in inm):
                    self.send_response(HTTPStatus.NOT_MODIFIED)
                    self._send_cors_headers(cache_control=cache_control)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return

            if range_hdr:
                m = _RANGE_RE.match(range_hdr.strip())
                if m:
                    start = int(m.group(1)) if m.group(1) else 0
                    end = int(m.group(2)) if m.group(2) else file_size - 1
                    end = min(end, file_size - 1)
                    if start > end or start >= file_size:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self._send_cors_headers(cache_control=cache_control)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    chunk_len = end - start + 1
                    self.send_response(HTTPStatus.PARTIAL_CONTENT)
                    self._send_cors_headers(cache_control=cache_control)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    if etag:
                        self.send_header("ETag", etag)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(chunk_len))
                    self.end_headers()
                    with open(win_long_path(file_path), "rb") as f:
                        f.seek(start)
                        remaining = chunk_len
                        while remaining > 0:
                            buf = f.read(min(65536, remaining))
                            if not buf:
                                break
                            self.wfile.write(buf)
                            remaining -= len(buf)
                    return

            self.send_response(HTTPStatus.OK)
            self._send_cors_headers(cache_control=cache_control)
            self.send_header("Content-Type", ctype)
            if support_range:
                self.send_header("Accept-Ranges", "bytes")
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Content-Length", str(file_size))
            self.end_headers()
            with open(win_long_path(file_path), "rb") as f:
                while buf := f.read(65536):
                    self.wfile.write(buf)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self._send_cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path in {"/", "/index.html"}:
                self._serve_file(state.web_dir / "index.html")
                return
            if path in {"/app.js", "/styles.css", "/manifest.json", "/icon.svg"}:
                self._serve_file(state.web_dir / path.lstrip("/"))
                return
            if path.startswith("/thumbs/"):
                rel = unquote(path[len("/thumbs/") :])
                target = _safe_child_path(state.thumbs_dir, rel)
                if target is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid thumbnail path"})
                    return
                self._serve_file(target, cache_control="private, max-age=86400, immutable")
                return
            if path.startswith("/api/media/"):
                rel = unquote(path[len("/api/media/") :])
                target = _safe_child_path(state.ccc_dir, rel)
                if target is None:
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid media path"})
                    return
                self._serve_file(
                    target,
                    support_range=True,
                    cache_control="private, max-age=3600",
                    send_etag=True,
                )
                return
            if path == "/api/browse":
                qs = parse_qs(parsed.query)
                req_path = qs.get("path", [""])[0]
                try:
                    self._send_json(HTTPStatus.OK, _browse_directory(state, req_path))
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": str(exc)})
                return
            if path == "/api/scan-status":
                with state.scan_lock:
                    self._send_json(HTTPStatus.OK, {"ok": True, **state.scan_state})
                return
            if path == "/api/status":
                with state.lock:
                    plan = _ensure_loaded(state, refresh_fs=False)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "source_name": state.ccc_dir.name or str(state.ccc_dir),
                            "library_name": state.pictures_dir.name or str(state.pictures_dir),
                            "secondary_name": state.secondary_dir.name if state.secondary_dir else "",
                            "ccc_dir": str(state.ccc_dir),
                            "pictures_dir": str(state.pictures_dir),
                            "secondary_dir": str(state.secondary_dir) if state.secondary_dir else "",
                            "remaining_count": plan["summary"]["total_files"],
                            "undo_count": plan["undo_count"],
                            "host": state.host,
                            "port": state.port,
                        },
                    )
                return
            if path == "/api/plan":
                with state.lock:
                    plan = _ensure_loaded(state, refresh_fs=True)
                    self._send_json(HTTPStatus.OK, plan)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return

            if path == "/api/move":
                rel_path = str(body.get("rel_path", "")).strip()
                target_folder = str(body.get("target_folder", "")).strip()
                dest_dir_raw = str(body.get("dest_dir", "")).strip()
                target_root = str(body.get("target_root", "primary")).strip() or "primary"
                if target_root not in {"primary", "secondary"}:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid target_root"})
                    return
                if not rel_path or (not target_folder and not dest_dir_raw):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "error": "rel_path and either target_folder or dest_dir required"},
                    )
                    return
                with state.lock:
                    try:
                        plan = _ensure_loaded(state, refresh_fs=False)
                        undo_stack = state.cached_undo if state.cached_undo is not None else []
                        state.cached_undo = undo_stack
                        res = _execute_single_move(
                            state,
                            plan,
                            undo_stack,
                            rel_path,
                            target_folder=target_folder,
                            dest_dir_raw=dest_dir_raw,
                            target_root=target_root,
                            remove_from_plan=True,
                            defer_recent_write=True,
                        )
                        existing = plan.get("existing_folders", [])
                        sec_folders = plan.get("secondary_folders", [])
                        plan["summary"] = _recompute_summary(plan["items"], existing)
                        plan["undo_count"] = len(undo_stack)
                        state.dirty_plan = True
                        if not res.get("skipped_identical"):
                            state.dirty_undo = True
                        _schedule_persist(state)
                        res["folders_changed"] = bool(res.get("created_folder"))
                        res["undo_count"] = len(undo_stack)
                        res["summary"] = plan["summary"]
                        res["existing_folders"] = existing
                        res["secondary_folders"] = sec_folders
                        res["recent_elsewhere"] = _load_recent_elsewhere(state)
                        self._send_json(HTTPStatus.OK, res)
                    except FileNotFoundError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
                    except ValueError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
                return

            if path == "/api/move-batch":
                moves = body.get("moves", [])
                if not isinstance(moves, list) or not moves:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "moves list required"})
                    return
                with state.lock:
                    plan = _ensure_loaded(state, refresh_fs=False)
                    undo_stack = state.cached_undo if state.cached_undo is not None else []
                    state.cached_undo = undo_stack
                    moved: list[dict[str, Any]] = []
                    skipped: list[dict[str, Any]] = []
                    errors: list[dict[str, Any]] = []
                    done_rels: set[str] = set()
                    any_created = False
                    for entry in moves:
                        rp = str(entry.get("rel_path", "")).strip()
                        tf = str(entry.get("target_folder", "")).strip()
                        dd = str(entry.get("dest_dir", "")).strip()
                        tr = str(entry.get("target_root", "primary")).strip() or "primary"
                        if not rp or (not tf and not dd):
                            errors.append({"rel_path": rp, "error": "missing rel_path or destination"})
                            continue
                        try:
                            r = _execute_single_move(
                                state,
                                plan,
                                undo_stack,
                                rp,
                                target_folder=tf,
                                dest_dir_raw=dd,
                                target_root=tr,
                                remove_from_plan=False,
                                defer_recent_write=True,
                            )
                            done_rels.add(rp)
                            if r.get("created_folder"):
                                any_created = True
                            if r.get("skipped_identical"):
                                skipped.append(r)
                            else:
                                moved.append(r)
                        except Exception as exc:
                            errors.append({"rel_path": rp, "error": str(exc)})
                    if done_rels:
                        plan["items"] = [it for it in plan.get("items", []) if it.get("rel_path") not in done_rels]
                    existing = plan.get("existing_folders", [])
                    sec_folders = plan.get("secondary_folders", [])
                    plan["summary"] = _recompute_summary(plan["items"], existing)
                    plan["undo_count"] = len(undo_stack)
                    if done_rels:
                        state.dirty_plan = True
                    if moved:
                        state.dirty_undo = True
                    if done_rels or moved:
                        _schedule_persist(state)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "moved": moved,
                            "skipped": skipped,
                            "errors": errors,
                            "folders_changed": any_created,
                            "undo_count": len(undo_stack),
                            "summary": plan["summary"],
                            "existing_folders": existing,
                            "secondary_folders": sec_folders,
                            "recent_elsewhere": _load_recent_elsewhere(state),
                        },
                    )
                return

            if path == "/api/config":
                with state.lock:
                    _flush_dirty(state)
                    raw_src = str(body.get("source_dir", state.ccc_dir)).strip()
                    raw_pic = str(body.get("pictures_dir", state.pictures_dir)).strip()
                    has_sec = "secondary_dir" in body
                    raw_sec = str(body.get("secondary_dir", "")).strip() if has_sec else (str(state.secondary_dir) if state.secondary_dir else "")

                    src_dir = Path(raw_src)
                    pic_dir = Path(raw_pic)
                    if not src_dir.is_dir():
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Source folder does not exist: {src_dir}"})
                        return
                    if not pic_dir.is_dir():
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Primary library does not exist: {pic_dir}"})
                        return
                    sec_res: Path | None = None
                    if raw_sec:
                        sec_dir = Path(raw_sec)
                        if not sec_dir.is_dir():
                            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Secondary library does not exist: {sec_dir}"})
                            return
                        sec_res = sec_dir.resolve()
                        if sec_res == src_dir.resolve():
                            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Secondary library cannot equal source folder."})
                            return

                    state.ccc_dir = src_dir.resolve()
                    state.pictures_dir = pic_dir.resolve()
                    state.secondary_dir = sec_res
                    _save_server_state(state)
                    _invalidate_cache(state)
                    plan = _ensure_loaded(state, refresh_fs=True)
                    self._send_json(HTTPStatus.OK, {"ok": True, **plan})
                return

            if path == "/api/undo":
                req_id = body.get("id")
                with state.lock:
                    plan = _ensure_loaded(state, refresh_fs=False)
                    undo_stack = state.cached_undo if state.cached_undo is not None else []
                    state.cached_undo = undo_stack
                    if not undo_stack:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Nothing to undo"})
                        return
                    idx = len(undo_stack) - 1
                    if req_id:
                        matches = [i for i, rec in enumerate(undo_stack) if rec.get("id") == req_id]
                        if not matches:
                            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Move id {req_id} not found"})
                            return
                        idx = matches[-1]
                    rec = undo_stack.pop(idx)
                    src = Path(rec["src"])
                    dest = Path(rec["dest"])
                    if not dest.exists():
                        plan["undo_count"] = len(undo_stack)
                        state.dirty_undo = True
                        _schedule_persist(state)
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Destination missing: {dest}"})
                        return
                    src.parent.mkdir(parents=True, exist_ok=True)
                    _fast_move_file(dest, src)
                    removed_folder = False
                    if rec.get("created_folder"):
                        folder_dir = Path(rec["dest_dir"]) if rec.get("dest_dir") else (state.pictures_dir / rec["target_folder"])
                        try:
                            if folder_dir.exists() and not any(folder_dir.iterdir()):
                                folder_dir.rmdir()
                                removed_folder = True
                        except OSError:
                            pass

                    existing = plan.get("existing_folders", [])
                    sec_folders = plan.get("secondary_folders", [])
                    if removed_folder:
                        t_folder = rec.get("target_folder")
                        t_root = rec.get("target_root", "primary")
                        if t_root == "secondary" and t_folder in sec_folders:
                            sec_folders = [f for f in sec_folders if f != t_folder]
                            plan["secondary_folders"] = sec_folders
                            state.cached_secondary_folders = sec_folders
                        elif t_root == "primary" and t_folder in existing:
                            existing = [f for f in existing if f != t_folder]
                            plan["existing_folders"] = existing
                            state.cached_existing_folders = existing

                    snap = rec.get("item_snapshot")
                    if snap and not any(it.get("rel_path") == snap.get("rel_path") for it in plan["items"]):
                        plan["items"].insert(0, snap)
                    plan["summary"] = _recompute_summary(plan["items"], existing)
                    plan["undo_count"] = len(undo_stack)
                    state.dirty_plan = True
                    state.dirty_undo = True
                    _schedule_persist(state)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "restored": snap,
                            "rel_path": rec["rel_path"],
                            "folders_changed": removed_folder,
                            "undo_count": len(undo_stack),
                            "summary": plan["summary"],
                            "existing_folders": existing,
                            "secondary_folders": sec_folders,
                        },
                    )
                return

            if path == "/api/dismiss":
                rel_path = str(body.get("rel_path", "")).strip()
                if not rel_path:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "rel_path required"})
                    return
                with state.lock:
                    plan = _ensure_loaded(state, refresh_fs=False)
                    dismissed = state.cached_dismissed if state.cached_dismissed is not None else []
                    if state.cached_dismissed_set is None:
                        state.cached_dismissed_set = set(dismissed)
                    if rel_path not in state.cached_dismissed_set:
                        dismissed.append(rel_path)
                        state.cached_dismissed_set.add(rel_path)
                        state.cached_dismissed = dismissed
                        state.dirty_dismissed = True
                    plan["items"] = [it for it in plan.get("items", []) if it.get("rel_path") != rel_path]
                    existing = plan.get("existing_folders", [])
                    plan["summary"] = _recompute_summary(plan["items"], existing)
                    state.dirty_plan = True
                    _schedule_persist(state)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "rel_path": rel_path,
                            "summary": plan["summary"],
                        },
                    )
                return

            if path in {"/api/scan", "/api/rescan"}:
                raw_src = str(body.get("source_dir", "")).strip()
                raw_pic = str(body.get("pictures_dir", "")).strip()
                has_sec = "secondary_dir" in body
                raw_sec = str(body.get("secondary_dir", "")).strip()
                src_dir = Path(raw_src) if raw_src else state.ccc_dir
                pic_dir = Path(raw_pic) if raw_pic else state.pictures_dir

                if not src_dir.is_dir():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Source folder does not exist: {src_dir}"})
                    return
                if not pic_dir.is_dir():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Library folder does not exist: {pic_dir}"})
                    return
                sec_res: Path | None = None
                if has_sec:
                    if raw_sec:
                        sec_dir = Path(raw_sec)
                        if not sec_dir.is_dir():
                            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Secondary library does not exist: {sec_dir}"})
                            return
                        sec_res = sec_dir.resolve()
                    else:
                        state.secondary_dir = None

                src_res = src_dir.resolve()
                pic_res = pic_dir.resolve()
                if src_res == pic_res or src_res.is_relative_to(pic_res) or pic_res.is_relative_to(src_res):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "error": "Source folder and destination library cannot be the same or nested inside each other."},
                    )
                    return

                try:
                    force_full = bool(body.get("force_full", False))
                    snapshot = _start_background_scan(
                        state, src_res, pic_res, secondary_dir=sec_res, force_full=force_full
                    )
                    self._send_json(HTTPStatus.ACCEPTED, {"ok": True, "started": True, "scan_state": snapshot})
                except RuntimeError as exc:
                    self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    return OrganizerHandler


class _OrganizerHTTPServer(ThreadingHTTPServer):
    def __init__(self, state: AppState) -> None:
        self.app_state = state
        super().__init__((state.host, state.port), make_handler(state))

    def server_close(self) -> None:
        _flush_dirty(self.app_state)
        super().server_close()


def create_server(state: AppState) -> ThreadingHTTPServer:
    """Create the `ThreadingHTTPServer` instance bound to `state.host` and `state.port`."""
    return _OrganizerHTTPServer(state)


def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def run_server(
    pictures_dir: Path = PICTURES_DIR,
    ccc_dir: Path = CCC_DIR,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    open_browser: bool = False,
) -> None:
    """Start the local companion HTTP server and block until interrupted."""
    saved = _read_json(OUTPUT_DIR / "server_state.json", {})
    if ccc_dir == CCC_DIR and saved.get("ccc_dir") and Path(saved["ccc_dir"]).is_dir():
        ccc_dir = Path(saved["ccc_dir"])
    if pictures_dir == PICTURES_DIR and saved.get("pictures_dir") and Path(saved["pictures_dir"]).is_dir():
        pictures_dir = Path(saved["pictures_dir"])
    secondary_dir = (
        Path(saved["secondary_dir"])
        if saved.get("secondary_dir") and Path(saved["secondary_dir"]).is_dir()
        else None
    )

    state = AppState(
        ccc_dir=ccc_dir,
        pictures_dir=pictures_dir,
        secondary_dir=secondary_dir,
        output_dir=OUTPUT_DIR,
        thumbs_dir=THUMBS_DIR,
        web_dir=WEB_DIR,
        host=host,
        port=port,
    )
    atexit.register(_flush_dirty, state)
    server = create_server(state)
    local_url = f"http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}"
    print(f"Organizer companion server running at {local_url}")
    if host == "0.0.0.0":
        lan_ip = _detect_lan_ip()
        if lan_ip:
            print(f"  LAN / Android URL : http://{lan_ip}:{port}")
    print(f"  Source  : {ccc_dir}")
    print(f"  Library : {pictures_dir}")
    if open_browser:
        import webbrowser

        webbrowser.open(local_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down companion server...")
    finally:
        server.server_close()
