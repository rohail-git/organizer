"""CLI entrypoint for scanning, applying, and undoing CCC -> Pictures sorting."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from typing import Any, Callable

import numpy as np
from tqdm import tqdm

from .applier import apply_plan, undo_moves
from .classifier import PlanItem, classify_item, generate_review_html, save_plan_json
from .config import (
    CACHE_DIR,
    CCC_DIR,
    DEFAULT_HOST,
    DEFAULT_PORT,
    MAX_REF_PER_FOLDER,
    MEDIA_EXTS,
    OUTPUT_DIR,
    PICTURES_DIR,
    THUMBS_DIR,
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


def run_scan(
    pictures_dir: Path,
    ccc_dir: Path,
    max_ref_per_folder: int,
    limit: int | None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    output_dir: Path = OUTPUT_DIR,
) -> None:
    def report(stage: str, current: int, total: int, message: str) -> None:
        if progress_cb is not None:
            progress_cb({"stage": stage, "current": current, "total": total, "message": message})

    thumbs_dir = output_dir / "thumbs"
    is_default_ccc = ccc_dir.resolve() == CCC_DIR.resolve()

    report("taxonomy", 0, 0, f"Scanning folders in {pictures_dir}...")
    print(f"Scanning taxonomy in {pictures_dir}...")
    taxonomy = FolderTaxonomy.from_pictures_dir(pictures_dir)
    print(
        f"Found {len(taxonomy.all_folders)} folders "
        f"({len(taxonomy.character_folders)} character folders indexed for SigLIP2)."
    )

    report("dedup", 0, 0, f"Checking duplicates between {ccc_dir.name} and {pictures_dir.name}...")
    print(f"Checking exact SHA-256 duplicates between {ccc_dir} and {pictures_dir}...")
    dup_info = find_duplicates(ccc_dir=ccc_dir, pictures_dir=pictures_dir)
    print(
        f"Duplicates: {len(dup_info['in_pictures'])} already in Pictures, "
        f"{len(dup_info['in_ccc'])} internal duplicates in {ccc_dir.name}."
    )

    ccc_files = sorted(
        (p for p in ccc_dir.rglob("*") if p.is_file() and p.suffix.lower() in MEDIA_EXTS),
        key=lambda p: str(p.relative_to(ccc_dir)).lower(),
    )
    if limit is not None and limit > 0:
        ccc_files = ccc_files[:limit]
        print(f"Smoke-test limit active: processing first {len(ccc_files)} files.")

    report("models", 0, len(ccc_files), "Loading WD14 & SigLIP2 models...")
    print("Loading WD14 Tagger...")
    wd14 = WD14Tagger()
    print(f"WD14 active provider: {wd14.provider}")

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
    print(f"Pictures SigLIP2 reference index ready: {ref_index.embeddings.shape[0]} reference vectors.")

    wd14_cache = load_wd14_cache()
    siglip_cache = load_ccc_siglip_cache()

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
    total_files = len(ccc_files)

    for idx_file, p in enumerate(tqdm(ccc_files, desc=f"Analyzing {ccc_dir.name}", unit="file"), start=1):
        rel = str(p.relative_to(ccc_dir))
        full_key = str(p.resolve())
        st = p.stat()
        thumb_seed = rel if is_default_ccc else full_key
        rel_hash = hashlib.md5(thumb_seed.encode("utf-8")).hexdigest()[:12]
        thumb_name = f"{rel_hash}_{p.stem[:32]}.jpg".replace(" ", "_")
        thumb_abs = thumbs_dir / thumb_name
        thumb_rel = f"thumbs/{thumb_name}"

        if idx_file == 1 or idx_file % 5 == 0 or idx_file == total_files:
            report("analyzing", idx_file, total_files, f"Analyzing {idx_file}/{total_files}: {p.name}")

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
            continue

        cached_wd = wd14_cache.get(full_key) or (wd14_cache.get(rel) if is_default_ccc else None)
        need_wd = not (cached_wd and cached_wd.get("size") == st.st_size and cached_wd.get("mtime_ns") == st.st_mtime_ns)

        sig_lookup_key = full_key if (full_key in siglip_cache or not is_default_ccc) else rel
        cached_sig = siglip_cache.get(sig_lookup_key)
        need_sig = not (cached_sig and cached_sig[0] == st.st_size and cached_sig[1] == st.st_mtime_ns)

        frames = None
        if need_wd or need_sig or not thumb_abs.exists():
            frames = load_frames(p, max_video_frames=5, max_gif_frames=3)
            if frames:
                ensure_thumbnail(p, thumb_abs, first_frame=frames[0])

        if need_wd:
            res = wd14.predict_frames(frames or [])
            wd14_cache[full_key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "result": res}
            wd_res = res
            new_wd14_since_save += 1
            if new_wd14_since_save >= 100:
                save_wd14_cache(wd14_cache)
                new_wd14_since_save = 0
        else:
            wd_res = cached_wd["result"]

        if need_sig:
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
    plan_path = output_dir / "plan.json"
    html_path = output_dir / "review.html"
    payload = save_plan_json(
        items=items,
        taxonomy=taxonomy,
        output_path=plan_path,
        metadata={
            "pictures_dir": str(pictures_dir),
            "ccc_dir": str(ccc_dir),
            "wd14_provider": wd14.provider,
            "siglip_provider": siglip.provider,
            "ref_vectors": int(ref_index.embeddings.shape[0]),
            "max_ref_per_folder": max_ref_per_folder,
        },
    )
    generate_review_html(payload, html_path)
    report("done", total_files, total_files, f"Scan complete ({total_files} files).")

    counts = payload["summary"]["counts"]
    print("\n=== DRY-RUN SCAN COMPLETE (NO FILES MOVED) ===")
    for k, v in counts.items():
        print(f"  {k:<28}: {v}")
    print(f"Proposed new folders ({len(payload['summary']['proposed_new_folders'])}): {payload['summary']['proposed_new_folders']}")
    print(f"Plan JSON : {plan_path}")
    print(f"Review UI : {html_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Female character identifier and organizer for CCC -> Pictures")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Analyze CCC and generate dry-run plan + HTML review gallery")
    p_scan.add_argument("--pictures", type=Path, default=PICTURES_DIR)
    p_scan.add_argument("--ccc", type=Path, default=CCC_DIR)
    p_scan.add_argument("--max-ref-per-folder", type=int, default=MAX_REF_PER_FOLDER)
    p_scan.add_argument("--limit", type=int, default=None, help="Limit CCC files for smoke testing")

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
        run_scan(args.pictures, args.ccc, args.max_ref_per_folder, args.limit)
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
