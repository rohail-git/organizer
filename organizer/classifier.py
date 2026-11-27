"""Classification fusion (dedup + filename + WD14 + SigLIP2) and review gallery generator."""

from __future__ import annotations

import html
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import (
    SIGLIP_AUTO_MARGIN,
    SIGLIP_AUTO_THRESHOLD,
    SIGLIP_REVIEW_THRESHOLD,
    VIDEO_EXTS,
    WD14_AUTO_THRESHOLD,
    WD14_REVIEW_THRESHOLD,
    WD14_SUBJECT_THRESHOLD,
)
from .taxonomy import FolderTaxonomy

BUCKET_ORDER = [
    "auto_existing",
    "propose_new_folder",
    "review_needed",
    "unidentified",
    "duplicate_in_pictures",
    "duplicate_in_ccc",
]

EXCLUDED_CHAR_TAGS = {
    "link",
    "spider-man",
    "leon_s._kennedy",
    "chris_redfield",
    "dante_(devil_may_cry)",
    "denji_(chainsaw_man)",
    "midoriya_izuku",
    "son_gohan",
    "son_goku",
    "piccolo",
    "kurosaki_ichigo",
    "caelus_(honkai:_star_rail)",
    "sensei_(blue_archive)",
    "producer_(idolmaster)",
    "godzilla",
    "zero_(mega_man)",
    "warrior_of_light_(ff14)",
    "slime_(dragon_quest)",
    "crewmate_(among_us)",
    "klein_moretti",
    "ryu_(street_fighter)",
    "batman",
    "superman",
    "peter_parker",
    "naruto_uzumaki",
    "uzumaki_naruto",
}


def _is_excluded_tag(tag: str | None) -> bool:
    if not tag:
        return False
    low = tag.lower()
    return (
        low in EXCLUDED_CHAR_TAGS
        or "_(male)" in low
        or low.startswith("male_")
    )


@dataclass
class PlanItem:
    rel_path: str
    file_size: int
    is_video: bool
    thumb_rel: str
    bucket: str
    action: str
    approved: bool
    target_folder: str
    is_new_folder: bool
    confidence: float
    reason: str
    subject_score: float
    wd14_characters: list[list[Any]]
    wd14_general: list[list[Any]]
    siglip_top3: list[dict[str, Any]]
    siglip_margin: float
    filename_hint: str | None
    duplicate_of: str | None


