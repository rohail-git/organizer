"""SigLIP2 vision embedder and library character reference index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from huggingface_hub import hf_hub_download, list_repo_files
from PIL import Image
from tqdm import tqdm

from .config import (
    CACHE_DIR,
    IMAGE_EXTS,
    MAX_REF_PER_FOLDER,
    SIGLIP2_REPO,
    create_ort_session,
)
from .media import load_frames, rgba_to_white_rgb
from .taxonomy import FolderTaxonomy


def _l2_normalize(arr: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(arr, axis=-1, keepdims=True)
    return (arr / np.maximum(norms, 1e-8)).astype(np.float32)


class SigLIP2Embedder:
    """Wrapper around onnx-community/siglip2-base-patch16-384-ONNX vision encoder."""

    def __init__(self, repo_id: str = SIGLIP2_REPO):
        self.repo_id = repo_id
        repo_files = set(list_repo_files(repo_id=repo_id))
        self.model_path = hf_hub_download(repo_id=repo_id, filename="onnx/vision_model.onnx")
        if "onnx/vision_model.onnx_data" in repo_files:
            hf_hub_download(repo_id=repo_id, filename="onnx/vision_model.onnx_data")

        self.session, self.provider = create_ort_session(self.model_path, warmup_fn=self._warmup)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.output_names = [o.name for o in self.session.get_outputs()]
        self.batch_size = 4 if self.provider == "DmlExecutionProvider" else 8

    def _warmup(self, sess: Any) -> None:
        inp = sess.get_inputs()[0]
        sess.run(None, {inp.name: np.zeros((1, 3, 384, 384), dtype=np.float32)})

    @staticmethod
    def preprocess(img: Image.Image) -> np.ndarray:
        """Composite RGBA on white, resize 384x384 BILINEAR, normalize (x/255 - 0.5)/0.5, NCHW."""
        rgb = rgba_to_white_rgb(img)
        resized = rgb.resize((384, 384), Image.Resampling.BILINEAR)
        arr = np.asarray(resized, dtype=np.float32) / 255.0
        arr = (arr - 0.5) / 0.5
        return np.transpose(arr, (2, 0, 1))

    def embed_images(self, images: list[Image.Image]) -> np.ndarray:
        """Return L2-normalized `(N, D)` float32 embeddings for a list of PIL images."""
        if not images:
            return np.zeros((0, 768), dtype=np.float32)

        all_embs: list[np.ndarray] = []
        for start in range(0, len(images), self.batch_size):
            chunk = images[start : start + self.batch_size]
            batch = np.stack([self.preprocess(im) for im in chunk], axis=0).astype(np.float32)
            outputs = self.session.run(None, {self.input_name: batch})
            out_map = dict(zip(self.output_names, outputs))
            if "pooler_output" in out_map:
                emb = out_map["pooler_output"]
            elif "image_embeds" in out_map:
                emb = out_map["image_embeds"]
            else:
                # Fallback: pooler_output is typically output[1] or mean-pool output[0]
                emb = outputs[1] if len(outputs) > 1 and outputs[1].ndim == 2 else outputs[0]
                if emb.ndim == 3:
                    emb = emb.mean(axis=1)
            all_embs.append(_l2_normalize(emb))
        return np.concatenate(all_embs, axis=0)

    def embed_frames_single(self, frames: list[Image.Image]) -> np.ndarray | None:
        """Embed 1+ frames for a single media file and average into one L2-normalized vector."""
        if not frames:
            return None
        embs = self.embed_images(frames)
        if embs.shape[0] == 1:
            return embs[0]
        avg = embs.mean(axis=0, keepdims=True)
        return _l2_normalize(avg)[0]


def _evenly_spaced(items: list[Path], limit: int) -> list[Path]:
    if len(items) <= limit:
        return items
    if limit == 1:
        return [items[0]]
    indices = sorted({round(i * (len(items) - 1) / (limit - 1)) for i in range(limit)})
    return [items[i] for i in indices]


class PicturesReferenceIndex:
    """Cosine-similarity index over sampled images from library character folders."""

    def __init__(
        self,
        embeddings: np.ndarray,
        folders: list[str],
        rel_paths: list[str],
    ):
        self.embeddings = embeddings.astype(np.float32)
        self.folders = folders
        self.rel_paths = rel_paths
        self.folder_indices: dict[str, list[int]] = {}
        for idx, folder in enumerate(folders):
            self.folder_indices.setdefault(folder, []).append(idx)

    @staticmethod
    def _plan_targets(
        pictures_dir: Path,
        taxonomy: FolderTaxonomy,
        max_ref_per_folder: int,
        cache_dir: Path,
    ) -> tuple[
        Path,
        Path,
        list[dict[str, Any]],
        list[np.ndarray],
        list[tuple[str, str, Path, int, int]],
    ]:
        cache_dir.mkdir(parents=True, exist_ok=True)
        npz_path = cache_dir / "pictures_siglip2_index.npz"
        meta_path = cache_dir / "pictures_siglip2_meta.json"

        existing_map: dict[str, tuple[int, int, str, np.ndarray]] = {}
        if npz_path.exists() and meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                data = np.load(npz_path)
                mat = data["embeddings"]
                records = meta.get("records", [])
                if len(records) == mat.shape[0]:
                    for i, rec in enumerate(records):
                        existing_map[rec["rel_path"]] = (
                            rec["size"],
                            rec["mtime_ns"],
                            rec["folder"],
                            mat[i],
                        )
            except Exception:
                existing_map = {}

        targets: list[tuple[str, str, Path, int, int]] = []
        for folder in taxonomy.character_folders:
            folder_path = pictures_dir / folder
            imgs = sorted(
                (p for p in folder_path.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
                key=lambda p: str(p.relative_to(pictures_dir)).lower(),
            )
            for p in _evenly_spaced(imgs, max_ref_per_folder):
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = str(p.relative_to(pictures_dir))
                targets.append((rel, folder, p, st.st_size, st.st_mtime_ns))

        kept_records: list[dict[str, Any]] = []
        kept_vecs: list[np.ndarray] = []
        pending: list[tuple[str, str, Path, int, int]] = []

        for rel, folder, p, sz, mtime_ns in targets:
            cached = existing_map.get(rel)
            if cached and cached[0] == sz and cached[1] == mtime_ns and cached[2] == folder:
                kept_records.append({"rel_path": rel, "folder": folder, "size": sz, "mtime_ns": mtime_ns})
                kept_vecs.append(cached[3])
            else:
                pending.append((rel, folder, p, sz, mtime_ns))

        return npz_path, meta_path, kept_records, kept_vecs, pending

    @classmethod
    def count_pending(
        cls,
        pictures_dir: Path,
        taxonomy: FolderTaxonomy,
        max_ref_per_folder: int = MAX_REF_PER_FOLDER,
        cache_dir: Path = CACHE_DIR,
    ) -> int:
        """Return how many sampled library reference images are missing or changed vs cache."""
        _, _, _, _, pending = cls._plan_targets(pictures_dir, taxonomy, max_ref_per_folder, cache_dir)
        return len(pending)

    @classmethod
    def build_or_load(
        cls,
        pictures_dir: Path,
        taxonomy: FolderTaxonomy,
        embedder: SigLIP2Embedder | None = None,
        max_ref_per_folder: int = MAX_REF_PER_FOLDER,
        cache_dir: Path = CACHE_DIR,
        embedder_factory: Any = None,
    ) -> "PicturesReferenceIndex":
        npz_path, meta_path, kept_records, kept_vecs, pending = cls._plan_targets(
            pictures_dir, taxonomy, max_ref_per_folder, cache_dir
        )

        def save_checkpoint() -> None:
            if not kept_vecs:
                return
            mat_out = np.stack(kept_vecs, axis=0).astype(np.float32)
            tmp_npz = npz_path.with_suffix(".tmp.npz")
            np.savez_compressed(tmp_npz, embeddings=mat_out)
            tmp_npz.replace(npz_path)
            tmp_meta = meta_path.with_suffix(".tmp")
            with open(tmp_meta, "w", encoding="utf-8") as f:
                json.dump({"records": kept_records}, f)
            tmp_meta.replace(meta_path)

        if pending:
            active_embedder = embedder or (embedder_factory() if embedder_factory else SigLIP2Embedder())
            print(
                f"Indexing {len(pending)} new/changed library reference images "
                f"({len(kept_records)} cached) using {active_embedder.provider}..."
            )
            batch_imgs: list[Image.Image] = []
            batch_meta: list[tuple[str, str, int, int]] = []
            processed_since_save = 0

            for rel, folder, p, sz, mtime_ns in tqdm(pending, desc="Library SigLIP2", unit="img"):
                frames = load_frames(p, max_video_frames=1, max_gif_frames=1)
                if not frames:
                    continue
                batch_imgs.append(frames[0])
                batch_meta.append((rel, folder, sz, mtime_ns))

                if len(batch_imgs) >= active_embedder.batch_size:
                    embs = active_embedder.embed_images(batch_imgs)
                    for idx, (r_rel, r_folder, r_sz, r_mt) in enumerate(batch_meta):
                        kept_records.append(
                            {"rel_path": r_rel, "folder": r_folder, "size": r_sz, "mtime_ns": r_mt}
                        )
                        kept_vecs.append(embs[idx])
                    processed_since_save += len(batch_imgs)
                    batch_imgs.clear()
                    batch_meta.clear()
                    if processed_since_save >= 400:
                        save_checkpoint()
                        processed_since_save = 0

            if batch_imgs:
                embs = active_embedder.embed_images(batch_imgs)
                for idx, (r_rel, r_folder, r_sz, r_mt) in enumerate(batch_meta):
                    kept_records.append(
                        {"rel_path": r_rel, "folder": r_folder, "size": r_sz, "mtime_ns": r_mt}
                    )
                    kept_vecs.append(embs[idx])
            save_checkpoint()
        elif not npz_path.exists() and kept_vecs:
            save_checkpoint()

        if not kept_vecs:
            return cls(np.zeros((0, 768), dtype=np.float32), [], [])

        return cls(
            embeddings=np.stack(kept_vecs, axis=0),
            folders=[r["folder"] for r in kept_records],
            rel_paths=[r["rel_path"] for r in kept_records],
        )

    def query(self, emb: np.ndarray | None, top_k: int = 5) -> tuple[list[dict[str, Any]], float]:
        """Return top-k matching folders `(folder, score, max_sim, best_ref)` and top1-top2 margin."""
        if emb is None or self.embeddings.shape[0] == 0:
            return [], 0.0

        sims = self.embeddings @ emb
        folder_results: list[dict[str, Any]] = []
        for folder, idxs in self.folder_indices.items():
            f_sims = sims[idxs]
            best_local = int(np.argmax(f_sims))
            max_sim = float(f_sims[best_local])
            if len(f_sims) >= 3:
                top3 = np.sort(f_sims)[-3:]
                score = 0.7 * max_sim + 0.3 * float(top3.mean())
            else:
                score = max_sim
            folder_results.append(
                {
                    "folder": folder,
                    "score": round(score, 4),
                    "max_sim": round(max_sim, 4),
                    "best_ref": self.rel_paths[idxs[best_local]],
                }
            )

        folder_results.sort(key=lambda x: x["score"], reverse=True)
        top = folder_results[:top_k]
        margin = round(top[0]["score"] - top[1]["score"], 4) if len(top) >= 2 else (top[0]["score"] if top else 0.0)
        return top, margin


def load_ccc_siglip_cache(cache_dir: Path = CACHE_DIR) -> dict[str, tuple[int, int, np.ndarray]]:
    npz_path = cache_dir / "ccc_siglip2_embeddings.npz"
    meta_path = cache_dir / "ccc_siglip2_meta.json"
    if not npz_path.exists() or not meta_path.exists():
        return {}
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        mat = np.load(npz_path)["embeddings"]
        records = meta.get("records", [])
        if len(records) != mat.shape[0]:
            return {}
        return {
            rec["rel_path"]: (rec["size"], rec["mtime_ns"], mat[i])
            for i, rec in enumerate(records)
        }
    except Exception:
        return {}


def save_ccc_siglip_cache(
    records: list[dict[str, Any]],
    vecs: list[np.ndarray],
    cache_dir: Path = CACHE_DIR,
) -> None:
    if not vecs:
        return
    cache_dir.mkdir(parents=True, exist_ok=True)
    npz_path = cache_dir / "ccc_siglip2_embeddings.npz"
    meta_path = cache_dir / "ccc_siglip2_meta.json"

    tmp_npz = npz_path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp_npz, embeddings=np.stack(vecs, axis=0).astype(np.float32))
    tmp_npz.replace(npz_path)

    tmp_meta = meta_path.with_suffix(".tmp")
    with open(tmp_meta, "w", encoding="utf-8") as f:
        json.dump({"records": records}, f)
    tmp_meta.replace(meta_path)
