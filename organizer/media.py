"""Image/video frame loading and thumbnail generation."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

from .config import IMAGE_EXTS, VIDEO_EXTS, win_long_path


def _load_image_frames(path: Path, max_gif_frames: int) -> list[Image.Image]:
    """Load up to `max_gif_frames` evenly spaced RGBA frames from an image or animated GIF/WebP."""
    frames: list[Image.Image] = []
    with Image.open(win_long_path(path)) as img:
        n_frames = getattr(img, "n_frames", 1)
        if n_frames <= 1:
            fixed = ImageOps.exif_transpose(img)
            frames.append(fixed.convert("RGBA"))
            return frames

        count = min(max_gif_frames, n_frames)
        if count == 1:
            indices = [0]
        else:
            indices = sorted({round(i * (n_frames - 1) / (count - 1)) for i in range(count)})
        for idx in indices:
            img.seek(idx)
            frames.append(img.convert("RGBA"))
    return frames


def _load_video_frames(path: Path, max_video_frames: int) -> list[Image.Image]:
    """Sample up to `max_video_frames` evenly spaced RGBA frames from a video using PyAV."""
    import av

    frames: list[Image.Image] = []
    container = av.open(win_long_path(path))
    try:
        video_streams = [s for s in container.streams if s.type == "video"]
        if not video_streams:
            return []
        stream = video_streams[0]
        stream.thread_type = "AUTO"

        # Determine duration in seconds if available
        duration_sec: float | None = None
        if stream.duration is not None and stream.time_base is not None:
            duration_sec = float(stream.duration * stream.time_base)
        elif container.duration is not None:
            duration_sec = float(container.duration / av.time_base)

        if duration_sec and duration_sec > 0.2 and stream.time_base is not None:
            start = duration_sec * 0.05 if duration_sec > 2.0 else 0.0
            end = duration_sec * 0.95 if duration_sec > 2.0 else duration_sec * 0.9
            if max_video_frames == 1:
                targets = [(start + end) / 2.0]
            else:
                step = (end - start) / max(1, max_video_frames - 1)
                targets = [start + i * step for i in range(max_video_frames)]

            for t in targets:
                pts = int(t / float(stream.time_base))
                try:
                    container.seek(max(0, pts), stream=stream, backward=True, any_frame=False)
                except Exception:
                    break
                for frame in container.decode(stream):
                    frames.append(frame.to_image().convert("RGBA"))
                    break

        if not frames:
            # Sequential fallback for containers without duration metadata
            container.seek(0)
            decoded: list[Image.Image] = []
            for i, frame in enumerate(container.decode(stream)):
                if i % 15 == 0:
                    decoded.append(frame.to_image().convert("RGBA"))
                if len(decoded) >= max_video_frames * 3:
                    break
            if decoded:
                if len(decoded) <= max_video_frames:
                    frames = decoded
                else:
                    step = (len(decoded) - 1) / max(1, max_video_frames - 1)
                    frames = [decoded[round(i * step)] for i in range(max_video_frames)]
    finally:
        container.close()
    return frames


def load_frames(
    path: Path,
    max_video_frames: int = 5,
    max_gif_frames: int = 3,
) -> list[Image.Image]:
    """Load RGBA frames from an image, animated GIF/WebP, or video file."""
    ext = path.suffix.lower()
    try:
        if ext in IMAGE_EXTS:
            return _load_image_frames(path, max_gif_frames=max_gif_frames)
        if ext in VIDEO_EXTS:
            return _load_video_frames(path, max_video_frames=max_video_frames)
    except Exception:
        return []
    return []


def rgba_to_white_rgb(img: Image.Image) -> Image.Image:
    """Composite an RGBA image over a solid white RGB background."""
    if img.mode != "RGBA":
        return img.convert("RGB")
    bg = Image.new("RGB", img.size, (255, 255, 255))
    bg.paste(img, mask=img.split()[3])
    return bg


def ensure_thumbnail(
    src: Path,
    thumb_path: Path,
    first_frame: Image.Image | None = None,
    max_size: int = 240,
) -> Path | None:
    """Create a cached JPEG thumbnail at `thumb_path` if missing."""
    try:
        if thumb_path.exists() and thumb_path.stat().st_size > 0:
            return thumb_path
        frame = first_frame
        if frame is None:
            loaded = load_frames(src, max_video_frames=1, max_gif_frames=1)
            if not loaded:
                return None
            frame = loaded[0]
        rgb = rgba_to_white_rgb(frame)
        rgb.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(thumb_path, format="JPEG", quality=82)
        return thumb_path
    except Exception:
        return None