def classify_item(
    rel_path: str,
    file_size: int,
    thumb_rel: str,
    dup_info: dict[str, dict[str, str]],
    wd14_res: dict[str, Any] | None,
    siglip_top: list[dict[str, Any]],
    siglip_margin: float,
    taxonomy: FolderTaxonomy,
) -> PlanItem:
    """Fuse duplicate status, filename hints, WD14 predictions, and SigLIP2 similarity into a PlanItem."""
    is_video = Path(rel_path).suffix.lower() in VIDEO_EXTS

    if rel_path in dup_info["in_pictures"]:
        return PlanItem(
            rel_path=rel_path,
            file_size=file_size,
            is_video=is_video,
            thumb_rel=thumb_rel,
            bucket="duplicate_in_pictures",
            action="skip_duplicate",
            approved=False,
            target_folder="",
            is_new_folder=False,
            confidence=1.0,
            reason=f"Exact SHA-256 match already in Library: {dup_info['in_pictures'][rel_path]}",
            subject_score=0.0,
            wd14_characters=[],
            wd14_general=[],
            siglip_top3=[],
            siglip_margin=0.0,
            filename_hint=None,
            duplicate_of=dup_info["in_pictures"][rel_path],
        )

    if rel_path in dup_info["in_ccc"]:
        return PlanItem(
            rel_path=rel_path,
            file_size=file_size,
            is_video=is_video,
            thumb_rel=thumb_rel,
            bucket="duplicate_in_ccc",
            action="skip_duplicate",
            approved=False,
            target_folder="",
            is_new_folder=False,
            confidence=1.0,
            reason=f"Exact SHA-256 duplicate of {dup_info['in_ccc'][rel_path]} in source folder",
            subject_score=0.0,
            wd14_characters=[],
            wd14_general=[],
            siglip_top3=[],
            siglip_margin=0.0,
            filename_hint=None,
            duplicate_of=dup_info["in_ccc"][rel_path],
        )

    wd = wd14_res or {}
    subject_score = float(
        wd.get("subject_score")
        if "subject_score" in wd
        else max(float(wd.get("single_girl_score", 0.0)), float(wd.get("multi_girl_score", 0.0)))
    )
    male_score = float(wd.get("male_score", 0.0))
    no_humans = float(wd.get("no_humans_score", 0.0))
    wd_chars: list[list[Any]] = wd.get("characters", [])
    wd_gen: list[list[Any]] = wd.get("general", [])

    hint_folder, hint_score, hint_reason = taxonomy.match_filename_hint(Path(rel_path).name)
    file_franchise = taxonomy.detect_filename_franchise(Path(rel_path).name)

    top_char_tag = wd_chars[0][0] if wd_chars else None
    top_char_score = float(wd_chars[0][1]) if wd_chars else 0.0
    top_char_folder = taxonomy.match_danbooru_tag(top_char_tag) if top_char_tag else None

    # If the filename explicitly names a multi-character franchise (e.g. Even the Student Council Has Its Holes),
    # reject WD14 character tags from unrelated franchises and prefer SigLIP2 candidates from that franchise.
    if file_franchise:
        if top_char_folder and file_franchise not in top_char_folder.lower().replace("'", " "):
            top_char_tag = None
            top_char_score = 0.0
            top_char_folder = None
        elif top_char_folder is None:
            top_char_tag = None
            top_char_score = 0.0
        fran_sig = [x for x in siglip_top if file_franchise in x["folder"].lower().replace("'", " ")]
        if fran_sig:
            siglip_top = fran_sig
            siglip_margin = (
                round(fran_sig[0]["score"] - fran_sig[1]["score"], 4)
                if len(fran_sig) >= 2
                else fran_sig[0]["score"]
            )

    # Detect multi-character crossover conflict (>= 2 distinct character tags >= 0.45 mapping to different folders)
    strong_mapped_folders: set[str] = set()
    strong_unmapped_tags: list[str] = []
    for tag, sc in wd_chars:
        if float(sc) >= 0.45:
            mf = taxonomy.match_danbooru_tag(tag)
            if mf:
                strong_mapped_folders.add(mf)
            else:
                strong_unmapped_tags.append(tag)
    multi_char_conflict = (
        len(strong_mapped_folders) >= 2
        or len(strong_unmapped_tags) >= 2
        or (len(strong_mapped_folders) >= 1 and len(strong_unmapped_tags) >= 1 and top_char_score >= 0.45)
    )

    sig1_folder = siglip_top[0]["folder"] if siglip_top else None
    sig1_score = float(siglip_top[0]["score"]) if siglip_top else 0.0
    sig_top3_folders = {x["folder"]: float(x["score"]) for x in siglip_top[:3]}

    subject_present = subject_score >= WD14_SUBJECT_THRESHOLD
    real_photo_fallback = (
        no_humans < 0.50
        and male_score < 0.60
        and sig1_score >= SIGLIP_AUTO_THRESHOLD
        and siglip_margin >= SIGLIP_AUTO_MARGIN
    )

    def make_item(
        bucket: str,
        action: str,
        approved: bool,
        target: str,
        is_new: bool,
        conf: float,
        reason: str,
    ) -> PlanItem:
        return PlanItem(
            rel_path=rel_path,
            file_size=file_size,
            is_video=is_video,
            thumb_rel=thumb_rel,
            bucket=bucket,
            action=action,
            approved=approved,
            target_folder=target,
            is_new_folder=is_new,
            confidence=round(conf, 4),
            reason=reason,
            subject_score=round(subject_score, 4),
            wd14_characters=wd_chars,
            wd14_general=wd_gen,
            siglip_top3=siglip_top[:3],
            siglip_margin=siglip_margin,
            filename_hint=hint_folder,
            duplicate_of=None,
        )

    # Guard: multi-character crossover goes to review
    if (subject_present or subject_score >= 0.25) and multi_char_conflict:
        guess = top_char_folder or hint_folder or sig1_folder or ""
        return make_item(
            "review_needed",
            "review",
            False,
            guess,
            False,
            max(top_char_score, sig1_score),
            f"Multiple strong characters detected ({', '.join(f'{t}:{s:.2f}' for t, s in wd_chars[:3])})",
        )

    # 1. Auto-match to existing folder
    if subject_present or real_photo_fallback:
        # Criterion 1: WD14 top character >= 0.65 maps to existing folder
        if top_char_folder and top_char_score >= WD14_AUTO_THRESHOLD:
            return make_item(
                "auto_existing",
                "move",
                True,
                top_char_folder,
                False,
                top_char_score,
                f"WD14 '{top_char_tag}' ({top_char_score:.2f}) -> existing '{top_char_folder}'",
            )

        # Criterion 2: WD14 >= 0.40 agrees with SigLIP top-3 (>= 0.68) or filename hint
        if top_char_folder and top_char_score >= 0.40:
            sig_match = sig_top3_folders.get(top_char_folder, 0.0)
            if sig_match >= 0.68:
                return make_item(
                    "auto_existing",
                    "move",
                    True,
                    top_char_folder,
                    False,
                    0.5 * top_char_score + 0.5 * sig_match,
                    f"WD14 '{top_char_tag}' ({top_char_score:.2f}) + SigLIP ({sig_match:.2f}) agree",
                )
            if hint_folder == top_char_folder:
                return make_item(
                    "auto_existing",
                    "move",
                    True,
                    top_char_folder,
                    False,
                    max(top_char_score, hint_score),
                    f"WD14 '{top_char_tag}' ({top_char_score:.2f}) + filename hint agree",
                )

        # Criterion 3: Strong filename hint (>= 0.85) without WD14 predicting a different strong character
        if hint_folder and hint_score >= 0.85:
            wd_conflicts = top_char_score >= 0.60 and (
                (top_char_folder is not None and top_char_folder != hint_folder) or top_char_folder is None
            )
            if not wd_conflicts:
                return make_item(
                    "auto_existing",
                    "move",
                    True,
                    hint_folder,
                    False,
                    hint_score,
                    f"Filename hint ({hint_reason}) -> '{hint_folder}'",
                )

        # Criterion 4: Strong SigLIP2 match (>= 0.82, margin >= 0.06) without conflicting WD14
        if sig1_folder and sig1_score >= SIGLIP_AUTO_THRESHOLD and siglip_margin >= SIGLIP_AUTO_MARGIN:
            wd_conflicts = top_char_score >= 0.55 and (
                (top_char_folder is not None and top_char_folder != sig1_folder) or top_char_folder is None
            )
            if not wd_conflicts:
                return make_item(
                    "auto_existing",
                    "move",
                    True,
                    sig1_folder,
                    False,
                    sig1_score,
                    f"SigLIP2 match ({sig1_score:.2f}, margin {siglip_margin:.2f}) -> '{sig1_folder}'",
                )

    # 2. Propose new <Character> <Franchise> folder for strong unmapped character
    if (
        subject_present
        and top_char_tag
        and top_char_folder is None
        and top_char_score >= WD14_AUTO_THRESHOLD
        and not _is_excluded_tag(top_char_tag)
    ):
        proposed = taxonomy.propose_new_folder_name(top_char_tag)
        if proposed:
            existing_match = taxonomy.match_danbooru_tag(proposed)
            is_new = existing_match is None and proposed not in taxonomy.all_folders
            target = existing_match or proposed
            return make_item(
                "propose_new_folder" if is_new else "auto_existing",
                "move",
                True,
                target,
                is_new,
                top_char_score,
                f"WD14 '{top_char_tag}' ({top_char_score:.2f}) -> "
                + (f"new folder '{target}'" if is_new else f"existing '{target}'"),
            )

    # 3. Review needed: moderate subject evidence or filename/SigLIP hints
    if subject_score >= 0.25 or hint_folder is not None or (sig1_score >= SIGLIP_REVIEW_THRESHOLD and no_humans < 0.65):
        if top_char_score >= WD14_REVIEW_THRESHOLD and top_char_tag and not _is_excluded_tag(top_char_tag):
            if top_char_folder:
                guess = top_char_folder
                is_new = False
                conf = top_char_score
                reason = f"Moderate WD14 '{top_char_tag}' ({top_char_score:.2f})"
            else:
                guess = taxonomy.propose_new_folder_name(top_char_tag)
                is_new = guess not in taxonomy.all_folders
                conf = top_char_score
                reason = f"Moderate WD14 unmapped '{top_char_tag}' ({top_char_score:.2f})"
        elif hint_folder:
            guess = hint_folder
            is_new = False
            conf = hint_score
            reason = f"Filename hint ({hint_reason})"
        elif sig1_folder and sig1_score >= SIGLIP_REVIEW_THRESHOLD:
            guess = sig1_folder
            is_new = False
            conf = sig1_score
            reason = f"SigLIP2 candidate ({sig1_score:.2f}, margin {siglip_margin:.2f})"
        else:
            guess = sig1_folder or ""
            is_new = False
            conf = max(subject_score, sig1_score)
            reason = f"Subject detected (score={subject_score:.2f}) but character uncertain"

        return make_item("review_needed", "review", False, guess, is_new, conf, reason)

    # 4. Unidentified or excluded
    return make_item(
        "unidentified",
        "keep",
        False,
        "",
        False,
        max(no_humans, male_score, 1.0 - subject_score),
        f"Low subject score ({subject_score:.2f}, male={male_score:.2f}, no_humans={no_humans:.2f})",
    )


