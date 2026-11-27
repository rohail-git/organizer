"""Configuration constants and shared runtime helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

PICTURES_DIR = Path(
    os.environ.get("ORGANIZER_LIBRARY_DIR")
    or os.environ.get("ORGANIZER_PICTURES_DIR")
    or (Path.home() / "Pictures")
)
CCC_DIR = Path(
    os.environ.get("ORGANIZER_SOURCE_DIR")
    or os.environ.get("ORGANIZER_CCC_DIR")
    or (Path.home() / "Downloads")
)
WORK_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = WORK_DIR / "cache"
OUTPUT_DIR = WORK_DIR / "output"
THUMBS_DIR = OUTPUT_DIR / "thumbs"
WEB_DIR = WORK_DIR / "web"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
VIDEO_EXTS = {".mp4", ".webm", ".mkv"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

MAX_REF_PER_FOLDER = 8
WD14_AUTO_THRESHOLD = 0.65
WD14_REVIEW_THRESHOLD = 0.30
WD14_SUBJECT_THRESHOLD = 0.35
SIGLIP_AUTO_THRESHOLD = 0.82
SIGLIP_AUTO_MARGIN = 0.06
SIGLIP_REVIEW_THRESHOLD = 0.72

WD14_REPO = "SmilingWolf/wd-eva02-large-tagger-v3"
SIGLIP2_REPO = "onnx-community/siglip2-base-patch16-384-ONNX"


def win_long_path(path: Path | str) -> str:
    """Return a Windows extended-length path when path length >= 240 chars."""
    p_str = os.path.abspath(str(path))
    if os.name == "nt" and len(p_str) >= 240 and not p_str.startswith("\\\\?\\"):
        if p_str.startswith("\\\\"):
            return "\\\\?\\UNC\\" + p_str[2:]
        return "\\\\?\\" + p_str
    return p_str


def create_ort_session(
    model_path: str | Path,
    warmup_fn: Callable[[Any], None] | None = None,
) -> tuple[Any, str]:
    """Create an ONNX Runtime session preferring DirectML with automatic CPU fallback."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 3

    available = ort.get_available_providers()
    if "DmlExecutionProvider" in available:
        try:
            sess = ort.InferenceSession(
                str(model_path),
                sess_options=opts,
                providers=["DmlExecutionProvider", "CPUExecutionProvider"],
            )
            if warmup_fn is not None:
                warmup_fn(sess)
            active = sess.get_providers()[0]
            return sess, active
        except Exception as exc:
            print(f"[warn] DirectML failed ({exc}); falling back to CPUExecutionProvider")

    sess = ort.InferenceSession(
        str(model_path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )
    if warmup_fn is not None:
        warmup_fn(sess)
    return sess, sess.get_providers()[0]
