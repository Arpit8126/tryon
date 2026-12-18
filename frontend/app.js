(() => {
  "use strict";

  localStorage.removeItem("tryon_gender");

  const state = {
    gender: null,
    mode: "upper",
    personFile: null,
    personDataUrl: null,
    garments: {
      upper: { file: null, imageUrl: null, gallery: [], activeAngle: 0, sourceUrl: "", title: "", store: "", fit: "regular", photoType: "flat-lay", rationale: "" },
      lower: { file: null, imageUrl: null, gallery: [], activeAngle: 0, sourceUrl: "", title: "", store: "", fit: "regular", photoType: "flat-lay", rationale: "" },
      dress: { file: null, imageUrl: null, gallery: [], activeAngle: 0, sourceUrl: "", title: "", store: "", fit: "regular", photoType: "flat-lay", rationale: "" },
    },
    engine: localStorage.getItem("tryon_engine") || "auto",
    hfToken: localStorage.getItem("tryon_hf_token") || "",
    klingKey: localStorage.getItem("tryon_kling_key") || "",
    apiBaseUrl: localStorage.getItem("tryon_api_base") || "",
    resultView: "slider",
    currentResult: null,
    showingStage1: false,
    history: [],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const DEFAULT_REMOTE_API = "https://tryon-okj5.onrender.com";

  const isNativeApp = Boolean(
    window.Capacitor?.isNativePlatform?.() ||
      window.location.protocol === "capacitor:" ||
      (window.location.hostname === "localhost" && !window.location.port)
  );

  if (isNativeApp && !localStorage.getItem("tryon_api_base")) {
    state.apiBaseUrl = DEFAULT_REMOTE_API;
  }

  function apiUrl(path) {
    const base = (state.apiBaseUrl || "").trim().replace(/\/+$/, "");
    return base ? `${base}${path}` : path;
  }

  function refreshNativeServerBanner() {
    const banner = $("#native-server-banner");
    if (!banner) return;
    const needsServer = isNativeApp && !(state.apiBaseUrl || "").trim();
    banner.classList.toggle("hidden", !needsServer);
  }

  refreshNativeServerBanner();

  // Wake up Render server in background immediately on app open
  fetch(apiUrl("/api/health")).catch(() => {});

  if ("serviceWorker" in navigator && window.location.protocol.startsWith("http") && !isNativeApp) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }

  let deferredInstallPrompt = null;
  const installBtn = $("#install-pwa-btn");
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    installBtn?.classList.remove("hidden");
  });
  installBtn?.addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    installBtn.classList.add("hidden");
  });

  const gateEl = $("#gender-gate");
  const shellEl = $("#app-shell");
  const subtitleEl = $("#studio-subtitle");
  const dressTabLabel = $("#dress-tab-label");
  const dressSlotLabel = $("#dress-slot-label");
  const dressSlotHint = $("#dress-slot-hint");

  function applyGenderTheme(gender, enterApp = true) {
    state.gender = gender;
    document.documentElement.setAttribute("data-theme", gender);

    $$(".switch-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.gender === gender);
    });

    if (gender === "women") {
      subtitleEl.textContent = "Women's Atelier";
      dressTabLabel.textContent = "Full Dress";
      dressSlotLabel.textContent = "Full Dress / One-Piece";
      dressSlotHint.textContent = "Dresses, Gowns, Jumpsuits, Sarees, Co-ords";
    } else {
      subtitleEl.textContent = "Men's Studio";
      dressTabLabel.textContent = "Full Set";
      dressSlotLabel.textContent = "Full Outfit / Suit / Co-ord";
      dressSlotHint.textContent = "Suits, Tracksuits, Kurta Sets, Co-ords";
    }

    if (enterApp) {
      gateEl.classList.add("hidden");
      shellEl.classList.remove("hidden");
    }
    updateBrainPlanSummary();
  }

  $$("[data-select-gender]").forEach((btn) => {
    btn.addEventListener("click", () => applyGenderTheme(btn.dataset.selectGender, true));
  });
  $$(".switch-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyGenderTheme(btn.dataset.gender, true));
  });
  $("#home-gate-btn").addEventListener("click", () => {
    shellEl.classList.add("hidden");
    gateEl.classList.remove("hidden");
  });

  function setMode(mode) {
    state.mode = mode;
    $$(".mode-tab").forEach((t) => t.classList.toggle("active", t.dataset.mode === mode));
    $('.garment-card[data-slot="upper"]').classList.toggle("hidden", !(mode === "upper" || mode === "combo"));
    $('.garment-card[data-slot="lower"]').classList.toggle("hidden", !(mode === "lower" || mode === "combo"));
    $('.garment-card[data-slot="dress"]').classList.toggle("hidden", mode !== "dress");
    updateBrainPlanSummary();
  }

  $$(".mode-tab").forEach((tab) => {
    tab.addEventListener("click", () => setMode(tab.dataset.mode));
  });

  // Person Upload
  const dropzone = $("#person-dropzone");
  const personInput = $("#person-file-input");
  const personEmpty = $("#person-empty-state");
  const personWrap = $("#person-preview-wrap");
  const personImg = $("#person-preview-img");

  function setPersonFile(file) {
    if (!file || !file.type.startsWith("image/")) return;
    state.personFile = file;
    const reader = new FileReader();
    reader.onload = (e) => {
      state.personDataUrl = e.target.result;
      personImg.src = state.personDataUrl;
      personEmpty.classList.add("hidden");
      personWrap.classList.remove("hidden");
    };
    reader.readAsDataURL(file);
  }

  dropzone.addEventListener("click", () => personInput.click());
  $("#change-person-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    personInput.click();
  });
  personInput.addEventListener("change", (e) => {
    if (e.target.files?.[0]) setPersonFile(e.target.files[0]);
  });
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    if (e.dataTransfer.files?.[0]) setPersonFile(e.dataTransfer.files[0]);
  });

  document.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items || [];
    for (const item of items) {
      if (item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file && !state.personFile) setPersonFile(file);
        break;
      }
    }
  });

  // Garment Slots + Multi-Angle Gallery
  function renderSlotAngles(slot) {
    const g = state.garments[slot];
    const wrap = $(`[data-angles-wrap="${slot}"]`);
    const strip = $(`[data-angles="${slot}"]`);
    const countEl = $(`[data-angle-count="${slot}"]`);

    if (!g.gallery || g.gallery.length <= 1) {
      wrap.classList.add("hidden");
      strip.innerHTML = "";
      return;
    }

    wrap.classList.remove("hidden");
    countEl.textContent = `${g.gallery.length} angles`;
    strip.innerHTML = "";

    g.gallery.forEach((item, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "angle-thumb-btn" + (idx === g.activeAngle ? " active" : "");
      btn.title = `Select Angle ${idx + 1} (${item.photo_type})`;

      const img = document.createElement("img");
      img.src = item.data_url;
      img.alt = `Angle ${idx + 1}`;
      btn.appendChild(img);

      const badge = document.createElement("span");
      badge.className = "angle-badge";
      badge.textContent = `${idx + 1}`;
      btn.appendChild(badge);

      btn.addEventListener("click", () => {
        g.activeAngle = idx;
        g.imageUrl = item.data_url;
        g.photoType = item.photo_type || g.photoType;
        renderSlotPreview(slot);
      });
      strip.appendChild(btn);
    });
  }

  function renderSlotPreview(slot) {
    const g = state.garments[slot];
    const previewWrap = $(`[data-preview="${slot}"]`);
    const thumb = $(`[data-thumb="${slot}"]`);
    const storeEl = $(`[data-store="${slot}"]`);
    const titleEl = $(`[data-title="${slot}"]`);
    const rationaleEl = $(`[data-rationale="${slot}"]`);

    if (!g.imageUrl && !g.file) {
      previewWrap.classList.add("hidden");
      return;
    }

    thumb.src = g.imageUrl;
    storeEl.textContent = g.store || "Cloth";
    titleEl.textContent = g.title || "Uploaded Garment";
    rationaleEl.textContent = g.rationale || `Fit: ${g.fit} • Shot: ${g.photoType}`;

    $$(`[data-fit-pills="${slot}"] button`).forEach((b) => {
      b.classList.toggle("active", b.dataset.fit === g.fit);
    });
    $$(`[data-photo-pills="${slot}"] button`).forEach((b) => {
      b.classList.toggle("active", b.dataset.photo === g.photoType);
    });

    renderSlotAngles(slot);
    previewWrap.classList.remove("hidden");
    updateBrainPlanSummary();
  }

  function clearSlot(slot) {
    state.garments[slot] = {
      file: null,
      imageUrl: null,
      gallery: [],
      activeAngle: 0,
      sourceUrl: "",
      title: "",
      store: "",
      fit: "regular",
      photoType: "flat-lay",
      rationale: "",
    };
    $(`[data-url-input="${slot}"]`).value = "";
    $(`[data-status="${slot}"]`).textContent = "";
    hideSlotAlert(slot);
    renderSlotPreview(slot);
    updateBrainPlanSummary();
  }

  function showSlotAlert(slot, message, actionLabel = null, onAction = null) {
    const alertBox = $(`[data-alert="${slot}"]`);
    alertBox.innerHTML = "";
    const span = document.createElement("span");
    span.textContent = message;
    alertBox.appendChild(span);
    if (actionLabel && onAction) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = actionLabel;
      btn.addEventListener("click", onAction);
      alertBox.appendChild(btn);
    }
    alertBox.classList.remove("hidden");
  }

  function hideSlotAlert(slot) {
    const alertBox = $(`[data-alert="${slot}"]`);
    alertBox.classList.add("hidden");
    alertBox.innerHTML = "";
  }

  async function fetchProductLink(slot) {
    const urlInput = $(`[data-url-input="${slot}"]`);
    const statusEl = $(`[data-status="${slot}"]`);
    const fetchBtn = $(`[data-fetch-btn="${slot}"]`);
    const rawUrl = urlInput.value.trim();

    if (!rawUrl) {
      statusEl.textContent = "Paste a store URL first";
      return;
    }

    hideSlotAlert(slot);
    fetchBtn.disabled = true;
    fetchBtn.textContent = "...";
    statusEl.textContent = "Fetching all product angles...";

    try {
      const res = await fetch(apiUrl("/api/extract-product"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: rawUrl, expected_slot: slot }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Failed to inspect link");

      const prod = data.product;
      const analysis = data.analysis;
      const gallery = data.gallery || [];

      if (prod.blocked_reason || (!gallery.length && !data.image_data_url)) {
        statusEl.textContent = "Store blocked preview";
        showSlotAlert(
          slot,
          prod.blocked_reason || "Store did not expose product images. Upload a screenshot of the cloth instead."
        );
        return;
      }

      state.garments[slot] = {
        file: null,
        imageUrl: gallery[0]?.data_url || data.image_data_url,
        gallery,
        activeAngle: 0,
        sourceUrl: prod.resolved_url || rawUrl,
        title: prod.title || `${prod.source_store} Garment`,
        store: prod.source_store,
        fit: analysis.fit,
        photoType: gallery[0]?.photo_type || analysis.photo_type,
        rationale: analysis.fit_rationale,
      };
      statusEl.textContent = gallery.length > 1
        ? `Fetched ${gallery.length} angles (${analysis.fit} fit)`
        : `Ready (${analysis.fit} • ${analysis.photo_type})`;
      renderSlotPreview(slot);

      if (data.slot_mismatch && data.suggested_slot) {
        const target = data.suggested_slot;
        const labelMap = { upper: "Upper Cloth", lower: "Lower Cloth", dress: "Full Dress" };
        showSlotAlert(
          slot,
          `Brain noticed this looks like ${labelMap[target]}. Move it there?`,
          `Move to ${labelMap[target]}`,
          () => {
            state.garments[target] = { ...state.garments[slot] };
            $(`[data-url-input="${target}"]`).value = rawUrl;
            clearSlot(slot);
            if (target === "lower" && state.mode === "upper") setMode("lower");
            else if (target === "upper" && state.mode === "lower") setMode("upper");
            else if (target === "dress") setMode("dress");
            renderSlotPreview(target);
          }
        );
      }
    } catch (err) {
      statusEl.textContent = "Link fetch error";
      showSlotAlert(slot, err.message);
    } finally {
      fetchBtn.disabled = false;
      fetchBtn.textContent = "Fetch";
    }
  }

  async function uploadGarmentFile(slot, file) {
    if (!file || !file.type.startsWith("image/")) return;
    const statusEl = $(`[data-status="${slot}"]`);
    hideSlotAlert(slot);
    statusEl.textContent = "Analyzing garment...";

    const fd = new FormData();
    fd.append("image", file);
    fd.append("title", file.name);
    fd.append("expected_slot", slot);

    try {
      const res = await fetch(apiUrl("/api/analyze-garment"), { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not analyze image");

      state.garments[slot] = {
        file,
        imageUrl: data.image_data_url,
        gallery: data.gallery || [],
        activeAngle: 0,
        sourceUrl: "",
        title: file.name.replace(/\.[^.]+$/, ""),
        store: "Uploaded",
        fit: data.analysis.fit,
        photoType: data.analysis.photo_type,
        rationale: data.analysis.fit_rationale,
      };
      statusEl.textContent = `Ready (${data.analysis.photo_type})`;
      renderSlotPreview(slot);
    } catch (err) {
      statusEl.textContent = "Upload error";
      showSlotAlert(slot, err.message);
    }
  }

  ["upper", "lower", "dress"].forEach((slot) => {
    $(`[data-fetch-btn="${slot}"]`).addEventListener("click", () => fetchProductLink(slot));
    $(`[data-url-input="${slot}"]`).addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        fetchProductLink(slot);
      }
    });
    $(`[data-file-input="${slot}"]`).addEventListener("change", (e) => {
      if (e.target.files?.[0]) uploadGarmentFile(slot, e.target.files[0]);
    });
    $(`[data-clear="${slot}"]`).addEventListener("click", () => clearSlot(slot));

    $$(`[data-fit-pills="${slot}"] button`).forEach((btn) => {
      btn.addEventListener("click", () => {
        state.garments[slot].fit = btn.dataset.fit;
        state.garments[slot].rationale = `Fit Brain locked to '${btn.dataset.fit}' silhouette`;
        renderSlotPreview(slot);
      });
    });

    $$(`[data-photo-pills="${slot}"] button`).forEach((btn) => {
      btn.addEventListener("click", () => {
        state.garments[slot].photoType = btn.dataset.photo;
        renderSlotPreview(slot);
      });
    });
  });

  function updateBrainPlanSummary() {
    const el = $("#brain-plan-text");
    const u = state.garments.upper;
    const l = state.garments.lower;
    const d = state.garments.dress;

    if (state.mode === "upper") {
      el.innerHTML = `Mode: <strong>Upper Cloth Only</strong> (${u.fit} fit) — Only your upper wear changes. Your current <strong>lower wear</strong>, face &amp; body stay untouched.`;
    } else if (state.mode === "lower") {
      el.innerHTML = `Mode: <strong>Lower Cloth Only</strong> (${l.fit} fit) — Only your lower wear changes. Your current <strong>upper wear</strong>, face &amp; body stay untouched.`;
    } else if (state.mode === "combo") {
      el.innerHTML = `Mode: <strong>Upper + Lower Combo</strong> — Stage 1 drapes upper (${u.fit}), Stage 2 drapes lower (${l.fit}) while preserving your new top, face &amp; body.`;
    } else {
      el.innerHTML = `Mode: <strong>${state.gender === "men" ? "Full Set" : "Full Dress"}</strong> (${d.fit} fit) — Replaces full outfit while keeping your face, hair &amp; body proportions real.`;
    }
  }

  const runBtn = $("#run-tryon-btn");
  const errorBox = $("#tryon-error-box");

  function appendGarmentToFormData(fd, prefix, slotData) {
    if (slotData.file) {
      fd.append(`${prefix}_image`, slotData.file);
    } else if (slotData.imageUrl) {
      fd.append(`${prefix}_image_url`, slotData.imageUrl);
    }
    if (slotData.sourceUrl) fd.append(`${prefix}_source_url`, slotData.sourceUrl);
    fd.append(`${prefix}_title`, slotData.title || "");
    fd.append(`${prefix}_fit`, slotData.fit || "regular");
    fd.append(`${prefix}_photo_type`, slotData.photoType || "flat-lay");
  }

  runBtn.addEventListener("click", async () => {
    errorBox.classList.add("hidden");
    errorBox.textContent = "";

    if (!state.personFile) {
      errorBox.textContent = "Please upload your photo in Step 01 first.";
      errorBox.classList.remove("hidden");
      return;
    }

    if (state.mode === "upper" && !state.garments.upper.imageUrl && !state.garments.upper.file) {
      errorBox.textContent = "Please paste a product link or upload an upper cloth image.";
      errorBox.classList.remove("hidden");
      return;
    }
    if (state.mode === "lower" && !state.garments.lower.imageUrl && !state.garments.lower.file) {
      errorBox.textContent = "Please paste a product link or upload a lower cloth image.";
      errorBox.classList.remove("hidden");
      return;
    }
    if (state.mode === "dress" && !state.garments.dress.imageUrl && !state.garments.dress.file) {
      errorBox.textContent = "Please paste a product link or upload a full dress/set image.";
      errorBox.classList.remove("hidden");
      return;
    }
    if (
      state.mode === "combo" &&
      ((!state.garments.upper.imageUrl && !state.garments.upper.file) ||
        (!state.garments.lower.imageUrl && !state.garments.lower.file))
    ) {
      errorBox.textContent = "Combo mode needs both an Upper Cloth and a Lower Cloth.";
      errorBox.classList.remove("hidden");
      return;
    }

    const fd = new FormData();
    fd.append("person_image", state.personFile);
    fd.append("mode", state.mode);
    fd.append("engine", state.engine);
    fd.append("seed", "42");
    if (state.hfToken) fd.append("hf_token", state.hfToken);
    if (state.klingKey) fd.append("kling_key", state.klingKey);

    if (state.mode === "upper" || state.mode === "combo") appendGarmentToFormData(fd, "upper", state.garments.upper);
    if (state.mode === "lower" || state.mode === "combo") appendGarmentToFormData(fd, "lower", state.garments.lower);
    if (state.mode === "dress") appendGarmentToFormData(fd, "dress", state.garments.dress);

    runBtn.disabled = true;
    $("#run-btn-label").textContent = "Tailoring in Mirror...";
    $("#mirror-placeholder").classList.add("hidden");
    $("#mirror-loading").classList.remove("hidden");
    $("#loading-title").textContent =
      state.mode === "combo" ? "Running 2-Stage Outfit Tailoring..." : "Tailoring your realistic fit...";
    $("#loading-sub").textContent =
      state.mode === "combo"
        ? "Stage 1: Upper garment • Stage 2: Lower garment (~30–60s on free GPU)"
        : "Preserving face, body contours & untouched clothing (~15–35s)";

    try {
      const res = await fetch(apiUrl("/api/try-on"), { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Try On generation failed");

      const entry = {
        id: Date.now(),
        beforeUrl: state.personDataUrl,
        resultUrl: data.result_image,
        intermediateUrl: data.intermediate_image || null,
        engines: data.engines_used || [],
        elapsed: data.elapsed_sec,
        mode: state.mode,
      };
      state.currentResult = entry;
      state.showingStage1 = false;
      state.history.unshift(entry);
      renderMirrorResult(entry);
      renderHistoryStrip();
    } catch (err) {
      errorBox.textContent = err.message;
      errorBox.classList.remove("hidden");
      if (!state.currentResult) $("#mirror-placeholder").classList.remove("hidden");
    } finally {
      $("#mirror-loading").classList.add("hidden");
      runBtn.disabled = false;
      $("#run-btn-label").textContent = "✦ Try It On Now";
    }
  });

  function renderMirrorResult(entry) {
    const activeAfter = state.showingStage1 && entry.intermediateUrl ? entry.intermediateUrl : entry.resultUrl;
    $("#mirror-placeholder").classList.add("hidden");
    $("#mirror-actions").classList.remove("hidden");
    $("#mirror-download-bar").classList.remove("hidden");
    $("#save-toast").classList.add("hidden");
    $("#result-meta-bar").classList.remove("hidden");

    $("#compare-before-img").src = entry.beforeUrl;
    $("#compare-after-img").src = activeAfter;
    $("#single-result-img").src = activeAfter;
    $("#split-before-img").src = entry.beforeUrl;
    $("#split-after-img").src = activeAfter;
    $("#result-engine-info").textContent = `Engine: ${entry.engines.join(" → ")} • ${entry.elapsed}s`;

    const stage1Btn = $("#view-stage1-btn");
    if (entry.intermediateUrl) {
      stage1Btn.classList.remove("hidden");
      stage1Btn.textContent = state.showingStage1 ? "View Final (Upper + Lower)" : "View Stage 1 (Top Only)";
    } else {
      stage1Btn.classList.add("hidden");
    }
    setResultView(state.resultView);
  }

  function setResultView(view) {
    state.resultView = view;
    $$("[data-view]").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $("#compare-slider-wrap").classList.toggle("hidden", view !== "slider");
    $("#single-result-wrap").classList.toggle("hidden", view !== "result");
    $("#split-result-wrap").classList.toggle("hidden", view !== "split");
  }

  $$("[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => setResultView(btn.dataset.view));
  });

  $("#view-stage1-btn").addEventListener("click", () => {
    if (!state.currentResult) return;
    state.showingStage1 = !state.showingStage1;
    renderMirrorResult(state.currentResult);
  });

  function showSaveToast(msg) {
    const toast = $("#save-toast");
    toast.textContent = msg;
    toast.classList.remove("hidden");
  }

  function getActiveResultDataUrl() {
    if (!state.currentResult) return null;
    return state.showingStage1 && state.currentResult.intermediateUrl
      ? state.currentResult.intermediateUrl
      : state.currentResult.resultUrl;
  }

  $("#download-result-btn").addEventListener("click", async () => {
    const activeAfter = getActiveResultDataUrl();
    if (!activeAfter) return;

    const filename = `try-on-${Date.now()}.png`;
    const nativePlugin = window.Capacitor?.Plugins?.TryOnNative;

    if (isNativeApp && nativePlugin) {
      try {
        const res = await nativePlugin.saveImage({ data: activeAfter, filename });
        showSaveToast(`Saved to Gallery (${res.savedTo || "Pictures/Try On"})!`);
        return;
      } catch (err) {
        errorBox.textContent = `Gallery save failed: ${err?.message || err}`;
        errorBox.classList.remove("hidden");
        return;
      }
    }

    // Web browser direct download
    const a = document.createElement("a");
    a.href = activeAfter;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    showSaveToast("Image download started!");
  });

  $("#share-result-btn").addEventListener("click", async () => {
    const activeAfter = getActiveResultDataUrl();
    if (!activeAfter) return;

    const fsPlugin = window.Capacitor?.Plugins?.Filesystem;
    const sharePlugin = window.Capacitor?.Plugins?.Share;
    const filename = `try-on-${Date.now()}.png`;

    if (isNativeApp && fsPlugin && sharePlugin) {
      try {
        const base64Data = activeAfter.includes(",") ? activeAfter.split(",", 2)[1] : activeAfter;
        const saved = await fsPlugin.writeFile({
          path: filename,
          data: base64Data,
          directory: "CACHE",
        });
        await sharePlugin.share({
          title: "My Try On Look",
          files: [saved.uri],
          dialogTitle: "Share your Try On look",
        });
        return;
      } catch (err) {
        errorBox.textContent = `Could not share image: ${err?.message || err}`;
        errorBox.classList.remove("hidden");
        return;
      }
    }

    if (navigator.share) {
      try {
        const blob = await (await fetch(activeAfter)).blob();
        const file = new File([blob], filename, { type: "image/png" });
        await navigator.share({ title: "My Try On Look", files: [file] });
      } catch (_) {}
    } else {
      showSaveToast("Use Download Image to save and share from your device.");
    }
  });

  function renderHistoryStrip() {
    const wrap = $("#history-strip-wrap");
    const strip = $("#history-strip");
    if (!state.history.length) {
      wrap.classList.add("hidden");
      return;
    }
    wrap.classList.remove("hidden");
    strip.innerHTML = "";
    state.history.slice(0, 10).forEach((item) => {
      const img = document.createElement("img");
      img.src = item.resultUrl;
      img.className = "history-thumb" + (state.currentResult?.id === item.id ? " active" : "");
      img.title = `${item.mode.toUpperCase()} • ${item.engines.join(" → ")}`;
      img.addEventListener("click", () => {
        state.currentResult = item;
        state.showingStage1 = false;
        renderMirrorResult(item);
        renderHistoryStrip();
      });
      strip.appendChild(img);
    });
  }

  const sliderWrap = $("#compare-slider-wrap");
  const afterLayer = $("#compare-after-layer");
  const handle = $("#compare-handle");
  let dragging = false;

  function updateSliderAt(clientX) {
    const rect = sliderWrap.getBoundingClientRect();
    if (!rect.width) return;
    let pct = ((clientX - rect.left) / rect.width) * 100;
    pct = Math.max(2, Math.min(98, pct));
    afterLayer.style.clipPath = `inset(0 0 0 ${pct}%)`;
    handle.style.left = `${pct}%`;
  }

  sliderWrap.addEventListener("pointerdown", (e) => {
    dragging = true;
    sliderWrap.setPointerCapture(e.pointerId);
    updateSliderAt(e.clientX);
  });
  sliderWrap.addEventListener("pointermove", (e) => {
    if (dragging) updateSliderAt(e.clientX);
  });
  sliderWrap.addEventListener("pointerup", () => {
    dragging = false;
  });

  const modal = $("#settings-modal");
  const engineSelect = $("#engine-select");
  const hfInput = $("#hf-token-input");
  const klingInput = $("#kling-key-input");
  const apiBaseInput = $("#api-base-input");
  const serverTestStatus = $("#server-test-status");

  function refreshEngineBadge() {
    const labels = {
      auto: "Auto Free AI",
      fashn: "FASHN v1.5 (Free)",
      ootd: "OOTDiffusion (Free)",
      idm: "IDM-VTON (Free)",
      kling: "Kling API (BYOK)",
    };
    $("#active-engine-badge span:last-child").textContent = labels[state.engine] || "Auto Free AI";
  }

  refreshEngineBadge();

  function openSettingsModal() {
    engineSelect.value = state.engine;
    hfInput.value = state.hfToken;
    klingInput.value = state.klingKey;
    apiBaseInput.value = state.apiBaseUrl;
    modal.classList.remove("hidden");
  }

  $("#open-settings-btn").addEventListener("click", openSettingsModal);
  $("#banner-open-settings")?.addEventListener("click", openSettingsModal);

  $("#test-server-btn")?.addEventListener("click", async () => {
    const candidate = apiBaseInput.value.trim().replace(/\/+$/, "");
    const target = candidate ? `${candidate}/api/health` : "/api/health";
    serverTestStatus.textContent = `Checking ${target}...`;
    try {
      const r = await fetch(target);
      const data = await r.json();
      if (r.ok && data.status === "ok") {
        serverTestStatus.textContent = `Connected to ${data.app} backend successfully!`;
      } else {
        serverTestStatus.textContent = `Server responded with HTTP ${r.status}.`;
      }
    } catch (err) {
      serverTestStatus.textContent = `Could not reach server (${err.message}). Make sure your Render URL is live.`;
    }
  });

  $("#close-settings-btn").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.add("hidden");
  });

  $("#save-settings-btn").addEventListener("click", () => {
    state.engine = engineSelect.value;
    state.hfToken = hfInput.value.trim();
    state.klingKey = klingInput.value.trim();
    state.apiBaseUrl = apiBaseInput.value.trim().replace(/\/+$/, "");
    localStorage.setItem("tryon_engine", state.engine);
    localStorage.setItem("tryon_hf_token", state.hfToken);
    localStorage.setItem("tryon_kling_key", state.klingKey);
    localStorage.setItem("tryon_api_base", state.apiBaseUrl);
    refreshEngineBadge();
    refreshNativeServerBanner();
    modal.classList.add("hidden");
  });
})();