def save_plan_json(
    items: list[PlanItem],
    taxonomy: FolderTaxonomy,
    output_path: Path,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Sort plan items cleanly and write `output/plan.json`."""
    bucket_rank = {b: i for i, b in enumerate(BUCKET_ORDER)}
    sorted_items = sorted(items, key=lambda it: (bucket_rank.get(it.bucket, 99), -it.confidence, it.rel_path.lower()))

    counts: dict[str, int] = {b: 0 for b in BUCKET_ORDER}
    new_folders: set[str] = set()
    for it in sorted_items:
        counts[it.bucket] = counts.get(it.bucket, 0) + 1
        if it.is_new_folder and it.target_folder:
            new_folders.add(it.target_folder)

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "metadata": metadata,
        "summary": {
            "total_files": len(sorted_items),
            "counts": counts,
            "proposed_new_folders": sorted(new_folders),
        },
        "existing_folders": taxonomy.all_folders,
        "items": [asdict(it) for it in sorted_items],
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    return payload


def generate_review_html(plan_payload: dict[str, Any], html_path: Path) -> None:
    """Write a self-contained dark-mode HTML review gallery to `output/review.html`."""
    counts = plan_payload["summary"]["counts"]
    meta = plan_payload["metadata"]
    existing_folders = plan_payload["existing_folders"]
    plan_json_embedded = json.dumps(plan_payload)
    # Escape </script> inside embedded JSON safely
    plan_json_embedded = plan_json_embedded.replace("</", "<\\/")

    datalist_opts = "\n".join(
        f'<option value="{html.escape(name)}"></option>' for name in existing_folders
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Character Sort Review</title>
<style>
  :root {{
    --bg: #0f1117;
    --card: #181c26;
    --border: #2a3040;
    --text: #e6e9ef;
    --muted: #9aa3b2;
    --accent: #6366f1;
    --green: #22c55e;
    --amber: #f59e0b;
    --red: #ef4444;
    --cyan: #06b6d4;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--text); }}
  header {{ position: sticky; top: 0; z-index: 20; background: rgba(15,17,23,0.95); backdrop-filter: blur(8px); border-bottom: 1px solid var(--border); padding: 14px 20px; }}
  .title-row {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }}
  h1 {{ margin: 0; font-size: 18px; font-weight: 650; }}
  .meta {{ font-size: 12px; color: var(--muted); }}
  .kpis {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 6px 10px; font-size: 12px; }}
  .kpi b {{ font-size: 14px; margin-right: 4px; }}
  .controls {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; }}
  .tab {{ background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 6px 12px; cursor: pointer; font-size: 13px; }}
  .tab.active {{ background: var(--accent); border-color: var(--accent); color: #fff; font-weight: 600; }}
  input[type="search"] {{ background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 7px 10px; font-size: 13px; min-width: 240px; }}
  .btn {{ background: #262c3a; color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 7px 12px; cursor: pointer; font-size: 13px; }}
  .btn.primary {{ background: var(--green); color: #08130c; border-color: var(--green); font-weight: 650; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 14px; padding: 18px 20px 60px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; display: flex; flex-direction: column; }}
  .card.approved {{ border-color: rgba(34,197,94,0.55); }}
  .thumb-wrap {{ position: relative; background: #0a0c10; height: 220px; display: flex; align-items: center; justify-content: center; overflow: hidden; }}
  .thumb-wrap img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
  .badge {{ position: absolute; top: 8px; left: 8px; font-size: 11px; font-weight: 700; padding: 2px 7px; border-radius: 5px; background: rgba(0,0,0,0.75); border: 1px solid var(--border); }}
  .badge.new {{ left: auto; right: 8px; background: var(--cyan); color: #041b20; border-color: var(--cyan); }}
  .badge.vid {{ top: auto; bottom: 8px; left: 8px; background: var(--amber); color: #1b1102; border-color: var(--amber); }}
  .body {{ padding: 11px 12px; font-size: 12px; display: flex; flex-direction: column; gap: 7px; flex: 1; }}
  .fname {{ font-weight: 600; word-break: break-all; color: #f1f5f9; }}
  .row {{ color: var(--muted); line-height: 1.4; }}
  .row b {{ color: var(--text); font-weight: 600; }}
  .target-row {{ display: flex; align-items: center; gap: 8px; margin-top: auto; padding-top: 6px; border-top: 1px solid var(--border); }}
  .target-input {{ flex: 1; background: #10131a; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 8px; font-size: 12px; }}
  label.chk {{ display: flex; align-items: center; gap: 5px; font-weight: 600; cursor: pointer; user-select: none; }}
</style>
</head>
<body>
<header>
  <div class="title-row">
    <div>
      <h1>Character Sort Review</h1>
      <div class="meta">WD14: {html.escape(str(meta.get('wd14_provider', '?')))} | SigLIP2: {html.escape(str(meta.get('siglip_provider', '?')))} | Total: {plan_payload['summary']['total_files']} files</div>
    </div>
    <button class="btn primary" id="downloadBtn">Download Approved Plan JSON</button>
  </div>
  <div class="kpis">
    <div class="kpi"><b>{counts.get('auto_existing', 0)}</b>Auto Existing</div>
    <div class="kpi"><b>{counts.get('propose_new_folder', 0)}</b>New Folders ({len(plan_payload['summary']['proposed_new_folders'])})</div>
    <div class="kpi"><b>{counts.get('review_needed', 0)}</b>Review Needed</div>
    <div class="kpi"><b>{counts.get('unidentified', 0)}</b>Unidentified / Keep</div>
    <div class="kpi"><b>{counts.get('duplicate_in_pictures', 0) + counts.get('duplicate_in_ccc', 0)}</b>Duplicates</div>
    <div class="kpi"><b id="approvedCount">0</b>Approved to Move</div>
  </div>
  <div class="controls">
    <button class="tab active" data-bucket="all">All</button>
    <button class="tab" data-bucket="auto_existing">Auto Existing ({counts.get('auto_existing', 0)})</button>
    <button class="tab" data-bucket="propose_new_folder">New Folders ({counts.get('propose_new_folder', 0)})</button>
    <button class="tab" data-bucket="review_needed">Review Needed ({counts.get('review_needed', 0)})</button>
    <button class="tab" data-bucket="unidentified">Keep / Unidentified ({counts.get('unidentified', 0)})</button>
    <button class="tab" data-bucket="duplicates">Duplicates ({counts.get('duplicate_in_pictures', 0) + counts.get('duplicate_in_ccc', 0)})</button>
    <input type="search" id="searchBox" placeholder="Filter by filename, character, folder..." />
    <button class="btn" id="selectAllBtn">Select All in Tab</button>
    <button class="btn" id="deselectAllBtn">Deselect All in Tab</button>
  </div>
</header>
<datalist id="existing-folders">
{datalist_opts}
</datalist>
<main class="grid" id="grid"></main>
<script>
const PLAN = {plan_json_embedded};
const existingSet = new Set(PLAN.existing_folders || []);
let activeBucket = 'all';
let searchText = '';

function matchesBucket(item) {{
  if (activeBucket === 'all') return true;
  if (activeBucket === 'duplicates') return item.bucket === 'duplicate_in_pictures' || item.bucket === 'duplicate_in_ccc';
  return item.bucket === activeBucket;
}}

function matchesSearch(item) {{
  if (!searchText) return true;
  const q = searchText.toLowerCase();
  const hay = [
    item.rel_path,
    item.target_folder,
    item.reason,
    ...(item.wd14_characters || []).map(x => x[0]),
    ...(item.siglip_top3 || []).map(x => x.folder),
  ].join(' ').toLowerCase();
  return hay.includes(q);
}}

function visibleItems() {{
  return PLAN.items.filter(it => matchesBucket(it) && matchesSearch(it));
}}

function updateApprovedCount() {{
  const n = PLAN.items.filter(it => it.approved && it.target_folder.trim() !== '').length;
  document.getElementById('approvedCount').textContent = n;
}}

function esc(s) {{
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}}

function render() {{
  const grid = document.getElementById('grid');
  const items = visibleItems();
  grid.innerHTML = '';
  const frag = document.createDocumentFragment();
  for (const it of items) {{
    const card = document.createElement('div');
    card.className = 'card' + (it.approved ? ' approved' : '');
    const wdText = (it.wd14_characters || []).slice(0, 3).map(x => `${{x[0]}} (${{Number(x[1]).toFixed(2)}})`).join(', ') || 'none';
    const sigText = (it.siglip_top3 || []).slice(0, 3).map(x => `${{x.folder}} (${{Number(x.score).toFixed(2)}})`).join(', ') || 'none';
    const sizeKB = (it.file_size / 1024).toFixed(1);
    const isNew = it.target_folder.trim() !== '' && !existingSet.has(it.target_folder.trim());
    card.innerHTML = `
      <div class="thumb-wrap">
        ${{it.thumb_rel ? `<img loading="lazy" src="${{esc(it.thumb_rel)}}" alt="">` : '<div class="meta">No preview</div>'}}
        <span class="badge">${{esc(it.bucket)}}</span>
        ${{isNew ? '<span class="badge new">NEW FOLDER</span>' : ''}}
        ${{it.is_video ? '<span class="badge vid">VIDEO</span>' : ''}}
      </div>
      <div class="body">
        <div class="fname">${{esc(it.rel_path)}} <span class="meta">(${{sizeKB}} KB)</span></div>
        <div class="row"><b>Reason:</b> ${{esc(it.reason)}}</div>
        <div class="row"><b>WD14 (score=${{Number(it.subject_score || 0).toFixed(2)}}):</b> ${{esc(wdText)}}</div>
        <div class="row"><b>SigLIP2:</b> ${{esc(sigText)}}</div>
        ${{it.filename_hint ? `<div class="row"><b>Filename Hint:</b> ${{esc(it.filename_hint)}}</div>` : ''}}
        <div class="target-row">
          <input class="target-input" list="existing-folders" value="${{esc(it.target_folder)}}" placeholder="Target folder in Pictures" />
          <label class="chk"><input type="checkbox" ${{it.approved ? 'checked' : ''}} />Approve</label>
        </div>
      </div>
    `;
    const input = card.querySelector('.target-input');
    const chk = card.querySelector('input[type="checkbox"]');
    input.addEventListener('input', () => {{
      it.target_folder = input.value;
      it.is_new_folder = input.value.trim() !== '' && !existingSet.has(input.value.trim());
      if (it.target_folder.trim() !== '' && it.action === 'review') it.action = 'move';
      updateApprovedCount();
    }});
    chk.addEventListener('change', () => {{
      it.approved = chk.checked;
      it.action = chk.checked ? 'move' : (it.bucket.startsWith('duplicate') ? 'skip_duplicate' : 'keep');
      card.classList.toggle('approved', it.approved);
      updateApprovedCount();
    }});
    frag.appendChild(card);
  }}
  grid.appendChild(frag);
  updateApprovedCount();
}}

document.querySelectorAll('.tab').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    activeBucket = btn.dataset.bucket;
    render();
  }});
}});

document.getElementById('searchBox').addEventListener('input', (e) => {{
  searchText = e.target.value.trim();
  render();
}});

document.getElementById('selectAllBtn').addEventListener('click', () => {{
  for (const it of visibleItems()) {{
    if (it.target_folder.trim() !== '') {{
      it.approved = true;
      it.action = 'move';
    }}
  }}
  render();
}});

document.getElementById('deselectAllBtn').addEventListener('click', () => {{
  for (const it of visibleItems()) {{
    it.approved = false;
    it.action = it.bucket.startsWith('duplicate') ? 'skip_duplicate' : 'keep';
  }}
  render();
}});

document.getElementById('downloadBtn').addEventListener('click', () => {{
  const blob = new Blob([JSON.stringify(PLAN, null, 2)], {{ type: 'application/json' }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'plan_reviewed.json';
  a.click();
  URL.revokeObjectURL(url);
}});

render();
</script>
</body>
</html>
"""
    html_path.parent.mkdir(parents=True, exist_ok=True)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_doc)
