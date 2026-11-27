# Character Sort App (`organizer`)

A 100% local, privacy-first AI media organizer that identifies female characters in unsorted image/video folders using **WD14 (EVA02-Large v3)** and **SigLIP2** visual reference matching, then gives you an interactive web app with per-card folder suggestions, custom folder creation, one-click **Move**, and instant **Undo**.

- **GitHub Repository:** https://github.com/rohailshah/organizer
- **Live Web App (Vercel):** https://organizer-brown-kappa.vercel.app

---

## Features

- **Dual Local AI Classification (ONNX DirectML / CPU):**
  - **WD14 Tagger (`SmilingWolf/wd-eva02-large-tagger-v3`):** Detects female characters, multi-character crossovers, and Danbooru character tags with confidence scores.
  - **SigLIP2 Reference Index (`onnx-community/siglip2-base-patch16-384-ONNX`):** Embeds sampled reference images from your existing `<Character> <Franchise>` folders to match Western comics, live-action, and brand-new characters.
  - **Filename & Franchise Hints:** Parses descriptive titles/tags while avoiding false collapses across multi-character franchises.
  - **Exact SHA-256 Deduplication:** Detects files already present in your destination library as well as internal duplicates.
  - **Video & GIF Support:** Samples frames via PyAV (`av`) without requiring a separate system `ffmpeg` install.
- **Interactive Web App (`web/` + `organizer serve`):**
  - **Suggestion Chips + Custom Folder Autocomplete:** Pre-fills the best suggested folder, lets you click alternate candidates, or type any existing/new folder name.
  - **Live Move & Card Removal:** Clicking **Move** (or pressing `Enter`) moves the file on disk immediately, removes the card from the UI, updates all bucket counts, and shows a toast with a one-click **Undo** button.
  - **Batch Move, Skip & Lightbox Preview:** Click any thumbnail to inspect full-resolution images or play `.mp4`/`.webm` videos inline.
  - **Vercel + Local Companion Architecture:** Open the app directly at `http://127.0.0.1:8765` or from the hosted **Vercel** frontend, which talks directly to your local companion server (`http://127.0.0.1:8765`) with CORS & Private Network Access headers. No personal images, thumbnails, or folder names are ever uploaded to the cloud.

---

## Quick Start

### 1. Install Dependencies (`uv` + Python 3.12)

```powershell
uv sync --python 3.12
```

### 2. Run an AI Scan (Dry-Run — Moves Zero Files)

Set your folders via CLI flags or environment variables (`ORGANIZER_PICTURES_DIR`, `ORGANIZER_CCC_DIR`):

```powershell
uv run python -m organizer.cli scan --pictures "C:\Backups\Pictures" --ccc "C:\Backups\Downloads\CCC"
```

This caches embeddings in `cache/` and generates `output/plan.json` + thumbnails in `output/thumbs/`.

### 3. Launch the Interactive Companion App

```powershell
uv run python -m organizer.cli serve --open
```

This starts the local companion server at `http://127.0.0.1:8765` and opens the app in your browser. You can also open the hosted Vercel app in your browser—it will automatically connect to `http://127.0.0.1:8765` while running locally (or let you explore with in-memory **Demo Data** when offline).

---

## CLI Reference

| Command | Description |
| --- | --- |
| `uv run python -m organizer.cli scan` | Run dedup, WD14, SigLIP2 reference indexing, and build `output/plan.json` (dry-run). |
| `uv run python -m organizer.cli serve [--open]` | Start the local HTTP companion server on `127.0.0.1:8765` for live Move & Undo. |
| `uv run python -m organizer.cli apply --plan output/plan.json [--execute]` | CLI batch apply (`--execute` actually moves files and writes an undo log). |
| `uv run python -m organizer.cli undo --log output/undo_<ts>.json [--execute]` | Reverse a CLI batch apply run. |

---

## Deploying Changes (GitHub + Vercel)

Use the helper script to verify no personal `cache/` or `output/` files are tracked, push to GitHub, and deploy the `web/` frontend to Vercel production:

```powershell
.\scripts\deploy.ps1 -CommitMessage "Update organizer web app"
```

---

## Project Structure

```text
organizer/
  organizer/
    config.py       # Paths, thresholds, env overrides, DirectML/CPU session helper
    media.py        # Image, animated GIF, and PyAV video frame extraction + thumbnails
    dedup.py        # SHA-256 deduplication across intake and destination folders
    taxonomy.py     # Folder taxonomy, Danbooru alias mapping, filename hints
    wd14.py         # WD14 EVA02-Large ONNX tagger
    siglip.py       # SigLIP2 vision embedder and reference index
    classifier.py   # Multi-signal classification fusion and plan export
    applier.py      # Safe collision-aware file mover and CLI undo
    server.py       # Local HTTP companion API (/api/plan, /api/move, /api/undo, ...)
    cli.py          # CLI entrypoint (scan, serve, apply, undo)
  web/
    index.html      # Unified web app (served by both Vercel and `organizer serve`)
    styles.css      # Dark-mode responsive UI styles
    app.js          # Companion client, demo mode, live Move/Undo, lightbox
  tests/
    test_server.py  # Isolated temporary-directory integration tests for companion API
  scripts/
    deploy.ps1      # Safe GitHub push + Vercel production deploy script
  vercel.json       # Serves static `web/` directory on Vercel
```
