# Character Sort App (`organizer`)

A 100% local, privacy-first AI media organizer that identifies characters in unsorted image/video folders using **WD14 (EVA02-Large v3)** and **SigLIP2** visual reference matching, then gives you an interactive web app with per-card folder suggestions, custom folder creation, one-click **Move**, and instant **Undo**.

- **GitHub Repository:** https://github.com/rohailshah/organizer
- **Live Web App (Vercel):** https://organizer-brown-kappa.vercel.app

---

## Features

- **Dual Local AI Classification (ONNX DirectML / CPU):**
  - **WD14 Tagger (`SmilingWolf/wd-eva02-large-tagger-v3`):** Detects characters, multi-character crossovers, and Danbooru character tags with confidence scores.
  - **SigLIP2 Reference Index (`onnx-community/siglip2-base-patch16-384-ONNX`):** Embeds sampled reference images from your existing `<Character> <Franchise>` folders to match Western comics, live-action, and brand-new characters.
  - **Smart Incremental Rescan:** Checks for new, modified, or removed files before loading AI models—skipping model startup entirely when up-to-date and only running AI on changed files (unless **Force full rescan** is checked).
  - **Filename & Franchise Hints:** Parses descriptive titles/tags while avoiding false collapses across multi-character franchises.
  - **Exact SHA-256 Deduplication:** Detects files already present in your destination library as well as internal duplicates.
  - **Video & GIF Support:** Samples frames via PyAV (`av`) without requiring a separate system `ffmpeg` install.
- **Interactive 3-Column Late-Night Dark Mode Organizer (`web/` + `organizer serve`):**
  - **3-Column Organizer Cockpit (`Organizer` view, default):**
    - **Top Strip (`1. FOLDERS`):** Compact source/primary/secondary folder pills, **`Folders & Scan...`**, **`Pick Files to Move...`** (batch-select specific unsorted files to move into any Primary/Secondary/New subfolder), **`Undo`**, view toggle (**`Organizer`** | **`Albums`** | **`Grid`**), companion URL/reconnect controls, and live status feedback.
    - **Left Pane (`2. RANKED COLLECTIONS`):** Groups matches into ranked collections with `Rank by` modes (**Relevance + Amount**, **Amount (Count)**, **Existing / Popular**), bucket filter chips, live search, and a scrollable collection listbox.
    - **Center Pane (`PREVIEW`):** High-contrast `#0D1016` stage for crisp image inspection and inline `<video controls>` playback (click to expand lightbox), paired with a scrollable bottom thumbnail filmstrip.
    - **Right Pane (`3. ORGANIZE`):** Shows active item details, AI reason + WD14/SigLIP2 signals, suggestion chips, **`Approve & Move (Enter)`**, **Destination Library** toggle (**Primary** / **Secondary**), **`Flat Subfolder (Pick or Type)`** autocomplete with `NEW` badge, **`Create / Move Here`**, **`Move All in Collection`**, **`Move Elsewhere...`**, and **`Skip Image`**.
    - **Keyboard Shortcuts:** `Enter` moves the active item, `←` / `→` steps through the collection filmstrip, and `Ctrl+Z` undoes the last move.
  - **Albums & Grid Views:** Switch anytime to inspect 2×2 cover-collage albums or the flat card grid (sorted by Most Suggested, Confidence, Folder A–Z, or Filename A–Z).
  - **Dual Library Roots & `Folders & Scan...`:** Built-in directory browser lets you choose your Source folder, Primary Library, and an optional Secondary Library (`POST /api/config`), then save immediately or launch an incremental/full AI scan.
  - **Move Elsewhere & Undo:** Click **Move Elsewhere...** on off-topic items to browse and move them into any other folder on your PC (with recent destination shortcuts). Every move removes the item immediately and supports multi-step **Undo**.
  - **Vercel + Local Companion Architecture:** Open the app directly at `http://127.0.0.1:8765` or from the hosted **Vercel** frontend, which talks directly to your local companion server (`http://127.0.0.1:8765`) with CORS & Private Network Access headers. No personal images, thumbnails, or folder names are ever uploaded to the cloud.

---

## Using on Android

1. **Control & Sort Your PC Library from Android (same Wi-Fi or Tailscale):**
   - Start the companion server on your PC bound to your LAN interface:
     ```powershell
     uv run python -m organizer.cli serve --host 0.0.0.0 --port 8765
     ```
   - The terminal prints `LAN / Android URL : http://<PC-LAN-IP>:8765`.
   - Open `http://<PC-LAN-IP>:8765` in Android Chrome (using `http://` avoids HTTPS→HTTP Mixed Content blocking when connecting to a LAN IP from the `https://` Vercel URL; if using Tailscale HTTPS, the Vercel URL works directly too).
   - Tap Chrome's menu → **Add to Home screen** to install it as a standalone mobile PWA.
   - You can browse PC folders, trigger scans, preview thumbnails/videos, and tap **Move** or **Undo** right from your phone.
2. **Standalone Phone-Only Limitation:**
   - Mobile browsers cannot run 1.5 GB ONNX models in-tab or move files inside Android's local storage. To sort photos stored directly on your phone, sync/copy them to a folder on your PC first and select that folder in **Scan Folder...**.

---

## Quick Start

### One-Click Launch (Windows)

Double-click **`Start Character Sort App.bat`** in the repo folder — it installs dependencies if needed, starts the local companion server at `http://127.0.0.1:8765`, and opens the app in your browser automatically.

- To also connect from your Android phone on the same Wi-Fi, double-click **`Start Character Sort App (Android LAN).bat`** instead.
- To create a Desktop shortcut for one-click access anywhere, run:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\create_desktop_shortcut.ps1
  ```

### Manual CLI Setup

### 1. Install Dependencies (`uv` + Python 3.12)

```powershell
uv sync --python 3.12
```

### 2. Run an AI Scan (Dry-Run — Moves Zero Files)

Set your folders via CLI flags or environment variables (`ORGANIZER_LIBRARY_DIR`, `ORGANIZER_SOURCE_DIR`):

```powershell
uv run python -m organizer.cli scan --pictures "path\to\library" --ccc "path\to\unsorted"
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
| `uv run python -m organizer.cli serve [--host 0.0.0.0] [--open]` | Start the local HTTP companion server (`127.0.0.1:8765` by default; pass `--host 0.0.0.0` for Android LAN access). |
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
    server.py       # Local HTTP companion API (/api/plan, /api/browse, /api/scan, /api/move, /api/undo)
    cli.py          # CLI entrypoint (scan, serve, apply, undo)
  web/
    index.html      # Unified web app (served by both Vercel and `organizer serve`)
    styles.css      # Dark-mode & mobile-responsive UI styles
    app.js          # Companion client, folder picker, scan progress, live Move/Undo
    manifest.json   # Android PWA manifest
    icon.svg        # PWA app icon
  tests/
    test_server.py  # Isolated temporary-directory integration tests for companion API
  scripts/
    deploy.ps1                   # Safe GitHub push + Vercel production deploy script
    create_desktop_shortcut.ps1  # Optional helper to create a Desktop shortcut
  Start Character Sort App.bat   # One-click Windows launcher (starts server + opens browser)
  Start Character Sort App (Android LAN).bat  # One-click launcher bound to 0.0.0.0 for Android
  vercel.json                    # Serves static `web/` directory on Vercel
```
