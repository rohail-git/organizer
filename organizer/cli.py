"""CLI entrypoint for scanning, applying, undoing, and serving the character organizer."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np
from tqdm import tqdm

from .applier import apply_plan, undo_moves
from .classifier import BUCKET_ORDER, PlanItem, classify_item, generate_review_html, save_plan_json
from .config import (
    CACHE_DIR,
    CCC_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_REF_PER_FOLDER,
    MEDIA_EXTS,
    OUTPUT_DIR,
    PICTURES_DIR,
)
from .dedup import find_duplicates
from .media import ensure_thumbnail, load_frames
from .siglip import (
    PicturesReferenceIndex,
    SigLIP2Embedder,
    load_ccc_siglip_cache,
    save_ccc_siglip_cache,
)
from .taxonomy import FolderTaxonomy
from .wd14 import WD14Tagger, load_wd14_cache, save_wd14_cache


def _thumb_paths(thumbs_dir: Path, rel: str, full_key: str, stem: str) -> tuple[str, Path, Path]:
    safe_stem = stem[:32].replace(" ", "_")
    full_hash = hashlib.md5(full_key.encode("utf-8")).hexdigest()[:12]
    rel_hash = hashlib.md5(rel.encode("utf-8")).hexdigest()[:12]
    name_full = f"{full_hash}_{safe_stem}.jpg"
    name_rel = f"{rel_hash}_{safe_stem}.jpg"
    return f"thumbs/{name_full}", thumbs_dir / name_full, thumbs_dir / name_rel


def _load_json_safe(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def run_scan(
    pictures_dir: Path,
    ccc_dir: Path,
    max_ref_per_folder: int,
    limit: int | None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    output_dir: Path = OUTPUT_DIR,
    force_full: bool = False,
) -> None:
    """Scan `ccc_dir` incrementally (or fully if `force_full=True`) without moving files."""

    def report(stage: str, current: int, total: int, message: str) -> None:
        if progress_cb is not None:
            progress_cb({"stage": stage, "current": current, "total": total, "message": message})

    thumbs_dir = output_dir / "thumbs"
    plan_path = output_dir / "plan.json"
    html_path = output_dir / "review.html"
    dismissed_path = output_dir / "dismissed.json"
    src_resolved = ccc_dir.resolve()
    pic_resolved = pictures_dir.resolve()

    report("checking", 0, 0, "Checking for new or changed files...")
    print(f"Scanning taxonomy in {pictures_dir}...")
    taxonomy = FolderTaxonomy.from_pictures_dir(pictures_dir)
    print(
        f"Found {len(taxonomy.all_folders)} folders "
        f"({len(taxonomy.character_folders)} character folders indexed for SigLIP2)."
    )

    ccc_files = sorted(
        (p for p in ccc_dir.rglob("*") if p.is_file() and p.suffix.lower() in MEDIA_EXTS),
        key=lambda p: str(p.relative_to(ccc_dir)).lower(),
    )
    if limit is not None and limit > 0:
        ccc_files = ccc_files[:limit]
        print(f"Smoke-test limit active: processing first {len(ccc_files)} files.")

    prev_plan = _load_json_safe(plan_path, {})
    prev_meta = prev_plan.get("metadata", {}) if isinstance(prev_plan, dict) else {}
    same_dirs = False
    try:
        same_dirs = (
            bool(prev_meta.get("ccc_dir"))
            and bool(prev_meta.get("pictures_dir"))
            and Path(prev_meta["ccc_dir"]).resolve() == src_resolved
            and Path(prev_meta["pictures_dir"]).resolve() == pic_resolved
        )
    except OSError:
        same_dirs = False

    allow_rel_fallback = same_dirs or src_resolved.name.lower() == "ccc"
    wd14_cache = load_wd14_cache()
    siglip_cache = load_ccc_siglip_cache()
    pending_refs = PicturesReferenceIndex.count_pending(
        pictures_dir=pictures_dir,
        taxonomy=taxonomy,
        max_ref_per_folder=max_ref_per_folder,
        cache_dir=CACHE_DIR,
    )

    # Pre-check what needs AI or thumbnail generation before loading any ONNX model
    dismissed = set(_load_json_safe(dismissed_path, [])) if same_dirs else set()
    prev_items = prev_plan.get("items", []) if isinstance(prev_plan, dict) else []
    prev_by_rel = {it.get("rel_path"): it for it in prev_items if it.get("rel_path")}

    file_meta: list[tuple[Path, str, str, Any, str, Path, Path]] = []
    current_rels: set[str] = set()
    need_wd_any = force_full
    need_sig_any = force_full or pending_refs > 0
    untracked_or_changed = 0

    for p in ccc_files:
        rel = str(p.relative_to(ccc_dir))
        current_rels.add(rel)
        full_key = str(p.resolve())
        st = p.stat()
        thumb_rel_new, thumb_abs_new, thumb_abs_old = _thumb_paths(thumbs_dir, rel, full_key, p.stem)
        file_meta.append((p, rel, full_key, st, thumb_rel_new, thumb_abs_new, thumb_abs_old))

        prev_it = prev_by_rel.get(rel)
        in_prev_or_dismissed = (rel in dismissed) or (prev_it is not None and prev_it.get("file_size") == st.st_size)
        if not in_prev_or_dismissed:
            untracked_or_changed += 1

        cached_wd = wd14_cache.get(full_key) or (wd14_cache.get(rel) if allow_rel_fallback else None)
        has_wd = bool(cached_wd and cached_wd.get("size") == st.st_size and cached_wd.get("mtime_ns") == st.st_mtime_ns)
        if not has_wd:
            need_wd_any = True

        sig_key = full_key if (full_key in siglip_cache or not allow_rel_fallback) else rel
        cached_sig = siglip_cache.get(sig_key)
        has_sig = bool(cached_sig and cached_sig[0] == st.st_size and cached_sig[1] == st.st_mtime_ns)
        if not has_sig:
            need_sig_any = True

    # Zero-change fast path: no new/modified files, no new library refs, same folders
    if (
        not force_full
        and limit is None
        and same_dirs
        and untracked_or_changed == 0
        and pending_refs == 0
        and prev_plan.get("existing_folders", []) == taxonomy.all_folders
        and not need_wd_any
        and not need_sig_any
    ):
        pruned_items = [it for it in prev_items if it.get("rel_path") in current_rels]
        if len(pruned_items) != len(prev_items):
            counts = {b: 0 for b in BUCKET_ORDER}
            new_folders: set[str] = set()
            existing_set = set(taxonomy.all_folders)
            for it in pruned_items:
                b = it.get("bucket", "unidentified")
                if b not in counts:
                    b = "unidentified"
                    it["bucket"] = b
                counts[b] = counts.get(b, 0) + 1
                tf = str(it.get("target_folder", "")).strip()
                is_new = bool(tf) and tf not in existing_set
                it["is_new_folder"] = is_new
                if is_new:
                    new_folders.add(tf)
            prev_plan["generated_at"] = datetime.now().isoformat(timespec="seconds")
            prev_plan["items"] = pruned_items
            prev_plan["summary"] = {
                "total_files": len(pruned_items),
                "counts": counts,
                "proposed_new_folders": sorted(new_folders),
            }
            plan_path.parent.mkdir(parents=True, exist_ok=True)
            with open(plan_path, "w", encoding="utf-8") as f:
                json.dump(prev_plan, f, indent=2)
            generate_review_html(prev_plan, html_path)

        msg = f"Up to date — 0 new or changed files ({len(pruned_items)} cached, skipped AI models)."
        print(msg)
        report("done", len(ccc_files), len(ccc_files), msg)
        return

    report("dedup", 0, len(ccc_files), f"Checking duplicates between {ccc_dir.name} and {pictures_dir.name}...")
    print(f"Checking exact SHA-256 duplicates between {ccc_dir} and {pictures_dir}...")
    dup_info = find_duplicates(ccc_dir=ccc_dir, pictures_dir=pictures_dir)
    print(
        f"Duplicates: {len(dup_info['in_pictures'])} already in library, "
        f"{len(dup_info['in_ccc'])} internal duplicates in {ccc_dir.name}."
    )

    # Re-evaluate model need excluding exact duplicates
    if not force_full:
        need_wd_any = False
        need_sig_any = pending_refs > 0
        for p, rel, full_key, st, _, _, _ in file_meta:
            if rel in dup_info["in_pictures"] or rel in dup_info["in_ccc"]:
                continue
            cached_wd = wd14_cache.get(full_key) or (wd14_cache.get(rel) if allow_rel_fallback else None)
            if not (cached_wd and cached_wd.get("size") == st.st_size and cached_wd.get("mtime_ns") == st.st_mtime_ns):
                need_wd_any = True
            sig_key = full_key if (full_key in siglip_cache or not allow_rel_fallback) else rel
            cached_sig = siglip_cache.get(sig_key)
            if not (cached_sig and cached_sig[0] == st.st_size and cached_sig[1] == st.st_mtime_ns):
                need_sig_any = True

    wd14: WD14Tagger | None = None
    if need_wd_any:
        report("models", 0, len(ccc_files), "Loading WD14 tagger for new/changed files...")
        print("Loading WD14 Tagger...")
        wd14 = WD14Tagger()
        print(f"WD14 active provider: {wd14.provider}")

    siglip: SigLIP2Embedder | None = None
    if need_sig_any:
        report("models", 0, len(ccc_files), "Loading SigLIP2 embedder for new/changed files...")
        print("Loading SigLIP2 Vision Embedder...")
        siglip = SigLIP2Embedder()
        print(f"SigLIP2 active provider: {siglip.provider}")

    report("indexing", 0, len(ccc_files), "Loading or updating SigLIP2 reference index...")
    ref_index = PicturesReferenceIndex.build_or_load(
        pictures_dir=pictures_dir,
        taxonomy=taxonomy,
        embedder=siglip,
        max_ref_per_folder=max_ref_per_folder,
        cache_dir=CACHE_DIR,
    )
    print(f"Library SigLIP2 reference index ready: {ref_index.embeddings.shape[0]} reference vectors.")

    ccc_siglip_records: list[dict[str, Any]] = []
    ccc_siglip_vecs: list[np.ndarray] = []
    ccc_siglip_map: dict[str, np.ndarray] = {}
    for cache_k, (sz, mt, vec) in siglip_cache.items():
        ccc_siglip_records.append({"rel_path": cache_k, "size": sz, "mtime_ns": mt})
        ccc_siglip_vecs.append(vec)
        ccc_siglip_map[cache_k] = vec

    items: list[PlanItem] = []
    new_wd14_since_save = 0
    new_sig_since_save = 0
    analyzed_count = 0
    reused_count = 0
    total_files = len(file_meta)

    for idx_file, (p, rel, full_key, st, thumb_rel_new, thumb_abs_new, thumb_abs_old) in enumerate(
        tqdm(file_meta, desc=f"Analyzing {ccc_dir.name}", unit="file"), start=1
    ):
        if thumb_abs_old.exists() and not thumb_abs_new.exists():
            thumb_abs = thumb_abs_old
            thumb_rel = f"thumbs/{thumb_abs_old.name}"
        else:
            thumb_abs = thumb_abs_new
            thumb_rel = thumb_rel_new

        if idx_file == 1 or idx_file % 10 == 0 or idx_file == total_files:
            report("analyzing", idx_file, total_files, f"Processing {idx_file}/{total_files}: {p.name}")

        is_dup = rel in dup_info["in_pictures"] or rel in dup_info["in_ccc"]
        if is_dup:
            ensure_thumbnail(p, thumb_abs)
            items.append(
                classify_item(
                    rel_path=rel,
                    file_size=st.st_size,
                    thumb_rel=thumb_rel if thumb_abs.exists() else "",
                    dup_info=dup_info,
                    wd14_res=None,
                    siglip_top=[],
                    siglip_margin=0.0,
                    taxonomy=taxonomy,
                )
            )
            reused_count += 1
            continue

        cached_wd = wd14_cache.get(full_key) or (wd14_cache.get(rel) if allow_rel_fallback else None)
        need_wd = force_full or not (
            cached_wd and cached_wd.get("size") == st.st_size and cached_wd.get("mtime_ns") == st.st_mtime_ns
        )

        sig_lookup_key = full_key if (full_key in siglip_cache or not allow_rel_fallback) else rel
        cached_sig = siglip_cache.get(sig_lookup_key)
        need_sig = force_full or not (
            cached_sig and cached_sig[0] == st.st_size and cached_sig[1] == st.st_mtime_ns
        )

        frames = None
        if need_wd or need_sig or not thumb_abs.exists():
            frames = load_frames(p, max_video_frames=5, max_gif_frames=3)
            if frames:
                ensure_thumbnail(p, thumb_abs, first_frame=frames[0])

        if need_wd:
            assert wd14 is not None
            res = wd14.predict_frames(frames or [])
            wd14_cache[full_key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "result": res}
            wd_res = res
            new_wd14_since_save += 1
            if new_wd14_since_save >= 100:
                save_wd14_cache(wd14_cache)
                new_wd14_since_save = 0
        else:
            wd_res = cached_wd["result"]  # type: ignore[index]

        if need_sig:
            assert siglip is not None
            vec = siglip.embed_frames_single(frames or [])
            if vec is not None:
                ccc_siglip_map[full_key] = vec
                sig_lookup_key = full_key
                updated = False
                for idx, rec in enumerate(ccc_siglip_records):
                    if rec["rel_path"] == full_key:
                        ccc_siglip_records[idx] = {"rel_path": full_key, "size": st.st_size, "mtime_ns": st.st_mtime_ns}
                        ccc_siglip_vecs[idx] = vec
                        updated = True
                        break
                if not updated:
                    ccc_siglip_records.append({"rel_path": full_key, "size": st.st_size, "mtime_ns": st.st_mtime_ns})
                    ccc_siglip_vecs.append(vec)
                new_sig_since_save += 1
                if new_sig_since_save >= 100:
                    save_ccc_siglip_cache(ccc_siglip_records, ccc_siglip_vecs)
                    new_sig_since_save = 0

        if need_wd or need_sig:
            analyzed_count += 1
        else:
            reused_count += 1

        sig_vec = ccc_siglip_map.get(sig_lookup_key)
        sig_top, sig_margin = ref_index.query(sig_vec, top_k=5)

        items.append(
            classify_item(
                rel_path=rel,
                file_size=st.st_size,
                thumb_rel=thumb_rel if thumb_abs.exists() else "",
                dup_info=dup_info,
                wd14_res=wd_res,
                siglip_top=sig_top,
                siglip_margin=sig_margin,
                taxonomy=taxonomy,
            )
        )

    if new_wd14_since_save > 0:
        save_wd14_cache(wd14_cache)
    if new_sig_since_save > 0:
        save_ccc_siglip_cache(ccc_siglip_records, ccc_siglip_vecs)

    report("saving", total_files, total_files, "Saving plan and generating gallery...")
    payload = save_plan_json(
        items=items,
        taxonomy=taxonomy,
        output_path=plan_path,
        metadata={
            "pictures_dir": str(pictures_dir),
            "ccc_dir": str(ccc_dir),
            "wd14_provider": wd14.provider if wd14 else prev_meta.get("wd14_provider", "Cached"),
            "siglip_provider": siglip.provider if siglip else prev_meta.get("siglip_provider", "Cached"),
            "ref_vectors": int(ref_index.embeddings.shape[0]),
            "max_ref_per_folder": max_ref_per_folder,
        },
    )
    generate_review_html(payload, html_path)
    done_msg = f"Scan complete: {analyzed_count} new/changed analyzed, {reused_count} reused from cache."
    report("done", total_files, total_files, done_msg)

    counts = payload["summary"]["counts"]
    print("\n=== DRY-RUN SCAN COMPLETE (NO FILES MOVED) ===")
    print(f"  {done_msg}")
    for k, v in counts.items():
        print(f"  {k:<28}: {v}")
    print(f"Proposed new folders ({len(payload['summary']['proposed_new_folders'])}): {payload['summary']['proposed_new_folders']}")
    print(f"Plan JSON : {plan_path}")
    print(f"Review UI : {html_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Character identifier and media organizer")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Analyze source folder and generate dry-run plan + HTML review gallery")
    p_scan.add_argument("--pictures", type=Path, default=PICTURES_DIR)
    p_scan.add_argument("--ccc", type=Path, default=CCC_DIR)
    p_scan.add_argument("--max-ref-per-folder", type=int, default=MAX_REF_PER_FOLDER)
    p_scan.add_argument("--limit", type=int, default=None, help="Limit source files for smoke testing")
    p_scan.add_argument("--force-full", action="store_true", help="Re-run AI inference on all files ignoring cache")

    p_apply = sub.add_parser("apply", help="Dry-run or execute approved moves from plan.json")
    p_apply.add_argument("--plan", type=Path, default=OUTPUT_DIR / "plan.json")
    p_apply.add_argument("--pictures", type=Path, default=PICTURES_DIR)
    p_apply.add_argument("--ccc", type=Path, default=CCC_DIR)
    p_apply.add_argument("--execute", action="store_true", help="Actually move files (default is dry-run)")

    p_undo = sub.add_parser("undo", help="Reverse moves from an undo_*.json log")
    p_undo.add_argument("--log", type=Path, required=True)
    p_undo.add_argument("--execute", action="store_true", help="Actually move files back (default is dry-run)")

    p_serve = sub.add_parser("serve", help="Start the local companion web app server")
    p_serve.add_argument("--host", type=str, default=DEFAULT_HOST)
    p_serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_serve.add_argument("--pictures", type=Path, default=PICTURES_DIR)
    p_serve.add_argument("--ccc", type=Path, default=CCC_DIR)
    p_serve.add_argument("--open", action="store_true", dest="open_browser", help="Open browser automatically")

    args = parser.parse_args()
    if args.command == "scan":
        run_scan(args.pictures, args.ccc, args.max_ref_per_folder, args.limit, force_full=args.force_full)
    elif args.command == "apply":
        apply_plan(args.plan, ccc_dir=args.ccc, pictures_dir=args.pictures, execute=args.execute)
    elif args.command == "undo":
        undo_moves(args.log, execute=args.execute)
    elif args.command == "serve":
        from .server import run_server

        run_server(
            pictures_dir=args.pictures,
            ccc_dir=args.ccc,
            host=args.host,
            port=args.port,
            open_browser=args.open_browser,
        )


if __name__ == "__main__":
    main()
