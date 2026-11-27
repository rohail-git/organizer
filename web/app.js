(() => {
  const PAGE_SIZE = 60;
  const DEFAULT_COMPANION = "http://127.0.0.1:8765";

  const isLocalOrigin =
    window.location.hostname === "127.0.0.1" ||
    window.location.hostname === "localhost" ||
    window.location.protocol === "http:";

  let apiBase = isLocalOrigin
    ? ""
    : localStorage.getItem("organizer_companion_url") || DEFAULT_COMPANION;

  let demoMode = false;
  let plan = {
    metadata: {},
    summary: { total_files: 0, counts: {}, proposed_new_folders: [] },
    existing_folders: [],
    items: [],
    undo_count: 0,
    ccc_dir: "",
    pictures_dir: "",
  };
  let demoUndoStack = [];
  let activeBucket = "all";
  let searchText = "";
  let visibleLimit = PAGE_SIZE;

  // Folder browser state inside Scan Modal
  let browserTargetInput = null;
  let browserCurrentPath = "";
  let browserParentPath = "";
  let scanPollTimer = null;

  const el = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function makeDemoSvg(label, bg) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="320" height="220"><rect width="100%" height="100%" fill="${bg}"/><text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" fill="#e2e8f0" font-family="sans-serif" font-size="18" font-weight="700">${label}</text></svg>`;
    return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  }

  function buildDemoPlan() {
    return {
      metadata: {
        wd14_provider: "Demo Mode",
        siglip_provider: "Demo Mode",
      },
      ccc_dir: "Demo Source Folder",
      pictures_dir: "Demo Library",
      existing_folders: [
        "Raven DC",
        "Chun-Li Street Fighter",
        "Frieren",
        "April Ninja Turtles",
        "Samus Metroid",
        "Ada Resident Evil",
      ],
      undo_count: 0,
      items: [
        {
          rel_path: "demo_raven_dc.jpg",
          file_size: 491200,
          is_video: false,
          thumb_rel: makeDemoSvg("Raven DC", "#1e1b4b"),
          bucket: "auto_existing",
          target_folder: "Raven DC",
          is_new_folder: false,
          confidence: 0.99,
          reason: "WD14 'raven_(dc)' (1.00) -> existing 'Raven DC'",
          female_score: 0.99,
          wd14_characters: [["raven_(dc)", 1.0]],
          siglip_top3: [
            { folder: "Raven DC", score: 0.89 },
            { folder: "Teen Titans DC", score: 0.82 },
          ],
          filename_hint: null,
        },
        {
          rel_path: "demo_kula_diamond.jpg",
          file_size: 312400,
          is_video: false,
          thumb_rel: makeDemoSvg("Kula Diamond", "#083344"),
          bucket: "propose_new_folder",
          target_folder: "Kula Diamond",
          is_new_folder: true,
          confidence: 0.99,
          reason: "WD14 'kula_diamond' (0.99) -> new folder 'Kula Diamond'",
          female_score: 0.99,
          wd14_characters: [["kula_diamond", 0.99]],
          siglip_top3: [{ folder: "Mai Fatal Fury", score: 0.74 }],
          filename_hint: null,
        },
        {
          rel_path: "demo_frieren_clip.mp4",
          file_size: 2480100,
          is_video: true,
          thumb_rel: makeDemoSvg("Frieren (Video)", "#312e81"),
          bucket: "review_needed",
          target_folder: "Frieren",
          is_new_folder: false,
          confidence: 0.78,
          reason: "Moderate WD14 'frieren' (0.78)",
          female_score: 0.96,
          wd14_characters: [["frieren", 0.78]],
          siglip_top3: [{ folder: "Frieren", score: 0.84 }],
          filename_hint: null,
        },
      ],
    };
  }

  function mediaUrl(thumbRel) {
    if (!thumbRel) return "";
    if (thumbRel.startsWith("data:")) return thumbRel;
    return `${apiBase}/${thumbRel.replace(/^\/+/, "")}`;
  }

  function fullMediaUrl(relPath) {
    if (demoMode) {
      const found = plan.items.find((x) => x.rel_path === relPath);
      return found ? found.thumb_rel : "";
    }
    const encoded = relPath
      .split(/[\\/]/)
      .map((seg) => encodeURIComponent(seg))
      .join("/");
    return `${apiBase}/api/media/${encoded}`;
  }

  function showToast(message, options = {}) {
    const container = el("toastContainer");
    const toast = document.createElement("div");
    toast.className = "toast" + (options.error ? " error" : "");
    const textSpan = document.createElement("span");
    textSpan.textContent = message;
    toast.appendChild(textSpan);

    if (options.undoId || options.demoUndo) {
      const btn = document.createElement("button");
      btn.className = "btn";
      btn.type = "button";
      btn.textContent = "Undo";
      btn.addEventListener("click", async () => {
        toast.remove();
        await handleUndo(options.undoId);
      });
      toast.appendChild(btn);
    }
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 5500);
  }

  function setStatus(mode, text) {
    const pill = el("statusPill");
    pill.classList.remove("online", "offline", "demo");
    pill.classList.add(mode);
    el("statusText").textContent = text;
    el("offlineBanner").classList.toggle("hidden", mode !== "offline");
  }

  function recomputeLocalSummary() {
    const existingSet = new Set(plan.existing_folders || []);
    const counts = {
      auto_existing: 0,
      propose_new_folder: 0,
      review_needed: 0,
      non_female_or_unidentified: 0,
      duplicate_in_pictures: 0,
      duplicate_in_ccc: 0,
    };
    const newFolders = new Set();
    for (const it of plan.items || []) {
      counts[it.bucket] = (counts[it.bucket] || 0) + 1;
      const tf = String(it.target_folder || "").trim();
      it.is_new_folder = Boolean(tf) && !existingSet.has(tf);
      if (it.is_new_folder) newFolders.add(tf);
    }
    plan.summary = {
      total_files: (plan.items || []).length,
      counts,
      proposed_new_folders: Array.from(newFolders).sort(),
    };
  }

  function populateDatalist() {
    const dl = el("existing-folders");
    dl.innerHTML = (plan.existing_folders || [])
      .map((name) => `<option value="${esc(name)}"></option>`)
      .join("");
  }

  function updateHeaderCounts() {
    recomputeLocalSummary();
    const c = plan.summary.counts || {};
    const dups = (c.duplicate_in_pictures || 0) + (c.duplicate_in_ccc || 0);
    el("kpiTotal").textContent = plan.summary.total_files || 0;
    el("kpiAuto").textContent = c.auto_existing || 0;
    el("kpiNew").textContent = c.propose_new_folder || 0;
    el("kpiReview").textContent = c.review_needed || 0;
    el("kpiKeep").textContent = c.non_female_or_unidentified || 0;
    el("kpiDup").textContent = dups;

    const map = {
      all: plan.summary.total_files || 0,
      auto_existing: c.auto_existing || 0,
      propose_new_folder: c.propose_new_folder || 0,
      review_needed: c.review_needed || 0,
      non_female_or_unidentified: c.non_female_or_unidentified || 0,
      duplicates: dups,
    };
    document.querySelectorAll("[data-count]").forEach((node) => {
      const key = node.dataset.count;
      node.textContent = map[key] ?? 0;
    });

    const undoCount = demoMode ? demoUndoStack.length : plan.undo_count || 0;
    const undoBtn = el("undoBtn");
    undoBtn.textContent = `Undo Last Move (${undoCount})`;
    undoBtn.disabled = undoCount === 0;
  }

  function matchesBucket(item) {
    if (activeBucket === "all") return true;
    if (activeBucket === "duplicates") {
      return (
        item.bucket === "duplicate_in_pictures" ||
        item.bucket === "duplicate_in_ccc"
      );
    }
    return item.bucket === activeBucket;
  }

  function matchesSearch(item) {
    if (!searchText) return true;
    const q = searchText.toLowerCase();
    const hay = [
      item.rel_path,
      item.target_folder,
      item.reason,
      item.filename_hint || "",
      ...(item.wd14_characters || []).map((x) => x[0]),
      ...(item.siglip_top3 || []).map((x) => x.folder),
    ]
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  }

  function filteredItems() {
    return (plan.items || []).filter(
      (it) => matchesBucket(it) && matchesSearch(it)
    );
  }

  function buildSuggestions(item) {
    const seen = new Set();
    const out = [];
    const add = (folder) => {
      const f = String(folder || "").trim();
      if (!f || seen.has(f)) return;
      seen.add(f);
      out.push(f);
    };
    add(item.target_folder);
    add(item.filename_hint);
    for (const s of item.siglip_top3 || []) add(s.folder);
    return out.slice(0, 5);
  }

  function openLightbox(item) {
    el("modalTitle").textContent = item.rel_path;
    const body = el("modalBody");
    body.innerHTML = "";
    const url = fullMediaUrl(item.rel_path);
    if (item.is_video && !demoMode) {
      const video = document.createElement("video");
      video.src = url;
      video.controls = true;
      video.autoplay = true;
      video.loop = true;
      body.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = url || mediaUrl(item.thumb_rel);
      img.alt = item.rel_path;
      img.onerror = () => {
        if (item.thumb_rel) img.src = mediaUrl(item.thumb_rel);
      };
      body.appendChild(img);
    }
    el("lightboxModal").classList.remove("hidden");
  }

  function closeLightbox() {
    el("lightboxModal").classList.add("hidden");
    el("modalBody").innerHTML = "";
  }

  // --- Scan Folder Modal & Directory Browser ---
  function openScanModal() {
    if (demoMode) {
      showToast("Scanning folders requires a connected local companion server.", {
        error: true,
      });
      return;
    }
    el("scanSourceInput").value =
      plan.ccc_dir || (plan.metadata && plan.metadata.ccc_dir) || "";
    el("scanPicturesInput").value =
      plan.pictures_dir || (plan.metadata && plan.metadata.pictures_dir) || "";
    el("folderBrowser").classList.add("hidden");
    el("scanModal").classList.remove("hidden");
    pollScanStatusOnce();
  }

  function closeScanModal() {
    el("scanModal").classList.add("hidden");
  }

  async function browsePath(path) {
    try {
      const url = `${apiBase}/api/browse?path=${encodeURIComponent(path || "")}`;
      const res = await fetch(url, { cache: "no-store" });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      browserCurrentPath = data.path || "";
      browserParentPath = data.parent || "";
      el("browserPathLabel").textContent =
        browserCurrentPath || "Drives & Shortcuts";
      el("browserUpBtn").disabled = !browserCurrentPath;
      el("browserUseBtn").disabled = !browserCurrentPath;

      const badge = el("browserMediaBadge");
      if (browserCurrentPath) {
        badge.textContent = `${data.media_count || 0} media files`;
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }

      const list = el("browserList");
      list.innerHTML = "";

      if (data.shortcuts && data.shortcuts.length) {
        const lbl = document.createElement("div");
        lbl.className = "browser-section-label";
        lbl.textContent = "Quick Shortcuts";
        list.appendChild(lbl);
        for (const sc of data.shortcuts) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "browser-item";
          btn.textContent = `★ ${sc.name} — ${sc.path}`;
          btn.addEventListener("click", () => browsePath(sc.path));
          list.appendChild(btn);
        }
      }

      if (data.dirs && data.dirs.length) {
        const lbl = document.createElement("div");
        lbl.className = "browser-section-label";
        lbl.textContent = browserCurrentPath ? "Subfolders" : "Drives";
        list.appendChild(lbl);
        for (const d of data.dirs) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "browser-item";
          btn.textContent = `📁 ${d.name}`;
          btn.addEventListener("click", () => browsePath(d.path));
          list.appendChild(btn);
        }
      } else if (!data.shortcuts || !data.shortcuts.length) {
        const empty = document.createElement("div");
        empty.className = "browser-section-label";
        empty.textContent = "No subfolders here";
        list.appendChild(empty);
      }
    } catch (err) {
      showToast(`Browse failed: ${err.message}`, { error: true });
    }
  }

  function openFolderBrowser(targetInput) {
    browserTargetInput = targetInput;
    el("folderBrowser").classList.remove("hidden");
    const seed = targetInput.value.trim();
    browsePath(seed);
  }

  function renderScanState(st) {
    const wrap = el("scanProgressWrap");
    const btn = el("startScanBtn");
    if (!st || st.stage === "idle") {
      wrap.classList.add("hidden");
      btn.disabled = false;
      btn.textContent = "Start Scan";
      return;
    }

    wrap.classList.remove("hidden");
    el("scanStageText").textContent = st.message || st.stage;
    const pct =
      st.total > 0
        ? Math.min(100, Math.round((st.current / st.total) * 100))
        : st.stage === "done"
        ? 100
        : 15;
    el("scanPctText").textContent = st.total > 0 ? `${pct}%` : st.stage;
    el("scanProgressFill").style.width = `${pct}%`;

    if (st.running) {
      btn.disabled = true;
      btn.textContent = "Scanning...";
      el("scanBtn").textContent =
        st.total > 0 ? `Scanning (${st.current}/${st.total})...` : "Scanning...";
    } else {
      btn.disabled = false;
      btn.textContent = "Start Scan";
      el("scanBtn").textContent = "Scan Folder...";
    }
  }

  async function pollScanStatusOnce() {
    try {
      const res = await fetch(`${apiBase}/api/scan-status`, {
        cache: "no-store",
      });
      if (!res.ok) return null;
      const st = await res.json();
      renderScanState(st);
      if (st.running && !scanPollTimer) {
        startScanPolling();
      }
      return st;
    } catch (_err) {
      return null;
    }
  }

  function startScanPolling() {
    if (scanPollTimer) clearInterval(scanPollTimer);
    scanPollTimer = setInterval(async () => {
      try {
        const res = await fetch(`${apiBase}/api/scan-status`, {
          cache: "no-store",
        });
        if (!res.ok) return;
        const st = await res.json();
        renderScanState(st);
        if (!st.running) {
          clearInterval(scanPollTimer);
          scanPollTimer = null;
          if (st.stage === "done") {
            await loadPlanFromServer();
            showToast(st.message || "Scan complete.");
          } else if (st.stage === "error") {
            showToast(st.error || "Scan failed.", { error: true });
          }
        }
      } catch (_err) {
        // Keep polling transiently
      }
    }, 1000);
  }

  async function handleStartScan() {
    const source_dir = el("scanSourceInput").value.trim();
    const pictures_dir = el("scanPicturesInput").value.trim();
    if (!source_dir || !pictures_dir) {
      showToast("Both source folder and destination library are required.", {
        error: true,
      });
      return;
    }
    el("startScanBtn").disabled = true;
    el("startScanBtn").textContent = "Starting...";
    try {
      const res = await fetch(`${apiBase}/api/scan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_dir, pictures_dir }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      renderScanState(data.scan_state);
      startScanPolling();
      showToast(`Started scanning ${source_dir}`);
    } catch (err) {
      el("startScanBtn").disabled = false;
      el("startScanBtn").textContent = "Start Scan";
      showToast(`Could not start scan: ${err.message}`, { error: true });
    }
  }

  // --- Move, Skip, Undo, Batch ---
  async function handleMove(item, card, targetFolder, moveBtn) {
    const dest = String(targetFolder || "").trim();
    if (!dest) {
      showToast("Enter or pick a target folder first.", { error: true });
      return;
    }
    moveBtn.disabled = true;
    moveBtn.textContent = "Moving...";

    try {
      let undoId = null;
      if (demoMode) {
        demoUndoStack.push({
          item: { ...item },
          target_folder: dest,
        });
        if (!plan.existing_folders.includes(dest)) {
          plan.existing_folders.push(dest);
          plan.existing_folders.sort((a, b) => a.localeCompare(b));
        }
        plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
      } else {
        const res = await fetch(`${apiBase}/api/move`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            rel_path: item.rel_path,
            target_folder: dest,
          }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          throw new Error(data.error || `HTTP ${res.status}`);
        }
        undoId = data.id || null;
        if (Array.isArray(data.existing_folders)) {
          plan.existing_folders = data.existing_folders;
        }
        plan.undo_count = data.undo_count ?? plan.undo_count;
        plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
      }

      card.classList.add("removing");
      setTimeout(() => {
        populateDatalist();
        updateHeaderCounts();
        renderGrid();
      }, 200);

      showToast(`Moved ${item.rel_path} → ${dest}`, {
        undoId,
        demoUndo: demoMode,
      });
    } catch (err) {
      moveBtn.disabled = false;
      moveBtn.textContent = "Move";
      showToast(`Move failed: ${err.message}`, { error: true });
    }
  }

  async function handleDismiss(item, card) {
    try {
      if (!demoMode) {
        const res = await fetch(`${apiBase}/api/dismiss`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rel_path: item.rel_path }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
          throw new Error(data.error || `HTTP ${res.status}`);
        }
      }
      plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
      card.classList.add("removing");
      setTimeout(() => {
        updateHeaderCounts();
        renderGrid();
      }, 180);
    } catch (err) {
      showToast(`Skip failed: ${err.message}`, { error: true });
    }
  }

  async function handleUndo(moveId = null) {
    try {
      if (demoMode) {
        const rec = demoUndoStack.pop();
        if (!rec) return;
        plan.items.unshift(rec.item);
        updateHeaderCounts();
        renderGrid();
        showToast(`Restored ${rec.item.rel_path}`);
        return;
      }
      const res = await fetch(`${apiBase}/api/undo`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(moveId ? { id: moveId } : {}),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      if (data.restored) {
        plan.items.unshift(data.restored);
      }
      if (Array.isArray(data.existing_folders)) {
        plan.existing_folders = data.existing_folders;
      }
      plan.undo_count = data.undo_count ?? 0;
      populateDatalist();
      updateHeaderCounts();
      renderGrid();
      showToast(`Restored ${data.rel_path}`);
    } catch (err) {
      showToast(`Undo failed: ${err.message}`, { error: true });
    }
  }

  async function handleBatchMoveVisible() {
    const candidates = filteredItems()
      .slice(0, visibleLimit)
      .filter((it) => String(it.target_folder || "").trim() !== "");
    if (!candidates.length) {
      showToast("No visible items have a target folder set.", { error: true });
      return;
    }
    const ok = window.confirm(
      `Move ${candidates.length} currently shown item(s) to their target folders?`
    );
    if (!ok) return;

    const btn = el("moveVisibleBtn");
    btn.disabled = true;
    btn.textContent = "Moving batch...";
    try {
      if (demoMode) {
        for (const it of candidates) {
          demoUndoStack.push({ item: { ...it }, target_folder: it.target_folder });
        }
        const movedSet = new Set(candidates.map((x) => x.rel_path));
        plan.items = plan.items.filter((x) => !movedSet.has(x.rel_path));
        updateHeaderCounts();
        renderGrid();
        showToast(`Moved ${candidates.length} demo item(s).`);
        return;
      }

      const res = await fetch(`${apiBase}/api/move-batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          moves: candidates.map((it) => ({
            rel_path: it.rel_path,
            target_folder: it.target_folder,
          })),
        }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      const doneSet = new Set([
        ...(data.moved || []).map((x) => x.rel_path),
        ...(data.skipped || []).map((x) => x.rel_path),
      ]);
      plan.items = plan.items.filter((x) => !doneSet.has(x.rel_path));
      if (Array.isArray(data.existing_folders)) {
        plan.existing_folders = data.existing_folders;
      }
      plan.undo_count = data.undo_count ?? plan.undo_count;
      populateDatalist();
      updateHeaderCounts();
      renderGrid();
      showToast(
        `Batch complete: ${(data.moved || []).length} moved, ${(data.skipped || []).length} skipped, ${(data.errors || []).length} errors`
      );
    } catch (err) {
      showToast(`Batch move failed: ${err.message}`, { error: true });
    } finally {
      btn.disabled = false;
      btn.textContent = "Move All Visible";
    }
  }

  function renderGrid() {
    const grid = el("grid");
    const items = filteredItems();
    const slice = items.slice(0, visibleLimit);
    const existingSet = new Set(plan.existing_folders || []);

    grid.innerHTML = "";
    el("emptyState").classList.toggle("hidden", items.length > 0);

    const remaining = items.length - slice.length;
    el("loadMoreWrap").classList.toggle("hidden", remaining <= 0);
    if (remaining > 0) {
      el("loadMoreBtn").textContent = `Show More (${remaining} remaining)`;
    }

    const frag = document.createDocumentFragment();
    for (const item of slice) {
      const card = document.createElement("article");
      card.className = "card";

      const isNew =
        String(item.target_folder || "").trim() !== "" &&
        !existingSet.has(String(item.target_folder || "").trim());
      const wdText =
        (item.wd14_characters || [])
          .slice(0, 3)
          .map((x) => `${x[0]} (${Number(x[1]).toFixed(2)})`)
          .join(", ") || "none";
      const sigText =
        (item.siglip_top3 || [])
          .slice(0, 3)
          .map((x) => `${x.folder} (${Number(x.score).toFixed(2)})`)
          .join(", ") || "none";
      const sizeKB = (Number(item.file_size || 0) / 1024).toFixed(1);
      const suggestions = buildSuggestions(item);

      card.innerHTML = `
        <div class="thumb-wrap" title="Click to preview full media">
          ${
            item.thumb_rel
              ? `<img loading="lazy" src="${esc(mediaUrl(item.thumb_rel))}" alt="">`
              : '<div class="muted">No preview</div>'
          }
          <span class="badge">${esc(item.bucket)}</span>
          <span class="badge new ${isNew ? "" : "hidden"}">NEW FOLDER</span>
          ${item.is_video ? '<span class="badge vid">VIDEO</span>' : ""}
        </div>
        <div class="body">
          <div class="fname">${esc(item.rel_path)} <span class="muted">(${sizeKB} KB)</span></div>
          <div class="row"><b>Reason:</b> ${esc(item.reason)}</div>
          <div class="row"><b>WD14 (girl=${Number(item.female_score || 0).toFixed(2)}):</b> ${esc(wdText)}</div>
          <div class="row"><b>SigLIP2:</b> ${esc(sigText)}</div>
          <div class="chips"></div>
          <div class="move-bar">
            <input class="target-input" list="existing-folders" value="${esc(item.target_folder || "")}" placeholder="Pick or type folder..." />
            <button class="btn primary move-btn" type="button">Move</button>
            <button class="btn subtle skip-btn" type="button" title="Hide from list without moving">Skip</button>
          </div>
        </div>
      `;

      const thumbWrap = card.querySelector(".thumb-wrap");
      const newBadge = card.querySelector(".badge.new");
      const input = card.querySelector(".target-input");
      const moveBtn = card.querySelector(".move-btn");
      const skipBtn = card.querySelector(".skip-btn");
      const chipsDiv = card.querySelector(".chips");

      const syncNewBadge = () => {
        const val = input.value.trim();
        item.target_folder = val;
        const showNew = Boolean(val) && !existingSet.has(val);
        newBadge.classList.toggle("hidden", !showNew);
        chipsDiv.querySelectorAll(".chip").forEach((c) => {
          c.classList.toggle("selected", c.dataset.folder === val);
        });
      };

      for (const s of suggestions) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip" + (s === item.target_folder ? " selected" : "");
        chip.dataset.folder = s;
        chip.textContent = s;
        chip.addEventListener("click", () => {
          input.value = s;
          syncNewBadge();
        });
        chipsDiv.appendChild(chip);
      }

      thumbWrap.addEventListener("click", () => openLightbox(item));
      input.addEventListener("input", syncNewBadge);
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          handleMove(item, card, input.value, moveBtn);
        }
      });
      moveBtn.addEventListener("click", () =>
        handleMove(item, card, input.value, moveBtn)
      );
      skipBtn.addEventListener("click", () => handleDismiss(item, card));

      frag.appendChild(card);
    }
    grid.appendChild(frag);
  }

  async function loadPlanFromServer() {
    demoMode = false;
    try {
      const res = await fetch(`${apiBase}/api/plan`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      plan = data;
      const meta = plan.metadata || {};
      const srcLabel = plan.ccc_dir || meta.ccc_dir || "";
      const libLabel = plan.pictures_dir || meta.pictures_dir || "";
      el("subtitleMeta").textContent =
        `Source: ${srcLabel} → Library: ${libLabel} (${(plan.existing_folders || []).length} folders)`;
      setStatus("online", `Connected (${apiBase || window.location.origin})`);
      populateDatalist();
      updateHeaderCounts();
      renderGrid();
      pollScanStatusOnce();
    } catch (_err) {
      setStatus("offline", "Companion Offline");
      el("subtitleMeta").textContent =
        "Local companion not reachable. Start `organizer serve` or load Demo Data.";
    }
  }

  function wireEvents() {
    el("companionUrlInput").value = apiBase || window.location.origin;

    el("reconnectBtn").addEventListener("click", () => {
      const raw = el("companionUrlInput").value.trim().replace(/\/+$/, "");
      if (!isLocalOrigin || (raw && raw !== window.location.origin)) {
        apiBase = raw || DEFAULT_COMPANION;
        localStorage.setItem("organizer_companion_url", apiBase);
      } else {
        apiBase = "";
      }
      loadPlanFromServer();
    });

    el("demoBtn").addEventListener("click", () => {
      demoMode = true;
      demoUndoStack = [];
      plan = buildDemoPlan();
      setStatus("demo", "Demo Mode (in-memory)");
      el("subtitleMeta").textContent = "Interactive Demo Mode — moves update in memory only.";
      populateDatalist();
      updateHeaderCounts();
      renderGrid();
    });

    el("undoBtn").addEventListener("click", () => handleUndo(null));
    el("scanBtn").addEventListener("click", openScanModal);
    el("moveVisibleBtn").addEventListener("click", handleBatchMoveVisible);

    // Scan Modal events
    el("scanCloseBtn").addEventListener("click", closeScanModal);
    el("scanBackdrop").addEventListener("click", closeScanModal);
    el("browseSourceBtn").addEventListener("click", () =>
      openFolderBrowser(el("scanSourceInput"))
    );
    el("browsePicturesBtn").addEventListener("click", () =>
      openFolderBrowser(el("scanPicturesInput"))
    );
    el("browserDrivesBtn").addEventListener("click", () => browsePath(""));
    el("browserUpBtn").addEventListener("click", () =>
      browsePath(browserParentPath)
    );
    el("browserUseBtn").addEventListener("click", () => {
      if (browserTargetInput && browserCurrentPath) {
        browserTargetInput.value = browserCurrentPath;
      }
      el("folderBrowser").classList.add("hidden");
    });
    el("startScanBtn").addEventListener("click", handleStartScan);

    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        activeBucket = btn.dataset.bucket;
        visibleLimit = PAGE_SIZE;
        renderGrid();
      });
    });

    el("searchBox").addEventListener("input", (e) => {
      searchText = e.target.value.trim();
      visibleLimit = PAGE_SIZE;
      renderGrid();
    });

    el("loadMoreBtn").addEventListener("click", () => {
      visibleLimit += PAGE_SIZE;
      renderGrid();
    });

    el("modalCloseBtn").addEventListener("click", closeLightbox);
    el("modalBackdrop").addEventListener("click", closeLightbox);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeLightbox();
        closeScanModal();
      }
    });
  }

  wireEvents();
  loadPlanFromServer();
})();
