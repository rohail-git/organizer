(() => {
  const PAGE_SIZE = 60;
  const DEFAULT_COMPANION = "http://127.0.0.1:8765";
  const UNASSIGNED_KEY = "__unassigned__";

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
    secondary_folders: [],
    recent_elsewhere: [],
    items: [],
    undo_count: 0,
    source_name: "",
    library_name: "",
    secondary_name: "",
    ccc_dir: "",
    pictures_dir: "",
    secondary_dir: "",
  };
  let demoUndoStack = [];

  // Shared filter / view state
  let viewMode = localStorage.getItem("organizer_view_mode") || "organizer";
  let rankMode = localStorage.getItem("organizer_rank_mode") || "relevance_amount";
  let sortMode = localStorage.getItem("organizer_sort_mode") || "most_suggested";
  let activeBucket = "all";
  let searchText = "";
  let visibleLimit = PAGE_SIZE;

  // Organizer cockpit state
  let activeCollectionKey = null;
  let activeItemRel = null;

  // Albums view state
  let openAlbumKey = null;

  // Folder browser & modal state
  let browserTargetInput = null;
  let browserCurrentPath = "";
  let browserParentPath = "";
  let elsewhereCurrentPath = "";
  let elsewhereParentPath = "";
  let elsewhereItem = null;
  let elsewhereCard = null;
  let chunkSelected = new Set();
  let scanPollTimer = null;

  // Fast move queue & image prefetch cache
  let moveChain = Promise.resolve();
  let pendingMoveCount = 0;
  const inFlightRels = new Set();
  const prefetchedUrls = new Map();
  let lastFilmstripSignature = "";

  const el = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function albumKeyForItem(item) {
    return String(item.target_folder || "").trim() || UNASSIGNED_KEY;
  }

  function stampAlbums(items) {
    for (const it of items || []) {
      it._album = albumKeyForItem(it);
    }
  }

  function makeDemoSvg(label, bg) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="420" height="320"><rect width="100%" height="100%" fill="${bg}"/><text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" fill="#E6ECF5" font-family="Segoe UI,sans-serif" font-size="22" font-weight="700">${label}</text></svg>`;
    return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  }

  function buildDemoPlan() {
    const demo = {
      metadata: { wd14_provider: "Demo Mode", siglip_provider: "Demo Mode" },
      source_name: "Demo Source",
      library_name: "Primary Library",
      secondary_name: "Secondary Library",
      ccc_dir: "Demo Source Folder",
      pictures_dir: "Primary Library",
      secondary_dir: "Secondary Library",
      existing_folders: [
        "Raven DC",
        "Chun-Li Street Fighter",
        "Frieren",
        "April Ninja Turtles",
        "Samus Metroid",
        "Ada Resident Evil",
      ],
      secondary_folders: ["General Illustrations", "Wallpapers"],
      recent_elsewhere: [],
      undo_count: 0,
      items: [
        {
          rel_path: "demo_raven_1.jpg",
          file_size: 491200,
          is_video: false,
          thumb_rel: makeDemoSvg("Raven DC #1", "#1e1b4b"),
          bucket: "auto_existing",
          target_folder: "Raven DC",
          is_new_folder: false,
          confidence: 0.99,
          reason: "WD14 'raven_(dc)' (1.00) -> existing 'Raven DC'",
          subject_score: 0.99,
          wd14_characters: [["raven_(dc)", 1.0]],
          siglip_top3: [
            { folder: "Raven DC", score: 0.89 },
            { folder: "Teen Titans DC", score: 0.82 },
          ],
          filename_hint: null,
        },
        {
          rel_path: "demo_raven_2.jpg",
          file_size: 382100,
          is_video: false,
          thumb_rel: makeDemoSvg("Raven DC #2", "#312e81"),
          bucket: "review_needed",
          target_folder: "Raven DC",
          is_new_folder: false,
          confidence: 0.81,
          reason: "SigLIP2 candidate (0.81)",
          subject_score: 0.95,
          wd14_characters: [["raven_(dc)", 0.58]],
          siglip_top3: [{ folder: "Raven DC", score: 0.81 }],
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
          subject_score: 0.99,
          wd14_characters: [["kula_diamond", 0.99]],
          siglip_top3: [{ folder: "Mai Fatal Fury", score: 0.74 }],
          filename_hint: null,
        },
        {
          rel_path: "demo_frieren_clip.mp4",
          file_size: 2480100,
          is_video: true,
          thumb_rel: makeDemoSvg("Frieren (Video)", "#172554"),
          bucket: "review_needed",
          target_folder: "Frieren",
          is_new_folder: false,
          confidence: 0.78,
          reason: "Moderate WD14 'frieren' (0.78)",
          subject_score: 0.96,
          wd14_characters: [["frieren", 0.78]],
          siglip_top3: [{ folder: "Frieren", score: 0.84 }],
          filename_hint: null,
        },
      ],
    };
    stampAlbums(demo.items);
    return demo;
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

  function prefetchUpcoming(queue, idx) {
    if (demoMode || !queue || !queue.length) return;
    const offsets = [1, 2, 3, -1];
    for (const off of offsets) {
      const targetIdx = idx + off;
      if (targetIdx < 0 || targetIdx >= queue.length) continue;
      const it = queue[targetIdx];
      if (!it || it.is_video) continue;
      const url = fullMediaUrl(it.rel_path);
      if (!url || prefetchedUrls.has(url)) continue;
      const img = new Image();
      img.decoding = "async";
      img.src = url;
      prefetchedUrls.set(url, img);
      if (prefetchedUrls.size > 16) {
        const oldestKey = prefetchedUrls.keys().next().value;
        prefetchedUrls.delete(oldestKey);
      }
    }
  }

  function showToast(message, options = {}) {
    const container = el("toastContainer");
    while (container.children.length >= 2) {
      container.firstElementChild.remove();
    }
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
    }, 3500);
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
      unidentified: 0,
      duplicate_in_pictures: 0,
      duplicate_in_ccc: 0,
    };
    const newFolders = new Set();
    for (const it of plan.items || []) {
      const b = it.bucket in counts ? it.bucket : "unidentified";
      it.bucket = b;
      counts[b] = (counts[b] || 0) + 1;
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

  function populateDatalists() {
    el("existing-folders").innerHTML = (plan.existing_folders || [])
      .map((name) => `<option value="${esc(name)}"></option>`)
      .join("");
    el("secondary-folders").innerHTML = (plan.secondary_folders || [])
      .map((name) => `<option value="${esc(name)}"></option>`)
      .join("");

    const hasSecondary = Boolean(plan.secondary_dir || plan.secondary_name);
    const secOpt = el("orgRootSelect").querySelector('option[value="secondary"]');
    const chunkSecOpt = el("chunkRootSelect").querySelector('option[value="secondary"]');
    if (secOpt) {
      secOpt.disabled = !hasSecondary;
      secOpt.textContent = hasSecondary
        ? `Secondary (${plan.secondary_name})`
        : "Secondary (Not Set)";
    }
    if (chunkSecOpt) {
      chunkSecOpt.disabled = !hasSecondary;
      chunkSecOpt.textContent = hasSecondary
        ? `Secondary (${plan.secondary_name})`
        : "Secondary (Not Set)";
    }
    const priOpt = el("orgRootSelect").querySelector('option[value="primary"]');
    const chunkPriOpt = el("chunkRootSelect").querySelector('option[value="primary"]');
    if (priOpt) priOpt.textContent = `Primary (${plan.library_name || "Library"})`;
    if (chunkPriOpt) chunkPriOpt.textContent = `Primary (${plan.library_name || "Library"})`;
  }

  function updateHeaderCounts() {
    recomputeLocalSummary();
    const c = plan.summary.counts || {};
    const dups = (c.duplicate_in_pictures || 0) + (c.duplicate_in_ccc || 0);
    const total = plan.summary.total_files || 0;

    el("pillSource").textContent = plan.source_name || "—";
    el("pillPrimary").textContent = plan.library_name || "—";
    const hasSec = Boolean(plan.secondary_name);
    el("pillSecondaryWrap").classList.toggle("hidden", !hasSec);
    if (hasSec) el("pillSecondary").textContent = plan.secondary_name;

    if (!demoMode) {
      el("statusTeal").textContent = `Ready for late-night sorting · ${total} items`;
    } else {
      el("statusTeal").textContent = `Demo Mode · ${total} items`;
    }

    const map = {
      all: total,
      auto_existing: c.auto_existing || 0,
      propose_new_folder: c.propose_new_folder || 0,
      review_needed: c.review_needed || 0,
      unidentified: c.unidentified || 0,
      duplicates: dups,
    };
    document.querySelectorAll("[data-count]").forEach((node) => {
      const key = node.dataset.count;
      node.textContent = map[key] ?? 0;
    });

    const undoCount = demoMode ? demoUndoStack.length : plan.undo_count || 0;
    const undoBtn = el("undoBtn");
    undoBtn.textContent = `Undo (${undoCount})`;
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

  function rankScore(album, mode) {
    if (album.isUnassigned) return -1e9;
    const existsBonus = album.isNew ? 0.0 : 3.0;
    if (mode === "amount") return album.count;
    if (mode === "existing_popular") return existsBonus * 10.0 + album.count;
    return album.count * 2.0 + existsBonus;
  }

  function buildCollections(items, mode) {
    const existingSet = new Set(plan.existing_folders || []);
    const groups = new Map();
    for (const it of items) {
      const key = it._album || albumKeyForItem(it);
      it._album = key;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(it);
    }

    const albums = [];
    for (const [key, list] of groups.entries()) {
      const isUnassigned = key === UNASSIGNED_KEY;
      const title = isUnassigned ? "Unassigned / No Suggestion" : key;
      const autoCount = list.filter((x) => x.bucket === "auto_existing").length;
      const newCount = list.filter((x) => x.bucket === "propose_new_folder").length;
      const reviewCount = list.filter((x) => x.bucket === "review_needed").length;
      const avgConfidence =
        list.reduce((acc, x) => acc + Number(x.confidence || 0), 0) /
        Math.max(1, list.length);
      const isNew = !isUnassigned && !existingSet.has(key);
      const album = {
        key,
        title,
        isUnassigned,
        items: [...list].sort(
          (a, b) => Number(b.confidence || 0) - Number(a.confidence || 0)
        ),
        count: list.length,
        autoCount,
        newCount,
        reviewCount,
        avgConfidence,
        isNew,
      };
      album.rank = rankScore(album, mode);
      albums.push(album);
    }

    albums.sort((a, b) => {
      if (a.isUnassigned !== b.isUnassigned) return a.isUnassigned ? 1 : -1;
      if (mode === "folder_az" || mode === "filename_az") {
        return a.title.localeCompare(b.title);
      }
      if (Math.abs(b.rank - a.rank) > 1e-6) return b.rank - a.rank;
      if (Math.abs(b.avgConfidence - a.avgConfidence) > 1e-6) {
        return b.avgConfidence - a.avgConfidence;
      }
      return a.title.localeCompare(b.title);
    });
    return albums;
  }

  function sortItems(items) {
    const list = [...items];
    if (sortMode === "filename_az") {
      return list.sort((a, b) => a.rel_path.localeCompare(b.rel_path));
    }
    if (sortMode === "folder_az") {
      return list.sort((a, b) => {
        const fa = String(a.target_folder || "~").toLowerCase();
        const fb = String(b.target_folder || "~").toLowerCase();
        if (fa !== fb) return fa.localeCompare(fb);
        return Number(b.confidence || 0) - Number(a.confidence || 0);
      });
    }
    if (sortMode === "confidence") {
      return list.sort(
        (a, b) => Number(b.confidence || 0) - Number(a.confidence || 0)
      );
    }
    const counts = new Map();
    for (const it of list) {
      const k = it._album || albumKeyForItem(it);
      counts.set(k, (counts.get(k) || 0) + 1);
    }
    return list.sort((a, b) => {
      const ka = a._album || albumKeyForItem(a);
      const kb = b._album || albumKeyForItem(b);
      const ua = ka === UNASSIGNED_KEY;
      const ub = kb === UNASSIGNED_KEY;
      if (ua !== ub) return ua ? 1 : -1;
      const ca = counts.get(ka) || 0;
      const cb = counts.get(kb) || 0;
      if (cb !== ca) return cb - ca;
      if (ka !== kb) return ka.localeCompare(kb);
      return Number(b.confidence || 0) - Number(a.confidence || 0);
    });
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

  // --- Shared Directory Browser ---
  async function browseInto(path, cfg) {
    try {
      const url = `${apiBase}/api/browse?path=${encodeURIComponent(path || "")}`;
      const res = await fetch(url, { cache: "no-store" });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      cfg.setPaths(data.path || "", data.parent || "");
      cfg.pathLabel.textContent = data.path || "Drives & Shortcuts";
      cfg.upBtn.disabled = !data.path;
      cfg.useBtn.disabled = !data.path;

      if (cfg.mediaBadge) {
        if (data.path) {
          cfg.mediaBadge.textContent = `${data.media_count || 0} media files`;
          cfg.mediaBadge.classList.remove("hidden");
        } else {
          cfg.mediaBadge.classList.add("hidden");
        }
      }

      const list = cfg.listEl;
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
          btn.addEventListener("click", () => browseInto(sc.path, cfg));
          list.appendChild(btn);
        }
      }

      if (data.dirs && data.dirs.length) {
        const lbl = document.createElement("div");
        lbl.className = "browser-section-label";
        lbl.textContent = data.path ? "Subfolders" : "Drives";
        list.appendChild(lbl);
        for (const d of data.dirs) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "browser-item";
          btn.textContent = `📁 ${d.name}`;
          btn.addEventListener("click", () => browseInto(d.path, cfg));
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

  function scanBrowserConfig() {
    return {
      pathLabel: el("browserPathLabel"),
      upBtn: el("browserUpBtn"),
      useBtn: el("browserUseBtn"),
      mediaBadge: el("browserMediaBadge"),
      listEl: el("browserList"),
      setPaths: (cur, par) => {
        browserCurrentPath = cur;
        browserParentPath = par;
      },
    };
  }

  function elsewhereBrowserConfig() {
    return {
      pathLabel: el("elsewherePathLabel"),
      upBtn: el("elsewhereUpBtn"),
      useBtn: el("elsewhereUseBtn"),
      mediaBadge: null,
      listEl: el("elsewhereList"),
      setPaths: (cur, par) => {
        elsewhereCurrentPath = cur;
        elsewhereParentPath = par;
      },
    };
  }

  // --- Folders & Scan Modal ---
  function openScanModal() {
    if (demoMode) {
      showToast("Configuring folders or scanning requires the local companion server.", {
        error: true,
      });
      return;
    }
    el("scanSourceInput").value =
      plan.ccc_dir || (plan.metadata && plan.metadata.ccc_dir) || "";
    el("scanPicturesInput").value =
      plan.pictures_dir || (plan.metadata && plan.metadata.pictures_dir) || "";
    el("scanSecondaryInput").value = plan.secondary_dir || "";
    el("folderBrowser").classList.add("hidden");
    el("scanModal").classList.remove("hidden");
    pollScanStatusOnce();
  }

  function closeScanModal() {
    el("scanModal").classList.add("hidden");
  }

  function openFolderBrowser(targetInput) {
    browserTargetInput = targetInput;
    el("folderBrowser").classList.remove("hidden");
    browseInto(targetInput.value.trim(), scanBrowserConfig());
  }

  async function handleSaveFolders() {
    const source_dir = el("scanSourceInput").value.trim();
    const pictures_dir = el("scanPicturesInput").value.trim();
    const secondary_dir = el("scanSecondaryInput").value.trim();
    try {
      const res = await fetch(`${apiBase}/api/config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_dir, pictures_dir, secondary_dir }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      await loadPlanFromServer();
      closeScanModal();
      showToast("Folders updated.");
    } catch (err) {
      showToast(`Could not save folders: ${err.message}`, { error: true });
    }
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
      el("statusTeal").textContent = st.message || "Scanning...";
    } else {
      btn.disabled = false;
      btn.textContent = "Start Scan";
      el("scanBtn").textContent = "Folders & Scan...";
    }
  }

  async function pollScanStatusOnce() {
    try {
      const res = await fetch(`${apiBase}/api/scan-status`, { cache: "no-store" });
      if (!res.ok) return null;
      const st = await res.json();
      renderScanState(st);
      if (st.running && !scanPollTimer) startScanPolling();
      return st;
    } catch (_err) {
      return null;
    }
  }

  function startScanPolling() {
    if (scanPollTimer) clearInterval(scanPollTimer);
    scanPollTimer = setInterval(async () => {
      try {
        const res = await fetch(`${apiBase}/api/scan-status`, { cache: "no-store" });
        if (!res.ok) return;
        const st = await res.json();
        renderScanState(st);
        if (!st.running) {
          clearInterval(scanPollTimer);
          scanPollTimer = null;
          if (st.stage === "done") {
            openAlbumKey = null;
            activeCollectionKey = null;
            activeItemRel = null;
            await loadPlanFromServer();
            showToast(st.message || "Scan complete.");
          } else if (st.stage === "error") {
            showToast(st.error || "Scan failed.", { error: true });
          }
        }
      } catch (_err) {
        // Keep polling
      }
    }, 1000);
  }

  async function handleStartScan() {
    const source_dir = el("scanSourceInput").value.trim();
    const pictures_dir = el("scanPicturesInput").value.trim();
    const secondary_dir = el("scanSecondaryInput").value.trim();
    const force_full = Boolean(el("forceFullScanChk")?.checked);
    if (!source_dir || !pictures_dir) {
      showToast("Both source folder and primary library are required.", { error: true });
      return;
    }
    el("startScanBtn").disabled = true;
    el("startScanBtn").textContent = "Starting...";
    try {
      const res = await fetch(`${apiBase}/api/scan`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_dir, pictures_dir, secondary_dir, force_full }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      renderScanState(data.scan_state);
      startScanPolling();
      showToast(`Started scanning ${source_dir}`);
    } catch (err) {
      el("startScanBtn").disabled = false;
      el("startScanBtn").textContent = "Start Scan";
      showToast(`Could not start scan: ${err.message}`, { error: true });
    }
  }

  // --- Move Elsewhere Modal ---
  function openElsewhereModal(item, card = null) {
    elsewhereItem = item;
    elsewhereCard = card;
    el("elsewhereFileLabel").textContent = item.rel_path;
    el("elsewhereSubfolderInput").value = "";
    el("elsewhereBrowser").classList.add("hidden");

    const recent = plan.recent_elsewhere || [];
    const recentWrap = el("elsewhereRecentWrap");
    const recentChips = el("elsewhereRecentChips");
    recentChips.innerHTML = "";
    if (recent.length) {
      recentWrap.classList.remove("hidden");
      for (const r of recent) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip";
        chip.textContent = `${r.name} (${r.path})`;
        chip.addEventListener("click", () => {
          el("elsewherePathInput").value = r.path;
        });
        recentChips.appendChild(chip);
      }
      if (!el("elsewherePathInput").value.trim()) {
        el("elsewherePathInput").value = recent[0].path;
      }
    } else {
      recentWrap.classList.add("hidden");
    }
    el("elsewhereModal").classList.remove("hidden");
  }

  function closeElsewhereModal() {
    el("elsewhereModal").classList.add("hidden");
    elsewhereItem = null;
    elsewhereCard = null;
  }

  function joinPaths(base, sub) {
    const b = base.replace(/[\\/]+$/, "");
    const s = sub.replace(/^[\\/]+|[\\/]+$/g, "");
    if (!s) return base;
    const sep = b.includes("\\") ? "\\" : "/";
    return `${b}${sep}${s}`;
  }

  async function handleConfirmElsewhere() {
    if (!elsewhereItem) return;
    const basePath = el("elsewherePathInput").value.trim();
    const sub = el("elsewhereSubfolderInput").value.trim();
    if (!basePath) {
      showToast("Pick or enter a destination folder first.", { error: true });
      return;
    }
    const destDir = sub ? joinPaths(basePath, sub) : basePath;
    const item = elsewhereItem;
    const card = elsewhereCard;
    const btn = el("elsewhereConfirmBtn");
    btn.disabled = true;
    btn.textContent = "Moving...";

    try {
      let undoId = null;
      let folderLabel = destDir;
      if (demoMode) {
        demoUndoStack.push({ item: { ...item }, target_folder: destDir });
        advanceOrganizerAfterRemoval(item.rel_path);
        plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
      } else {
        await moveChain.catch(() => {});
        const res = await fetch(`${apiBase}/api/move`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rel_path: item.rel_path, dest_dir: destDir }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
        undoId = data.id || null;
        folderLabel = data.target_folder || destDir;
        plan.undo_count = data.undo_count ?? plan.undo_count;
        if (Array.isArray(data.recent_elsewhere)) {
          plan.recent_elsewhere = data.recent_elsewhere;
        }
        advanceOrganizerAfterRemoval(item.rel_path);
        plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
      }

      closeElsewhereModal();
      if (card) card.classList.add("removing");
      setTimeout(() => {
        updateHeaderCounts();
        renderView();
      }, card ? 110 : 0);
      showToast(`Moved ${item.rel_path} → ${folderLabel}`, {
        undoId,
        demoUndo: demoMode,
      });
    } catch (err) {
      showToast(`Move failed: ${err.message}`, { error: true });
    } finally {
      btn.disabled = false;
      btn.textContent = "Move Here";
    }
  }

  // --- Chunk File Picker Modal ---
  function renderChunkList() {
    const q = el("chunkSearchInput").value.trim().toLowerCase();
    const list = el("chunkFileList");
    list.innerHTML = "";
    const matching = (plan.items || []).filter(
      (it) => !q || it.rel_path.toLowerCase().includes(q) || String(it.target_folder || "").toLowerCase().includes(q)
    );
    const slice = matching.slice(0, 150);
    const frag = document.createDocumentFragment();
    for (const it of slice) {
      const row = document.createElement("label");
      row.className = "chunk-item";
      const checked = chunkSelected.has(it.rel_path);
      row.innerHTML = `
        <input type="checkbox" ${checked ? "checked" : ""} />
        ${it.thumb_rel ? `<img loading="lazy" src="${esc(mediaUrl(it.thumb_rel))}" alt="">` : ""}
        <div class="chunk-item-meta">
          <div class="chunk-item-name" title="${esc(it.rel_path)}">${esc(it.rel_path)}</div>
          <div class="muted small">${esc(it.target_folder || "No suggestion")}</div>
        </div>
      `;
      const chk = row.querySelector("input");
      chk.addEventListener("change", () => {
        if (chk.checked) chunkSelected.add(it.rel_path);
        else chunkSelected.delete(it.rel_path);
        syncChunkCount();
      });
      frag.appendChild(row);
    }
    list.appendChild(frag);
    syncChunkCount();
  }

  function syncChunkCount() {
    const n = chunkSelected.size;
    el("chunkSelectedLbl").textContent = `${n} file${n === 1 ? "" : "s"} selected`;
    const btn = el("chunkConfirmBtn");
    btn.textContent = `Move Selected (${n})`;
    btn.disabled = n === 0;
  }

  function openChunkModal() {
    chunkSelected = new Set();
    el("chunkSearchInput").value = "";
    el("chunkFolderInput").value = "";
    el("chunkElsewhereInput").value = "";
    el("chunkMoveModal").classList.remove("hidden");
    renderChunkList();
  }

  function closeChunkModal() {
    el("chunkMoveModal").classList.add("hidden");
  }

  async function handleConfirmChunkMove() {
    if (!chunkSelected.size) return;
    const root = el("chunkRootSelect").value;
    const tf = el("chunkFolderInput").value.trim();
    const dd = el("chunkElsewhereInput").value.trim();
    if (root === "elsewhere" && !dd) {
      showToast("Enter a destination path for Elsewhere.", { error: true });
      return;
    }
    if (root !== "elsewhere" && !tf) {
      showToast("Enter or pick a flat subfolder name.", { error: true });
      return;
    }
    const moves = Array.from(chunkSelected).map((rp) =>
      root === "elsewhere"
        ? { rel_path: rp, dest_dir: dd }
        : { rel_path: rp, target_folder: tf, target_root: root }
    );
    closeChunkModal();
    await executeRawBatch(moves, `chunk (${moves.length} files)`);
  }

  function insertSortedFolder(list, name) {
    if (!name || list.includes(name)) return false;
    list.push(name);
    list.sort((a, b) => a.localeCompare(b));
    return true;
  }

  function advanceOrganizerAfterRemoval(relPath) {
    if (viewMode !== "organizer") return;
    const { activeCol, queue } = getOrganizerState();
    const idx = queue.findIndex((x) => x.rel_path === relPath);
    if (idx < 0) return;
    const nextItem = queue[idx + 1] || queue[idx - 1] || null;
    activeItemRel = nextItem ? nextItem.rel_path : null;
    if (activeCol && queue.length <= 1) {
      activeCollectionKey = null;
    }
  }

  // --- Core Move, Skip, Undo, Batch ---
  function moveSingleItem(item, targetFolder, targetRoot = "primary", card = null) {
    const dest = String(targetFolder || "").trim();
    if (!dest) {
      showToast("Enter or pick a flat subfolder first.", { error: true });
      return false;
    }
    if (inFlightRels.has(item.rel_path)) {
      return false;
    }

    const prevAlbum = item._album || albumKeyForItem(item);
    advanceOrganizerAfterRemoval(item.rel_path);

    const targetList =
      targetRoot === "secondary" ? plan.secondary_folders : plan.existing_folders;
    const addedNewFolder = insertSortedFolder(targetList, dest);
    plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);
    if (!demoMode) {
      plan.undo_count = (plan.undo_count || 0) + 1;
    }

    if (card && viewMode !== "organizer") {
      card.classList.add("removing");
      setTimeout(() => {
        if (addedNewFolder) populateDatalists();
        updateHeaderCounts();
        if (card.parentElement && card.parentElement.children.length > 1) {
          card.remove();
          if (viewMode === "albums" && openAlbumKey !== null) {
            const left = filteredItems().filter(
              (it) => (it._album || albumKeyForItem(it)) === openAlbumKey
            ).length;
            el("albumCountBadge").textContent = `${left} item${left === 1 ? "" : "s"}`;
          }
        } else {
          renderView();
        }
      }, 110);
    } else {
      if (addedNewFolder) populateDatalists();
      updateHeaderCounts();
      renderView();
    }

    if (demoMode) {
      demoUndoStack.push({ item: { ...item }, target_folder: dest, target_root: targetRoot });
      updateHeaderCounts();
      showToast(`Moved ${item.rel_path} → ${dest}`, { demoUndo: true });
      return true;
    }

    inFlightRels.add(item.rel_path);
    pendingMoveCount += 1;
    moveChain = moveChain
      .catch(() => {})
      .then(async () => {
        try {
          const res = await fetch(`${apiBase}/api/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              rel_path: item.rel_path,
              target_folder: dest,
              target_root: targetRoot,
            }),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
          if (data.folders_changed) {
            if (Array.isArray(data.existing_folders)) plan.existing_folders = data.existing_folders;
            if (Array.isArray(data.secondary_folders)) plan.secondary_folders = data.secondary_folders;
            populateDatalists();
          }
          pendingMoveCount = Math.max(0, pendingMoveCount - 1);
          inFlightRels.delete(item.rel_path);
          if (pendingMoveCount === 0) {
            plan.undo_count = data.undo_count ?? plan.undo_count;
            updateHeaderCounts();
          }
          showToast(`Moved ${item.rel_path} → ${dest}`, {
            undoId: data.id || null,
          });
        } catch (err) {
          pendingMoveCount = Math.max(0, pendingMoveCount - 1);
          inFlightRels.delete(item.rel_path);
          if (!plan.items.some((x) => x.rel_path === item.rel_path)) {
            item._album = prevAlbum;
            plan.items.unshift(item);
          }
          plan.undo_count = Math.max(0, (plan.undo_count || 1) - 1);
          activeCollectionKey = prevAlbum;
          activeItemRel = item.rel_path;
          updateHeaderCounts();
          renderView();
          showToast(`Move failed: ${err.message}`, { error: true });
        }
      });
    return true;
  }

  function handleDismiss(item, card = null) {
    if (inFlightRels.has(item.rel_path)) return;
    const prevAlbum = item._album || albumKeyForItem(item);
    advanceOrganizerAfterRemoval(item.rel_path);
    plan.items = plan.items.filter((x) => x.rel_path !== item.rel_path);

    if (card && viewMode !== "organizer") {
      card.classList.add("removing");
      setTimeout(() => {
        updateHeaderCounts();
        if (card.parentElement && card.parentElement.children.length > 1) {
          card.remove();
        } else {
          renderView();
        }
      }, 110);
    } else {
      updateHeaderCounts();
      renderView();
    }

    if (demoMode) return;
    inFlightRels.add(item.rel_path);
    moveChain = moveChain
      .catch(() => {})
      .then(async () => {
        try {
          const res = await fetch(`${apiBase}/api/dismiss`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ rel_path: item.rel_path }),
          });
          const data = await res.json();
          if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
          inFlightRels.delete(item.rel_path);
        } catch (err) {
          inFlightRels.delete(item.rel_path);
          if (!plan.items.some((x) => x.rel_path === item.rel_path)) {
            item._album = prevAlbum;
            plan.items.unshift(item);
          }
          activeCollectionKey = prevAlbum;
          activeItemRel = item.rel_path;
          updateHeaderCounts();
          renderView();
          showToast(`Skip failed: ${err.message}`, { error: true });
        }
      });
  }

  async function handleUndo(moveId = null) {
    try {
      if (demoMode) {
        const rec = demoUndoStack.pop();
        if (!rec) return;
        rec.item._album = albumKeyForItem(rec.item);
        plan.items.unshift(rec.item);
        activeCollectionKey = rec.item._album;
        activeItemRel = rec.item.rel_path;
        updateHeaderCounts();
        renderView();
        showToast(`Restored ${rec.item.rel_path}`);
        return;
      }
      await moveChain.catch(() => {});
      const res = await fetch(`${apiBase}/api/undo`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(moveId ? { id: moveId } : {}),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      if (data.restored) {
        data.restored._album = albumKeyForItem(data.restored);
        plan.items.unshift(data.restored);
        activeCollectionKey = data.restored._album;
        activeItemRel = data.restored.rel_path;
      }
      if (data.folders_changed) {
        if (Array.isArray(data.existing_folders)) plan.existing_folders = data.existing_folders;
        if (Array.isArray(data.secondary_folders)) plan.secondary_folders = data.secondary_folders;
        populateDatalists();
      }
      plan.undo_count = data.undo_count ?? 0;
      updateHeaderCounts();
      renderView();
      showToast(`Restored ${data.rel_path}`);
    } catch (err) {
      showToast(`Undo failed: ${err.message}`, { error: true });
    }
  }

  async function executeRawBatch(moves, label) {
    if (!moves.length) {
      showToast("No items with a valid destination.", { error: true });
      return;
    }
    const ok = window.confirm(`Move ${moves.length} item(s)${label ? ` (${label})` : ""}?`);
    if (!ok) return;

    try {
      if (demoMode) {
        const movedRels = new Set(moves.map((m) => m.rel_path));
        for (const m of moves) {
          const it = plan.items.find((x) => x.rel_path === m.rel_path);
          if (it) demoUndoStack.push({ item: { ...it }, target_folder: m.target_folder || m.dest_dir });
        }
        plan.items = plan.items.filter((x) => !movedRels.has(x.rel_path));
        populateDatalists();
        updateHeaderCounts();
        renderView();
        showToast(`Moved ${moves.length} demo item(s).`);
        return;
      }

      await moveChain.catch(() => {});
      const res = await fetch(`${apiBase}/api/move-batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ moves }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      const doneSet = new Set([
        ...(data.moved || []).map((x) => x.rel_path),
        ...(data.skipped || []).map((x) => x.rel_path),
      ]);
      plan.items = plan.items.filter((x) => !doneSet.has(x.rel_path));
      if (data.folders_changed) {
        if (Array.isArray(data.existing_folders)) plan.existing_folders = data.existing_folders;
        if (Array.isArray(data.secondary_folders)) plan.secondary_folders = data.secondary_folders;
        populateDatalists();
      }
      if (Array.isArray(data.recent_elsewhere)) plan.recent_elsewhere = data.recent_elsewhere;
      plan.undo_count = data.undo_count ?? plan.undo_count;
      updateHeaderCounts();
      renderView();
      showToast(
        `Batch complete: ${(data.moved || []).length} moved, ${(data.skipped || []).length} skipped, ${(data.errors || []).length} errors`
      );
    } catch (err) {
      showToast(`Batch move failed: ${err.message}`, { error: true });
    }
  }

  function executeBatchMoves(candidates, label, targetRoot = "primary") {
    const moves = candidates
      .filter((it) => String(it.target_folder || "").trim() !== "")
      .map((it) => ({
        rel_path: it.rel_path,
        target_folder: it.target_folder,
        target_root: targetRoot,
      }));
    return executeRawBatch(moves, label);
  }

  // --- Organizer 3-Column Cockpit Renderer ---
  function getOrganizerState() {
    const items = filteredItems();
    const collections = buildCollections(items, rankMode);
    el("collectionsCountLbl").textContent = `${collections.length}`;

    let activeCol = collections.find((c) => c.key === activeCollectionKey) || collections[0] || null;
    activeCollectionKey = activeCol ? activeCol.key : null;

    let queue = activeCol ? activeCol.items : [];
    let currentItem = queue.find((it) => it.rel_path === activeItemRel) || queue[0] || null;
    activeItemRel = currentItem ? currentItem.rel_path : null;
    return { collections, activeCol, queue, currentItem };
  }

  function syncOrgFolderDatalistAndBadge() {
    const root = el("orgRootSelect").value;
    const input = el("orgFolderInput");
    input.setAttribute("list", root === "secondary" ? "secondary-folders" : "existing-folders");
    const folderSet = new Set(
      root === "secondary" ? plan.secondary_folders || [] : plan.existing_folders || []
    );
    const val = input.value.trim();
    el("orgNewBadge").classList.toggle("hidden", !val || folderSet.has(val));
  }

  function renderOrganizer() {
    const { collections, activeCol, queue, currentItem } = getOrganizerState();

    // 1. Left Ranked Collections Listbox
    const listEl = el("collectionsList");
    listEl.innerHTML = "";
    if (!collections.length) {
      listEl.innerHTML = '<div class="preview-placeholder">No matching collections.</div>';
    } else {
      const frag = document.createDocumentFragment();
      for (const col of collections) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "coll-row" + (activeCol && col.key === activeCol.key ? " active" : "");
        const tagLabel = col.isUnassigned ? "None" : col.isNew ? "New" : "Existing";
        row.innerHTML = `
          <span class="coll-left">
            <span class="coll-count">${col.count}</span>
            <span class="coll-name">${esc(col.title)}</span>
          </span>
          <span class="coll-tag ${col.isNew ? "new" : ""}">${tagLabel}</span>
        `;
        row.addEventListener("click", () => {
          activeCollectionKey = col.key;
          activeItemRel = col.items[0] ? col.items[0].rel_path : null;
          renderOrganizer();
        });
        frag.appendChild(row);
      }
      listEl.appendChild(frag);
    }

    // 2. Center Preview + Filmstrip
    const stage = el("previewStage");
    const strip = el("previewFilmstrip");
    stage.innerHTML = "";

    if (!currentItem) {
      lastFilmstripSignature = "";
      strip.innerHTML = "";
      stage.innerHTML =
        '<div class="preview-placeholder">Scan a folder or pick a collection on the left to begin.</div>';
      strip.classList.add("hidden");
      el("previewIndexLbl").textContent = "0 / 0";
      el("orgContent").classList.add("hidden");
      el("orgEmptyState").classList.remove("hidden");
      el("orgBucketBadge").classList.add("hidden");
      return;
    }

    const idx = queue.findIndex((x) => x.rel_path === currentItem.rel_path);
    el("previewIndexLbl").textContent = `${idx + 1} / ${queue.length}`;
    el("prevItemBtn").disabled = queue.length <= 1;
    el("nextItemBtn").disabled = queue.length <= 1;

    if (currentItem.is_video && !demoMode) {
      const vid = document.createElement("video");
      vid.src = fullMediaUrl(currentItem.rel_path);
      vid.controls = true;
      vid.loop = true;
      stage.appendChild(vid);
    } else {
      const img = document.createElement("img");
      img.decoding = "async";
      img.src = fullMediaUrl(currentItem.rel_path) || mediaUrl(currentItem.thumb_rel);
      img.alt = currentItem.rel_path;
      img.onerror = () => {
        if (currentItem.thumb_rel) img.src = mediaUrl(currentItem.thumb_rel);
      };
      img.addEventListener("click", () => openLightbox(currentItem));
      stage.appendChild(img);
    }

    prefetchUpcoming(queue, idx);

    if (queue.length > 1) {
      strip.classList.remove("hidden");
      const stripSlice = queue.slice(0, 60);
      const stripSig = `${activeCollectionKey || ""}::${stripSlice.map((x) => x.rel_path).join("|")}`;
      let activeThumbBtn = null;
      if (stripSig === lastFilmstripSignature && strip.children.length === stripSlice.length) {
        for (const node of strip.children) {
          const isActive = node.dataset.rel === currentItem.rel_path;
          node.classList.toggle("active", isActive);
          if (isActive) activeThumbBtn = node;
        }
      } else {
        const existingByRel = new Map();
        for (const child of Array.from(strip.children)) {
          if (child.dataset && child.dataset.rel) {
            existingByRel.set(child.dataset.rel, child);
          }
        }
        const sFrag = document.createDocumentFragment();
        for (const qItem of stripSlice) {
          let tb = existingByRel.get(qItem.rel_path);
          if (!tb) {
            tb = document.createElement("button");
            tb.type = "button";
            tb.dataset.rel = qItem.rel_path;
            tb.title = qItem.rel_path;
            if (qItem.thumb_rel) {
              const im = document.createElement("img");
              im.loading = "lazy";
              im.decoding = "async";
              im.src = mediaUrl(qItem.thumb_rel);
              tb.appendChild(im);
            }
            tb.addEventListener("click", () => {
              activeItemRel = qItem.rel_path;
              renderOrganizer();
            });
          }
          const isActive = qItem.rel_path === currentItem.rel_path;
          tb.className = "film-thumb" + (isActive ? " active" : "");
          if (isActive) activeThumbBtn = tb;
          sFrag.appendChild(tb);
        }
        strip.replaceChildren(sFrag);
        lastFilmstripSignature = stripSig;
      }
      if (activeThumbBtn) {
        activeThumbBtn.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    } else {
      lastFilmstripSignature = "";
      strip.innerHTML = "";
      strip.classList.add("hidden");
    }

    // 3. Right Organize Pane
    el("orgEmptyState").classList.add("hidden");
    el("orgContent").classList.remove("hidden");

    const badge = el("orgBucketBadge");
    badge.classList.remove("hidden");
    badge.textContent = currentItem.bucket;

    const sizeKB = (Number(currentItem.file_size || 0) / 1024).toFixed(1);
    el("orgFileName").textContent = `${currentItem.rel_path}  (${queue.length} left · ${sizeKB} KB)`;
    el("orgReason").textContent = currentItem.reason || "No reasoning recorded.";

    const wdText =
      (currentItem.wd14_characters || [])
        .slice(0, 3)
        .map((x) => `${x[0]} (${Number(x[1]).toFixed(2)})`)
        .join(", ") || "none";
    const sigText =
      (currentItem.siglip_top3 || [])
        .slice(0, 3)
        .map((x) => `${x.folder} (${Number(x.score).toFixed(2)})`)
        .join(", ") || "none";
    el("orgSignals").innerHTML = `<div><b>WD14:</b> ${esc(wdText)}</div><div><b>SigLIP2:</b> ${esc(sigText)}</div>`;

    const folderInput = el("orgFolderInput");
    folderInput.value = currentItem.target_folder || "";
    syncOrgFolderDatalistAndBadge();

    const chips = el("orgChips");
    chips.innerHTML = "";
    for (const s of buildSuggestions(currentItem)) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "chip" + (s === folderInput.value.trim() ? " selected" : "");
      chip.textContent = s;
      chip.addEventListener("click", () => {
        folderInput.value = s;
        currentItem.target_folder = s;
        syncOrgFolderDatalistAndBadge();
        chips.querySelectorAll(".chip").forEach((c) => {
          c.classList.toggle("selected", c.textContent === s);
        });
      });
      chips.appendChild(chip);
    }

    const suggested = String(currentItem.target_folder || "").trim();
    const approveBtn = el("orgApproveBtn");
    approveBtn.disabled = !suggested;
    approveBtn.textContent = suggested
      ? `Approve & Move → ${suggested} (Enter)`
      : "Pick or Type a Folder Below";

    const moveAllBtn = el("orgMoveAllBtn");
    const movableCount = queue.filter((x) => String(x.target_folder || "").trim() !== "").length;
    moveAllBtn.disabled = movableCount === 0;
    moveAllBtn.textContent = `Move All in Collection (${movableCount})`;
  }

  // --- Albums & Grid Views ---
  function renderAlbumOverview(items) {
    const albumsGrid = el("albumsGrid");
    const grid = el("grid");
    const albumHeader = el("albumHeader");
    albumsGrid.classList.remove("hidden");
    grid.classList.add("hidden");
    albumHeader.classList.add("hidden");
    el("loadMoreWrap").classList.add("hidden");

    const albums = buildCollections(items, sortMode);
    albumsGrid.innerHTML = "";
    el("emptyState").classList.toggle("hidden", albums.length > 0);

    const frag = document.createDocumentFragment();
    for (const album of albums) {
      const card = document.createElement("article");
      card.className = "album-card";

      const thumbs = album.items.slice(0, 4);
      const collageClass =
        thumbs.length <= 1 ? "album-collage single" : thumbs.length === 2 ? "album-collage duo" : "album-collage";

      const breakdownParts = [];
      if (album.autoCount) breakdownParts.push(`${album.autoCount} auto`);
      if (album.newCount) breakdownParts.push(`${album.newCount} new`);
      if (album.reviewCount) breakdownParts.push(`${album.reviewCount} review`);
      const breakdown = breakdownParts.join(" • ") || `${album.count} items`;

      const collageHtml = thumbs
        .map((it) =>
          it.thumb_rel
            ? `<img loading="lazy" src="${esc(mediaUrl(it.thumb_rel))}" alt="">`
            : `<div class="preview-placeholder">${esc(it.rel_path)}</div>`
        )
        .join("");

      card.innerHTML = `
        <div class="${collageClass}" title="Open ${esc(album.title)} album">
          ${collageHtml}
          ${album.isNew ? '<span class="badge new">NEW FOLDER</span>' : ""}
        </div>
        <div class="album-info">
          <div class="album-title-row">
            <span class="album-name">${esc(album.title)}</span>
            <span class="album-count-pill">${album.count}</span>
          </div>
          <div class="album-meta">${esc(breakdown)}</div>
          <div class="album-actions">
            <button class="btn primary open-album-btn" type="button">Open Album (${album.count})</button>
            ${
              !album.isUnassigned
                ? `<button class="btn subtle move-album-btn" type="button">Move All</button>`
                : ""
            }
          </div>
        </div>
      `;

      const openFn = () => {
        openAlbumKey = album.key;
        visibleLimit = PAGE_SIZE;
        renderView();
        window.scrollTo({ top: 0, behavior: "smooth" });
      };
      card.querySelector(".album-collage").addEventListener("click", openFn);
      card.querySelector(".open-album-btn").addEventListener("click", openFn);
      const moveAllBtn = card.querySelector(".move-album-btn");
      if (moveAllBtn) {
        moveAllBtn.addEventListener("click", () =>
          executeBatchMoves(album.items, `album "${album.title}"`)
        );
      }
      frag.appendChild(card);
    }
    albumsGrid.appendChild(frag);
  }

  function renderCardsGrid(items) {
    const grid = el("grid");
    const sorted = sortItems(items);
    const slice = sorted.slice(0, visibleLimit);
    const existingSet = new Set(plan.existing_folders || []);

    grid.classList.remove("hidden");
    grid.innerHTML = "";
    el("emptyState").classList.toggle("hidden", sorted.length > 0);

    const remaining = sorted.length - slice.length;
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
          <div class="row"><b>WD14:</b> ${esc(wdText)}</div>
          <div class="row"><b>SigLIP2:</b> ${esc(sigText)}</div>
          <div class="chips"></div>
          <div class="move-bar">
            <input class="target-input" list="existing-folders" value="${esc(item.target_folder || "")}" placeholder="Pick or type folder..." />
            <button class="btn primary move-btn" type="button">Move</button>
            <button class="btn subtle other-btn" type="button" title="Move to another folder outside library">Other...</button>
            <button class="btn subtle skip-btn" type="button" title="Hide from list without moving">Skip</button>
          </div>
        </div>
      `;

      const thumbWrap = card.querySelector(".thumb-wrap");
      const newBadge = card.querySelector(".badge.new");
      const input = card.querySelector(".target-input");
      const moveBtn = card.querySelector(".move-btn");
      const otherBtn = card.querySelector(".other-btn");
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
          moveSingleItem(item, input.value, "primary", card);
        }
      });
      moveBtn.addEventListener("click", () =>
        moveSingleItem(item, input.value, "primary", card)
      );
      otherBtn.addEventListener("click", () => openElsewhereModal(item, card));
      skipBtn.addEventListener("click", () => handleDismiss(item, card));

      frag.appendChild(card);
    }
    grid.appendChild(frag);
  }

  function syncModeControls() {
    el("viewOrganizerBtn").classList.toggle("active", viewMode === "organizer");
    el("viewAlbumsBtn").classList.toggle("active", viewMode === "albums");
    el("viewGridBtn").classList.toggle("active", viewMode === "grid");
    el("rankSelect").value = rankMode;
    el("sortSelect").value = sortMode;
    el("orgSearchBox").value = searchText;
    el("searchBox").value = searchText;

    document.querySelectorAll(".mini-tab, .tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.bucket === activeBucket);
    });
  }

  function renderView() {
    syncModeControls();
    const isOrg = viewMode === "organizer";
    el("organizerWorkspace").classList.toggle("hidden", !isOrg);
    el("legacyControls").classList.toggle("hidden", isOrg);
    el("legacyMain").classList.toggle("hidden", isOrg);

    if (isOrg) {
      renderOrganizer();
      return;
    }

    const items = filteredItems();
    if (viewMode === "albums" && openAlbumKey === null) {
      renderAlbumOverview(items);
      return;
    }

    el("albumsGrid").classList.add("hidden");
    if (viewMode === "albums" && openAlbumKey !== null) {
      const albumItems = items.filter(
        (it) => (it._album || albumKeyForItem(it)) === openAlbumKey
      );
      const isUnassigned = openAlbumKey === UNASSIGNED_KEY;
      const title = isUnassigned ? "Unassigned / No Suggestion" : openAlbumKey;
      const existingSet = new Set(plan.existing_folders || []);
      const isNew = !isUnassigned && !existingSet.has(openAlbumKey);

      el("albumHeader").classList.remove("hidden");
      el("albumTitle").textContent = title;
      el("albumCountBadge").textContent = `${albumItems.length} item${albumItems.length === 1 ? "" : "s"}`;
      el("albumNewBadge").classList.toggle("hidden", !isNew);
      el("albumTargetInput").value = isUnassigned ? "" : openAlbumKey;
      el("albumMoveAllBtn").disabled = albumItems.every(
        (x) => !String(x.target_folder || "").trim()
      );
      renderCardsGrid(albumItems);
      return;
    }

    el("albumHeader").classList.add("hidden");
    renderCardsGrid(items);
  }

  async function loadPlanFromServer() {
    demoMode = false;
    try {
      const res = await fetch(`${apiBase}/api/plan`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      plan = data;
      stampAlbums(plan.items);
      setStatus("online", `Connected`);
      populateDatalists();
      updateHeaderCounts();
      renderView();
      pollScanStatusOnce();
    } catch (_err) {
      setStatus("offline", "Offline");
      el("statusTeal").textContent = "Companion offline";
    }
  }

  function stepOrganizerItem(delta) {
    const { queue, currentItem } = getOrganizerState();
    if (!queue.length || !currentItem) return;
    const idx = queue.findIndex((x) => x.rel_path === currentItem.rel_path);
    const nextIdx = (idx + delta + queue.length) % queue.length;
    activeItemRel = queue[nextIdx].rel_path;
    renderOrganizer();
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
      openAlbumKey = null;
      activeCollectionKey = null;
      activeItemRel = null;
      plan = buildDemoPlan();
      setStatus("demo", "Demo Mode");
      populateDatalists();
      updateHeaderCounts();
      renderView();
    });

    el("undoBtn").addEventListener("click", () => handleUndo(null));
    el("scanBtn").addEventListener("click", openScanModal);
    el("chunkMoveBtn").addEventListener("click", openChunkModal);

    // View mode switching
    el("viewOrganizerBtn").addEventListener("click", () => {
      viewMode = "organizer";
      localStorage.setItem("organizer_view_mode", viewMode);
      renderView();
    });
    el("viewAlbumsBtn").addEventListener("click", () => {
      viewMode = "albums";
      openAlbumKey = null;
      localStorage.setItem("organizer_view_mode", viewMode);
      renderView();
    });
    el("viewGridBtn").addEventListener("click", () => {
      viewMode = "grid";
      openAlbumKey = null;
      localStorage.setItem("organizer_view_mode", viewMode);
      renderView();
    });

    // Organizer cockpit controls
    el("rankSelect").addEventListener("change", (e) => {
      rankMode = e.target.value;
      localStorage.setItem("organizer_rank_mode", rankMode);
      renderOrganizer();
    });
    el("prevItemBtn").addEventListener("click", () => stepOrganizerItem(-1));
    el("nextItemBtn").addEventListener("click", () => stepOrganizerItem(1));
    el("orgRootSelect").addEventListener("change", syncOrgFolderDatalistAndBadge);
    el("orgFolderInput").addEventListener("input", syncOrgFolderDatalistAndBadge);
    el("orgFolderInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const { currentItem } = getOrganizerState();
        if (currentItem) {
          moveSingleItem(
            currentItem,
            el("orgFolderInput").value,
            el("orgRootSelect").value
          );
        }
      }
    });
    el("orgApproveBtn").addEventListener("click", () => {
      const { currentItem } = getOrganizerState();
      if (!currentItem) return;
      moveSingleItem(currentItem, currentItem.target_folder, "primary");
    });
    el("orgMoveCustomBtn").addEventListener("click", () => {
      const { currentItem } = getOrganizerState();
      if (!currentItem) return;
      moveSingleItem(
        currentItem,
        el("orgFolderInput").value,
        el("orgRootSelect").value
      );
    });
    el("orgMoveAllBtn").addEventListener("click", () => {
      const { activeCol, queue } = getOrganizerState();
      if (!activeCol || !queue.length) return;
      executeBatchMoves(
        queue,
        `collection "${activeCol.title}"`,
        el("orgRootSelect").value
      );
    });
    el("orgElsewhereBtn").addEventListener("click", () => {
      const { currentItem } = getOrganizerState();
      if (currentItem) openElsewhereModal(currentItem);
    });
    el("orgSkipBtn").addEventListener("click", () => {
      const { currentItem } = getOrganizerState();
      if (currentItem) handleDismiss(currentItem);
    });

    // Bucket tabs & search synced across Organizer / Albums / Grid
    document.querySelectorAll(".mini-tab, .tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeBucket = btn.dataset.bucket;
        openAlbumKey = null;
        activeCollectionKey = null;
        activeItemRel = null;
        visibleLimit = PAGE_SIZE;
        renderView();
      });
    });

    const onSearch = (e) => {
      searchText = e.target.value.trim();
      visibleLimit = PAGE_SIZE;
      renderView();
    };
    el("orgSearchBox").addEventListener("input", onSearch);
    el("searchBox").addEventListener("input", onSearch);

    el("sortSelect").addEventListener("change", (e) => {
      sortMode = e.target.value;
      localStorage.setItem("organizer_sort_mode", sortMode);
      visibleLimit = PAGE_SIZE;
      renderView();
    });

    el("moveVisibleBtn").addEventListener("click", () => {
      const items = filteredItems();
      if (viewMode === "albums" && openAlbumKey !== null) {
        const albumItems = items.filter(
          (it) => (it._album || albumKeyForItem(it)) === openAlbumKey
        );
        executeBatchMoves(albumItems, `album "${openAlbumKey}"`);
      } else if (viewMode === "albums") {
        executeBatchMoves(items, "all filtered items");
      } else {
        executeBatchMoves(sortItems(items).slice(0, visibleLimit), "visible items");
      }
    });

    // Album Detail Bar
    el("albumBackBtn").addEventListener("click", () => {
      openAlbumKey = null;
      visibleLimit = PAGE_SIZE;
      renderView();
    });
    el("albumRetargetBtn").addEventListener("click", () => {
      if (openAlbumKey === null) return;
      const newTarget = el("albumTargetInput").value.trim();
      const items = filteredItems().filter(
        (it) => (it._album || albumKeyForItem(it)) === openAlbumKey
      );
      const nextKey = newTarget || UNASSIGNED_KEY;
      for (const it of items) {
        it.target_folder = newTarget;
        it._album = nextKey;
      }
      openAlbumKey = nextKey;
      updateHeaderCounts();
      renderView();
      showToast(
        newTarget
          ? `Updated ${items.length} item(s) target → ${newTarget}`
          : `Cleared target on ${items.length} item(s)`
      );
    });
    el("albumMoveAllBtn").addEventListener("click", () => {
      if (openAlbumKey === null) return;
      const albumItems = filteredItems().filter(
        (it) => (it._album || albumKeyForItem(it)) === openAlbumKey
      );
      executeBatchMoves(albumItems, `album "${openAlbumKey}"`);
    });

    // Scan Modal
    el("scanCloseBtn").addEventListener("click", closeScanModal);
    el("scanBackdrop").addEventListener("click", closeScanModal);
    el("browseSourceBtn").addEventListener("click", () =>
      openFolderBrowser(el("scanSourceInput"))
    );
    el("browsePicturesBtn").addEventListener("click", () =>
      openFolderBrowser(el("scanPicturesInput"))
    );
    el("browseSecondaryBtn").addEventListener("click", () =>
      openFolderBrowser(el("scanSecondaryInput"))
    );
    el("browserDrivesBtn").addEventListener("click", () =>
      browseInto("", scanBrowserConfig())
    );
    el("browserUpBtn").addEventListener("click", () =>
      browseInto(browserParentPath, scanBrowserConfig())
    );
    el("browserUseBtn").addEventListener("click", () => {
      if (browserTargetInput && browserCurrentPath) {
        browserTargetInput.value = browserCurrentPath;
      }
      el("folderBrowser").classList.add("hidden");
    });
    el("saveFoldersBtn").addEventListener("click", handleSaveFolders);
    el("startScanBtn").addEventListener("click", handleStartScan);

    // Chunk File Picker Modal
    el("chunkCloseBtn").addEventListener("click", closeChunkModal);
    el("chunkBackdrop").addEventListener("click", closeChunkModal);
    el("chunkSearchInput").addEventListener("input", renderChunkList);
    el("chunkSelectAllBtn").addEventListener("click", () => {
      const q = el("chunkSearchInput").value.trim().toLowerCase();
      for (const it of (plan.items || []).filter(
        (x) => !q || x.rel_path.toLowerCase().includes(q)
      ).slice(0, 150)) {
        chunkSelected.add(it.rel_path);
      }
      renderChunkList();
    });
    el("chunkClearBtn").addEventListener("click", () => {
      chunkSelected.clear();
      renderChunkList();
    });
    el("chunkRootSelect").addEventListener("change", (e) => {
      const v = e.target.value;
      el("chunkSubfolderGroup").classList.toggle("hidden", v === "elsewhere");
      el("chunkElsewhereGroup").classList.toggle("hidden", v !== "elsewhere");
      el("chunkFolderInput").setAttribute(
        "list",
        v === "secondary" ? "secondary-folders" : "existing-folders"
      );
    });
    el("chunkConfirmBtn").addEventListener("click", handleConfirmChunkMove);

    // Move Elsewhere Modal
    el("elsewhereCloseBtn").addEventListener("click", closeElsewhereModal);
    el("elsewhereBackdrop").addEventListener("click", closeElsewhereModal);
    el("elsewhereBrowseBtn").addEventListener("click", () => {
      if (demoMode) {
        showToast("Browsing folders requires the local companion server.", { error: true });
        return;
      }
      el("elsewhereBrowser").classList.remove("hidden");
      browseInto(el("elsewherePathInput").value.trim(), elsewhereBrowserConfig());
    });
    el("elsewhereDrivesBtn").addEventListener("click", () =>
      browseInto("", elsewhereBrowserConfig())
    );
    el("elsewhereUpBtn").addEventListener("click", () =>
      browseInto(elsewhereParentPath, elsewhereBrowserConfig())
    );
    el("elsewhereUseBtn").addEventListener("click", () => {
      if (elsewhereCurrentPath) {
        el("elsewherePathInput").value = elsewhereCurrentPath;
      }
      el("elsewhereBrowser").classList.add("hidden");
    });
    el("elsewhereConfirmBtn").addEventListener("click", handleConfirmElsewhere);

    el("loadMoreBtn").addEventListener("click", () => {
      visibleLimit += PAGE_SIZE;
      renderView();
    });

    el("modalCloseBtn").addEventListener("click", closeLightbox);
    el("modalBackdrop").addEventListener("click", closeLightbox);

    // Global Keyboard Shortcuts
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeLightbox();
        closeScanModal();
        closeElsewhereModal();
        closeChunkModal();
        return;
      }
      const anyModalOpen =
        !el("lightboxModal").classList.contains("hidden") ||
        !el("scanModal").classList.contains("hidden") ||
        !el("elsewhereModal").classList.contains("hidden") ||
        !el("chunkMoveModal").classList.contains("hidden");
      if (anyModalOpen) return;

      const tag = document.activeElement?.tagName;
      const isTyping = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !isTyping) {
        e.preventDefault();
        handleUndo(null);
        return;
      }

      if (viewMode === "organizer") {
        if (e.key === "ArrowRight" && !isTyping) {
          e.preventDefault();
          stepOrganizerItem(1);
        } else if (e.key === "ArrowLeft" && !isTyping) {
          e.preventDefault();
          stepOrganizerItem(-1);
        } else if (e.key === "Enter" && !isTyping) {
          const { currentItem } = getOrganizerState();
          if (currentItem && currentItem.target_folder) {
            e.preventDefault();
            moveSingleItem(currentItem, currentItem.target_folder, "primary");
          }
        }
      }
    });
  }

  wireEvents();
  loadPlanFromServer();
})();
