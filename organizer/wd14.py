"""WD14 (EVA02-Large v3) ONNX tagger for character and gender detection."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
from huggingface_hub import hf_hub_download
from PIL import Image

from .config import CACHE_DIR, WD14_REPO, create_ort_session
from .media import rgba_to_white_rgb

SUBJECT_COUNT_TAGS = {"1girl", "2girls", "3girls", "4girls", "5girls", "6+girls", "multiple_girls"}
MULTI_SUBJECT_TAGS = {"2girls", "3girls", "4girls", "5girls", "6+girls", "multiple_girls"}
MALE_COUNT_TAGS = {"1boy", "2boys", "3boys", "4boys", "5boys", "6+boys", "multiple_boys"}


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


class WD14Tagger:
    """Wrapper around SmilingWolf/wd-eva02-large-tagger-v3 ONNX model."""

    def __init__(self, repo_id: str = WD14_REPO):
        self.repo_id = repo_id
        self.model_path = hf_hub_download(repo_id=repo_id, filename="model.onnx")
        self.tags_path = hf_hub_download(repo_id=repo_id, filename="selected_tags.csv")

        self.tag_names: list[str] = []
        self.tag_categories: list[int] = []
        with open(self.tags_path, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                self.tag_names.append(row["name"])
                self.tag_categories.append(int(row["category"]))

        self.char_indices = [i for i, c in enumerate(self.tag_categories) if c == 4]
        self.gen_indices = [i for i, c in enumerate(self.tag_categories) if c == 0]
        self.name_to_idx = {name: i for i, name in enumerate(self.tag_names)}

        self.session, self.provider = create_ort_session(self.model_path, warmup_fn=self._warmup)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.input_shape = inp.shape
        self.output_name = self.session.get_outputs()[0].name
        self.is_nchw = len(self.input_shape) == 4 and self.input_shape[1] == 3
        self.img_size = int(self.input_shape[2] if self.is_nchw else self.input_shape[1]) or 448

    def _warmup(self, sess: Any) -> None:
        inp = sess.get_inputs()[0]
        shape = inp.shape
        is_nchw = len(shape) == 4 and shape[1] == 3
        sz = int(shape[2] if is_nchw else shape[1]) or 448
        dummy_shape = (1, 3, sz, sz) if is_nchw else (1, sz, sz, 3)
        sess.run([sess.get_outputs()[0].name], {inp.name: np.zeros(dummy_shape, dtype=np.float32)})

    def preprocess(self, img: Image.Image) -> np.ndarray:
        """Composite RGBA onto white, pad to square, resize 448x448 BICUBIC, RGB->BGR float32 [0..255]."""
        rgb = rgba_to_white_rgb(img)
        w, h = rgb.size
        max_dim = max(w, h)
        square = Image.new("RGB", (max_dim, max_dim), (255, 255, 255))
        square.paste(rgb, ((max_dim - w) // 2, (max_dim - h) // 2))
        resized = square.resize((self.img_size, self.img_size), Image.Resampling.BICUBIC)
        arr = np.asarray(resized, dtype=np.float32)
        arr = arr[:, :, ::-1].copy()  # RGB -> BGR
        if self.is_nchw:
            arr = np.transpose(arr, (2, 0, 1))
        return np.expand_dims(arr, axis=0)

    def predict_frames(self, frames: list[Image.Image]) -> dict[str, Any]:
        """Run WD14 across one or more frames and aggregate probabilities."""
        if not frames:
            return {
                "characters": [],
                "general": [],
                "subject_score": 0.0,
                "single_subject_score": 0.0,
                "multi_subject_score": 0.0,
                "male_score": 0.0,
                "no_humans_score": 0.0,
            }

        frame_probs: list[np.ndarray] = []
        for fr in frames:
            batch = self.preprocess(fr)
            raw = self.session.run([self.output_name], {self.input_name: batch})[0][0]
            if float(raw.min()) < -0.01 or float(raw.max()) > 1.01:
                raw = _sigmoid(raw)
            frame_probs.append(raw.astype(np.float32))

        if len(frame_probs) == 1:
            probs = frame_probs[0]
        else:
            stacked = np.stack(frame_probs, axis=0)
            probs = 0.6 * stacked.max(axis=0) + 0.4 * stacked.mean(axis=0)

        char_scores = [(self.tag_names[i], float(probs[i])) for i in self.char_indices]
        char_scores.sort(key=lambda x: x[1], reverse=True)
        top_chars = [[name, round(score, 4)] for name, score in char_scores[:5]]

        gen_scores = [(self.tag_names[i], float(probs[i])) for i in self.gen_indices]
        gen_scores.sort(key=lambda x: x[1], reverse=True)
        top_gen = [[name, round(score, 4)] for name, score in gen_scores[:10]]

        def max_tag_score(tags: set[str]) -> float:
            vals = [float(probs[self.name_to_idx[t]]) for t in tags if t in self.name_to_idx]
            return round(max(vals), 4) if vals else 0.0

        return {
            "characters": top_chars,
            "general": top_gen,
            "subject_score": max_tag_score(SUBJECT_COUNT_TAGS),
            "single_subject_score": max_tag_score({"1girl"}),
            "multi_subject_score": max_tag_score(MULTI_SUBJECT_TAGS),
            "male_score": max_tag_score(MALE_COUNT_TAGS),
            "no_humans_score": max_tag_score({"no_humans"}),
        }


def load_wd14_cache(cache_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = cache_path or (CACHE_DIR / "ccc_wd14_results.json")
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_wd14_cache(cache: dict[str, dict[str, Any]], cache_path: Path | None = None) -> None:
    path = cache_path or (CACHE_DIR / "ccc_wd14_results.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)
    tmp.replace(path)
