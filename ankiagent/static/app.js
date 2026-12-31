// Anki Agent — minimal vanilla JS client.

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const state = {
  mode: "fast",
  model: "",               // selected model, captured separately for each request
  effort: undefined,
  query: "",
  activeTags: new Set(),   // holds full hierarchical tag strings (exact-match)
  lastReq: 0,
  tutorMessages: [],
  tutorUsage: null,
  tutorPending: false,
  tutorAbort: null,        // cancels a request when its conversation is discarded
  tutorLive: null,         // partial output; only completed answers enter history
  searchAbort: null,
  searchDebug: null,
  searchThinkingOpen: false,
  deck: "",                // selected deck/subdeck path ("" = whole index)
  aiAssist: false,         // Search mode: route through the AI planner
  deep: false,             // Search mode: route through Deep AI search
  deepIntent: "",          // the intent the current Deep run is screening
  deepRefinements: [],     // user narrowing details added during clarify
  byId: false,
  selected: new Set(),
  pageIds: [],
  lastIds: [],             // Anki note ids of the current result set (bulk Anki search)
};

const VALID_MODES = new Set(["fast", "tutor"]);
const isChat = (mode) => mode === "tutor";
const TUTOR_UI = {
  placeholder: "Message the tutor…  (Enter to send, Shift+Enter for newline)",
  emptyTitle: "Ask the tutor anything",
  emptySub: "Ask a question about your deck. Click a citation to see the original card.",
};

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

async function boot() {
  // Respect ?mode=fast or ?mode=tutor on page load.
  const qs = new URLSearchParams(window.location.search || "");
  const initialMode = qs.get("mode");
  if (initialMode && VALID_MODES.has(initialMode)) {
    state.mode = initialMode;
  }
  restoreChatHistory();

  bindUi();
  applyModeUi();           // apply body class + active mode button
  updatePlaceholder();

  if (isChat(state.mode)) {
    renderTutor();
  }

  // The launcher applies the history preference on hide. Do not wrap
  // window.resetTutor: it shares the resetTutor binding in this classic script.
  window.handleChatWindowClose = handleChatWindowClose;

  await Promise.all([loadStats(), loadTags(), loadDecks()]);
  if (qs.get("semantic") === "preview") {
    window.history?.replaceState(null, "", "/?mode=tutor");
    await openSemantic(true);
  }
  if (qs.get("settings") === "tutor") openTutorSettings();
  if (qs.get("settings") === "ambient" && isChat(state.mode)) {
    window.history?.replaceState(null, "", "/?mode=tutor");
    $("#ambient-toggle").click();
  }
}

function applyModeUi() {
  // Mark the current mode button active; others inactive. Links (anchors) pass
  // through untouched — only <button data-mode> elements participate.
  $$(".mode-btn").forEach((b) => {
    if (!b.dataset.mode) return;
    const active = b.dataset.mode === state.mode;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.body.classList.toggle("mode-tutor", isChat(state.mode));
}

function updateFreeRouterNote() {
  $("#free-router-note").hidden = state.model !== "openrouter/free" || !semanticState?.enabled;
}

function setModel(model) {
  const select = $("#model-select");
  const option = Array.from(select.options).find((item) => item.value === model);
  if (!option) return false;
  select.value = model;
  select.title = option.textContent + " · " + model;
  state.model = model;
  const effort = $("#effort-select");
  const levels = (option.dataset?.efforts || "low").split(",");
  let preference;
  try { preference = localStorage.getItem("ankiagent.effort." + model); } catch { /* optional */ }
  for (const item of effort.options || []) {
    item.disabled = item.hidden = !levels.includes(item.value);
  }
  state.effort = levels.includes(preference) ? preference : (option.dataset?.defaultEffort || levels[0]);
  effort.value = state.effort;
  effort.disabled = state.effort === "auto";
  effort.title = effort.disabled
    ? "OpenRouter chooses an available free model. Reasoning varies by model."
    : "Higher reasoning effort can take longer and cost more";
  updateFreeRouterNote();
  $("#desktop-model-name").textContent = option.textContent;
  try { localStorage.setItem(`ankiagent.model.${select.dataset.provider || "openrouter"}`, model); } catch { /* ignore */ }
  return true;
}

function bindModelPicker() {
  const modelSelect = $("#model-select");
  try {
    const saved = localStorage.getItem(`ankiagent.model.${modelSelect.dataset.provider || "openrouter"}`)
      || localStorage.getItem("ankiagent.model");
    if (Array.from(modelSelect.options).some((option) => option.value === saved)) {
      modelSelect.value = saved;
    }
  } catch { /* Model selection still works when storage is unavailable. */ }
  setModel(modelSelect.value);
  modelSelect.addEventListener("change", () => {
    cancelLookahead();
    setModel(modelSelect.value);
  });
  $("#effort-select").addEventListener("change", () => {
    cancelLookahead();
    state.effort = $("#effort-select").value;
    try { localStorage.setItem("ankiagent.effort." + state.model, state.effort); } catch { /* optional */ }
  });
  // The native macOS menu calls this same setter. Both controls keep the
  // current conversation and leave any request already in progress alone.
  window.setModel = setModel;
  const useNativeMenu = () => {
    document.body.classList.add("desktop-mode");
    const setup = $("#setup-settings");
    if (setup) setup.hidden = false;
    const dialog = $("#ambient-dialog");
    if (dialog?.open) updateAmbientActions(dialog.dataset.status);
  };
  window.addEventListener("pywebviewready", useNativeMenu);
  if (window.pywebview?.api) useNativeMenu();
}

function bindUi() {
  bindTutorSettings();
  bindSemantic();
  bindImageViewer();
  bindModelPicker();
  bindLocalSearch();
  $("#sidebar-toggle").addEventListener("click", (event) => {
    const open = $("#sidebar").classList.toggle("expanded");
    event.currentTarget.setAttribute("aria-expanded", String(open));
  });
  window.addEventListener("pagehide", stopAmbient);
  $("#search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runCurrent();
  });

  const aiToggle = $("#ai-assist");
  const deepToggle = $("#deep-search");
  if (aiToggle) {
    aiToggle.addEventListener("change", () => {
      cancelSearchRequest();
      hideSearchThinking();
      if (state.byId) setIdMode(false);
      invalidateResults();
      state.aiAssist = aiToggle.checked;
      // AI assist and Deep are mutually exclusive search depths.
      if (state.aiAssist && deepToggle?.checked) {
        deepToggle.checked = false;
        state.deep = false;
        $("#deep-label")?.classList.remove("on");
      }
      $("#ai-assist-label")?.classList.toggle("on", state.aiAssist);
      updatePlaceholder();
      if (!state.aiAssist) hideAssistPlan();
      const q = $("#q");
      if (q) { q.focus(); q.select(); }
    });
  }
  if (deepToggle) {
    deepToggle.addEventListener("change", () => {
      cancelSearchRequest();
      hideSearchThinking();
      if (state.byId) setIdMode(false);
      invalidateResults();
      state.deep = deepToggle.checked;
      if (state.deep && aiToggle?.checked) {
        aiToggle.checked = false;
        state.aiAssist = false;
        $("#ai-assist-label")?.classList.remove("on");
      }
      $("#deep-label")?.classList.toggle("on", state.deep);
      // Starting fresh: forget any prior Deep narrowing context.
      state.deepIntent = "";
      state.deepRefinements = [];
      updatePlaceholder();
      if (!state.deep) hideAssistPlan();
      const q = $("#q");
      if (q) { q.focus(); q.select(); }
    });
  }

  const copyAll = $("#copy-all-ids");
  if (copyAll) {
    copyAll.addEventListener("click", async () => {
      if (!state.lastIds.length) return;
      // `nid:` search lists every note at once in the Anki browser. Anki
      // accepts a comma-separated list of note ids: nid:1,2,3
      const blob = "nid:" + state.lastIds.join(",");
      try {
        await navigator.clipboard.writeText(blob);
        copyAll.textContent = `Copied ${state.lastIds.length}`;
        copyAll.classList.add("copied");
        setTimeout(() => {
          updateSelection();
          copyAll.classList.remove("copied");
        }, 1400);
      } catch { /* ignore */ }
    });
  }

  $("#move-to-deck")?.addEventListener("click", () => {
    if (!state.lastIds.length) return;
    openMoveDialog({ nids: state.lastIds, label: state.query });
  });

  $$(".mode-btn").forEach((btn) => {
    if (!VALID_MODES.has(btn.dataset.mode)) return;   // skip nav links
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      if (btn.dataset.mode === state.mode) return;
      if (isChat(state.mode)) { stopAmbient(); cancelTutorRequest(); }
      else { cancelSearchRequest(); hideSearchThinking(); }
      state.mode = btn.dataset.mode;
      applyModeUi();
      if (isChat(state.mode)) {
        renderTutor();
      } else {
        // Leaving tutor: wipe the results area back to Search defaults.
        $("#results").innerHTML = "";
        $("#result-count").textContent = "";
        $("#result-timing").textContent = "";
        resetSelection();
        hideAssistPlan();
      }
      updatePlaceholder();
      // tutor drives itself via its own composer.
      if (!isChat(state.mode) && (state.query || state.activeTags.size || state.deck || $("#card-state").value)) {
        runCurrent();
      }
    });
  });

  document.addEventListener("keydown", (e) => {
    // Let the modal handle Escape without hiding the desktop app or clearing
    // search. Other app shortcuts must not steal focus from the viewer.
    if (document.querySelector("dialog[open]")) return;
    const active = document.activeElement;
    const inField = active && ["INPUT", "TEXTAREA", "SELECT"].includes(active.tagName);
    if (active?.tagName === "SELECT" && e.key === "Escape") return;
    if (e.key === "/" && !inField) {
      e.preventDefault();
      if (isChat(state.mode)) {
        const ti = $("#tutor-input");
        if (ti) ti.focus();
      } else {
        $("#q").focus();
        $("#q").select();
      }
    }
    if (e.key === "Escape") {
      if (window.pywebview?.api?.hide) {
        window.pywebview.api.hide();
      } else if (active === $("#q")) {
        $("#q").value = "";
        invalidateResults();
      }
    }
  });

  window.addEventListener("focus", () => {
    if (!isChat(state.mode)) loadStats();
    if (document.querySelector("dialog[open]")) return;
    if (isChat(state.mode)) {
      const ti = $("#tutor-input");
      if (ti) ti.focus();
      return;
    }
    const q = $("#q");
    if (q) { q.focus(); q.select(); }
  });
}

function bindImageViewer() {
  const viewer = $("#image-viewer");
  viewer.querySelector(".image-viewer-close").addEventListener("click", () => viewer.close());
  viewer.addEventListener("click", (event) => {
    if (event.target === viewer) viewer.close();
  });
  viewer.addEventListener("close", () => {
    document.body.classList.remove("image-viewer-open");
    viewer.querySelector("img").removeAttribute("src");
  });
}

function openCardImage(img) {
  if (!img.naturalWidth) return;
  const viewer = $("#image-viewer");
  const expanded = viewer.querySelector("img");
  expanded.src = img.currentSrc || img.src;
  expanded.alt = img.alt || "Card image";
  // A modal dialog keeps keyboard focus inside and returns it to this image
  // on close. The original card and its scroll position stay in place.
  img.focus({ preventScroll: true });
  viewer.showModal();
  document.body.classList.add("image-viewer-open");
}

// A setup choice opens a local estimate. Only Build index authorizes embeddings.
let semanticState = null, semanticPoll = null, semanticRequest = 0;

function useSemantic() {
  return semanticState?.available && $("#semantic-query").checked && !state.byId;
}

function semanticUSD(cost) {
  if (cost > 0 && cost < 0.0001) return "under $0.0001";
  return "$" + cost.toFixed(cost >= 0.1 || cost === 0 ? 2 : 4);
}

function renderSemantic(s) {
  const changed = s.available !== semanticState?.available;
  semanticState = s;
  updateFreeRouterNote();
  const done = s.total - s.remaining;
  const fmt = n => n.toLocaleString();
  const name = s.running ? (s.enabled ? "Building" : "Stopping") :
    !s.enabled ? "Off" : s.error ? "Paused" : s.remaining ? "Update available" : "Ready";
  const label = "Semantic search · " + name + (s.running && s.total ? " " + Math.floor(100 * done / s.total) + "%" : "");
  const banner = $("#semantic-banner");
  banner.hidden = !(s.running || (s.enabled && s.error));
  banner.textContent = label + " · View details";
  $("#semantic-open").textContent = $("#search-semantic-open").textContent = label;
  $("#semantic-deck").textContent = s.deck;
  $("#semantic-count").textContent = s.size
    ? name + " · " + fmt(done) + " of " + fmt(s.total) + " notes indexed"
    : fmt(s.total) + " notes to index";
  const progress = $("#semantic-progress");
  progress.hidden = !s.running;
  progress.max = s.total || 1;
  progress.value = done;
  const eta = s.batches < 16 ? "under a minute" :
    Math.max(1, Math.round(s.batches / 120)) + "–" + Math.ceil(s.batches / 40) + " min";
  $("#semantic-estimate").textContent = s.remaining
    ? (s.size ? fmt(s.remaining) + " remaining · " : "") + "Est. " + semanticUSD(s.estimate) + " · " + eta
    : s.total ? "No new text to embed" : "No indexable text in this deck";
  $("#semantic-info").textContent = [
    s.size ? (s.size / 1e6).toFixed(1) + " MB · Embeddings ≈ " + semanticUSD(s.cost) : "",
    s.updated ? "Last indexed " + new Date(s.updated).toLocaleString() : "",
    s.skipped ? fmt(s.skipped) + " notes without text skipped" : "",
    s.shortened ? fmt(s.shortened) + " long notes shortened" : "",
    s.model + " · $0.02 per million tokens",
  ].filter(Boolean).join("\n");
  $("#semantic-alert").textContent = s.error;
  $("#semantic-auto").checked = s.automatic;
  $("#semantic-auto").disabled = s.running;
  $("#semantic-disable").hidden = !s.enabled;
  $("#semantic-later").textContent = s.enabled ? (s.running ? "Continue studying" : "Done") : "Skip for now";
  $("#semantic-update").hidden = s.running || (s.enabled && !s.remaining);
  $("#semantic-update").disabled = !s.total || s.running;
  $("#semantic-update").textContent = !s.size ? "Build index" : !s.enabled ? "Enable & update" :
    s.error ? "Resume indexing" : "Update index";
  $("#semantic-more").hidden = !s.size || s.running;
  if (changed) updatePlaceholder();
  clearTimeout(semanticPoll);
  if (s.running) semanticPoll = setTimeout(() => syncSemantic(), 1500);
}

async function syncSemantic(action) {
  const request = ++semanticRequest;
  clearTimeout(semanticPoll);
  const buttons = $$("#semantic-dialog button, #semantic-auto");
  buttons.forEach(b => { b.disabled = true; });
  $("#semantic-close").disabled = false;
  try {
    let data;
    if (action) {
      data = await postJson("/api/semantic", {action, token: semanticState.token, automatic: $("#semantic-auto").checked});
    } else {
      const response = await fetch("/api/semantic", {cache:"no-store"});
      data = await response.json();
      if (!response.ok || !data.token) throw Error(data.error || "Reopen Semantic search to try again.");
    }
    if (request !== semanticRequest) return;
    buttons.forEach(b => { b.disabled = false; });
    renderSemantic(data);
    if (action === "update" && data.enabled && !$("#semantic-query").disabled) $("#semantic-query").checked = true;
    if (action && action !== "automatic") {
      $("#semantic-more").open = false;
      if (!isChat(state.mode)) invalidateResults();
      updatePlaceholder();
      if (action === "update" && $("#semantic-dialog").dataset.setup === "yes") $("#semantic-dialog").close();
    }
  } catch (error) {
    if (request !== semanticRequest) return;
    if (semanticState) {
      buttons.forEach(b => { b.disabled = false; });
      renderSemantic(semanticState);
    }
    $("#semantic-alert").textContent = error.message;
    $("#semantic-later").disabled = false;
  }
}

function openSemantic(setup = false) {
  const dialog = $("#semantic-dialog");
  dialog.dataset.setup = setup ? "yes" : "no";
  $("#semantic-more").open = false;
  $("#semantic-confirm").hidden = true;
  dialog.showModal();
  syncSemantic();
  return new Promise(resolve => dialog.addEventListener("close", resolve, {once:true}));
}

function bindSemantic() {
  for (const id of ["semantic-open", "search-semantic-open", "semantic-banner"]) {
    $("#" + id).addEventListener("click", () => openSemantic());
  }
  for (const id of ["semantic-close", "semantic-later"]) {
    $("#" + id).addEventListener("click", () => $("#semantic-dialog").close());
  }
  $("#semantic-query").addEventListener("change", () => {
    invalidateResults();
    updatePlaceholder();
  });
  $("#semantic-auto").addEventListener("change", () => {
    if (semanticState?.enabled) syncSemantic("automatic");
  });
  for (const action of ["update", "disable"]) {
    $("#semantic-" + action).addEventListener("click", () => syncSemantic(action));
  }
  const confirm = $("#semantic-confirm");
  for (const action of ["delete", "rebuild"]) {
    $("#semantic-" + action).addEventListener("click", () => {
      confirm.hidden = false;
      confirm.dataset.action = action;
      $("#semantic-confirm-text").textContent = action === "delete"
        ? "Delete this deck’s local vectors and cost history? Your Anki cards will stay unchanged."
        : "Replace all vectors and send the entire deck again for about " + semanticUSD(semanticState.full_cost) + "?";
      $("#semantic-yes").textContent = action === "delete" ? "Delete index" : "Rebuild index";
    });
  }
  $("#semantic-no").addEventListener("click", () => { confirm.hidden = true; });
  $("#semantic-yes").addEventListener("click", () => {
    confirm.hidden = true;
    return syncSemantic(confirm.dataset.action);
  });
}

async function loadStats() {
  try {
    const s = await fetch("/api/stats").then((r) => r.json());
    if (s.semantic) renderSemantic(s.semantic);
    $("#stats").textContent = `${s.notes.toLocaleString()} notes · ${s.tags.toLocaleString()} tags`;
    const stamp = s.snapshot_at ? new Date(s.snapshot_at).toLocaleString() : "Unknown";
    $("#snapshot").textContent = (s.changed ? "Changes found · " : s.changed === null ? "Offline · " : "") + "Indexed " + stamp;
    $("#snapshot").dataset.stale = String(s.changed === true);
    $("#card-state").hidden = $("#state-label").hidden = !s.states_available;
    const deckEl = $("#deck-name");
    if (deckEl) {
      const deck = (s.deck || "").trim();
      deckEl.textContent = deck || "Whole collection";
      deckEl.title = deck ? `Indexed deck: ${deck}` : "Indexed: whole collection";
      deckEl.hidden = false;
    }
  } catch (e) {
    console.error("stats failed", e);
  }
}

async function loadTags() {
  try {
    const items = await fetch("/api/sidebar_tags").then((r) => r.json());
    renderSidebarGroup("#sidebar-tags", items || []);
  } catch (e) {
    console.error("sidebar tags failed", e);
  }
}

function renderSidebarGroup(selector, items) {
  const list = $(selector);
  list.innerHTML = "";
  for (const t of items) {
    const row = document.createElement("div");
    row.className = "tag-row";
    row.title = t.tag;
    row.classList.toggle("active", state.activeTags.has(t.tag));
    row.innerHTML = `<span class="tag-name">${escapeHtml(t.label)}</span>
                     <span class="tag-count">${t.count.toLocaleString()}</span>`;
    row.addEventListener("click", () => {
      toggleTagFilter(t.tag);
      runCurrent();
    });
    list.appendChild(row);
  }
}

// ---------------------------------------------------------------------------
// Deck / subdeck selector
// ---------------------------------------------------------------------------

async function loadDecks() {
  try {
    const tree = await fetch("/api/decks").then((r) => r.json());
    renderDeckTree(tree || []);
  } catch (e) {
    console.error("decks failed", e);
  }
}

function renderDeckTree(tree) {
  const section = $("#deck-section");
  const host = $("#deck-tree");
  if (!section || !host) return;
  // No deck metadata (e.g. a TSV export) -> hide the whole section.
  if (!tree.length) {
    section.hidden = true;
    return;
  }
  section.hidden = false;
  host.innerHTML = "";

  const all = document.createElement("div");
  all.className = "deck-row deck-all" + (state.deck ? "" : " active");
  all.dataset.deckAll = "1";
  all.innerHTML = `<span class="deck-caret deck-caret-empty"></span><span class="deck-name">All decks</span>`;
  all.addEventListener("click", () => selectDeck(""));
  host.appendChild(all);

  for (const node of tree) host.appendChild(buildDeckNode(node, 0));
}

function buildDeckNode(node, depth) {
  const wrap = document.createElement("div");
  wrap.className = "deck-node";

  const row = document.createElement("div");
  row.className = "deck-row" + (state.deck === node.path ? " active" : "");
  row.style.paddingLeft = `${8 + depth * 14}px`;
  row.title = node.path;
  row.dataset.deckPath = node.path;

  const hasKids = node.children && node.children.length;
  row.innerHTML = `
    <span class="deck-caret${hasKids ? "" : " deck-caret-empty"}">${hasKids ? "▸" : ""}</span>
    <span class="deck-name">${escapeHtml(node.label)}</span>
    <span class="deck-count" title="Unique notes in this deck and its subdecks">${node.count.toLocaleString()}</span>
  `;

  let childBox = null;
  if (hasKids) {
    childBox = document.createElement("div");
    childBox.className = "deck-children";
    childBox.hidden = true;
    for (const k of node.children) childBox.appendChild(buildDeckNode(k, depth + 1));
  }

  row.addEventListener("click", () => selectDeck(node.path));
  if (hasKids) {
    const caret = row.querySelector(".deck-caret");
    caret.addEventListener("click", (e) => {
      e.stopPropagation();           // expand/collapse without selecting
      const open = childBox.hidden;
      childBox.hidden = !open;
      caret.classList.toggle("open", open);
    });
  }

  wrap.appendChild(row);
  if (childBox) wrap.appendChild(childBox);
  return wrap;
}

function selectDeck(path) {
  state.deck = path || "";
  // Update highlight in place (re-rendering would lose expansion state).
  $$("#deck-tree .deck-row").forEach((r) => {
    const isActive = r.dataset.deckAll
      ? !state.deck
      : r.dataset.deckPath === state.deck;
    r.classList.toggle("active", isActive);
  });
  updateDeckPill();
  if (!isChat(state.mode)) runCurrent();
}

function updateDeckPill() {
  const el = $("#deck-pill");
  if (!el) return;
  if (!state.deck) {
    el.hidden = true;
    el.innerHTML = "";
    return;
  }
  el.hidden = false;
  el.innerHTML =
    `<span class="deck-pill-label">Deck</span>` +
    `<span class="deck-pill-name">${escapeHtml(leafOf(state.deck))}</span>` +
    `<span class="x" title="Clear deck filter">×</span>`;
  el.title = state.deck;
  el.querySelector(".x").addEventListener("click", () => selectDeck(""));
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

function runCurrent() {
  // Tutor is conversational — it submits via its own composer, not the
  // (hidden) global search bar.
  if (isChat(state.mode)) return;
  return runSearch();
}

function resetSelection() {
  state.selected.clear();
  state.pageIds = [];
  setCopyAllIds([]);
  $("#page-tools").hidden = $("#block-summary").hidden = true;
}

function invalidateResults() {
  cancelSearchRequest();
  resetSelection();
  hideSearchThinking();
  hideAssistPlan();
  renderEmpty("Search to see matching notes.");
}

async function loadBranches() {
  const select = $("#id-branch");
  const previous = select.value;
  select.disabled = true;
  select.replaceChildren(new Option("Reading tags…", ""));
  try {
    const branches = await fetch("/api/id-branches").then(r => r.json());
    select.replaceChildren(new Option(branches.length ? "Choose a tag branch…" : "No numeric tags found", ""));
    for (const item of branches) select.add(new Option(item.tag_prefix + " (" + item.ids + ")", item.tag_prefix));
    select.value = branches.find(b => b.tag_prefix === previous)?.tag_prefix || (branches.length === 1 ? branches[0].tag_prefix : "");
    select.disabled = !branches.length;
  } catch {
    select.replaceChildren(new Option("Unable to read tags. Refresh the deck.", ""));
  }
}

function setIdMode(enabled) {
  state.byId = enabled;
  $("#id-search").checked = enabled;
  $("#id-label").classList.toggle("on", enabled);
  $("#branch-tools").hidden = !enabled;
  // An ID list must never turn into a model prompt on a mode switch.
  $("#q").value = state.query = "";
  if (enabled) {
    state.aiAssist = state.deep = false;
    $("#ai-assist").checked = $("#deep-search").checked = false;
    $("#ai-assist-label").classList.remove("on");
    $("#deep-label").classList.remove("on");
    loadBranches();
  }
  invalidateResults();
  updatePlaceholder();
  $("#q").focus();
}

function bindLocalSearch() {
  $("#id-search").addEventListener("change", e => setIdMode(e.target.checked));
  $("#id-branch").addEventListener("change", invalidateResults);
  $("#card-state").addEventListener("change", runCurrent);
  $("#q").addEventListener("input", invalidateResults);
  $("#q").addEventListener("paste", e => {
    if (!state.byId) return;
    const text = e.clipboardData?.getData("text");
    if (!text) return;
    e.preventDefault();
    const input = e.target;
    input.setRangeText(text.replace(/\s+/g, " "), input.selectionStart, input.selectionEnd, "end");
    invalidateResults();
  });
  $("#refresh-index").addEventListener("click", async e => {
    const button = e.currentTarget;
    button.disabled = true;
    button.textContent = "Refreshing…";
    invalidateResults();
    try {
      await postJson("/api/refresh", {});
      await Promise.all([loadStats(), loadTags(), loadDecks()]);
      if (state.byId) await loadBranches();
      if (!isChat(state.mode) && !state.aiAssist && !state.deep) runCurrent();
    } catch (error) {
      $("#snapshot").textContent = "Refresh failed. " + error.message;
    } finally {
      button.disabled = false;
      button.textContent = "Refresh deck";
    }
  });
}

async function runSearch(offset = 0, paging = false) {
  const q = $("#q").value.trim();
  state.query = q;

  if (!paging) resetSelection();
  else {
    state.lastIds = [];
    $("#copy-all-ids").hidden = $("#move-to-deck").hidden = true;
    $("#page-tools").hidden = $("#block-summary").hidden = true;
  }
  if (state.deep) return runDeepSearch(q);
  if (state.aiAssist) return runAssistedSearch(q);

  cancelSearchRequest();
  hideSearchThinking();
  hideAssistPlan();

  const filter = $("#card-state").value;
  if (state.byId && (!q || !$("#id-branch").value)) {
    renderEmpty("Choose a tag branch and enter numeric IDs.");
    return;
  }
  if (!q && state.activeTags.size === 0 && !state.deck && !filter) {
    renderEmpty("Type a query, pick a deck, or click a tag.");
    return;
  }

  hideAssistPlan();
  renderLoading("Searching…");
  const reqId = ++state.lastReq;
  const started = performance.now();

  const params = new URLSearchParams({
    q,
    mode: state.mode,
    limit: "30", offset: String(offset), state: filter,
  });
  if (state.deck) params.set("deck", state.deck);

  try {
    let res;
    if (state.byId) {
      const ids = q.split(/[\s,;]+/).filter(Boolean);
      if (!ids.length || ids.length > 100 || ids.some(id => !/^[0-9]{1,12}$/.test(id))) {
        throw new Error("Enter up to 100 numeric IDs separated by spaces or commas.");
      }
      params.delete("q");
      res = await postJson("/api/question-ids", {
        ...Object.fromEntries(params), tags: [...state.activeTags], ids, tag_prefix: $("#id-branch").value,
      });
    } else if (useSemantic() && q) {
      res = await postJson("/api/hybrid-search", {
        ...Object.fromEntries(params), tags: [...state.activeTags],
      });
    } else {
      for (const tag of state.activeTags) params.append("tag", tag);
      res = await fetch("/api/search?" + params).then(r => r.json());
      if (res.error) throw new Error(res.error);
    }
    if (reqId !== state.lastReq) return;
    const elapsed = (performance.now() - started).toFixed(0);
    renderResults(res, elapsed);
  } catch (e) {
    if (reqId === state.lastReq) renderError(e);
  }
}

// AI-assisted search: a plain-English request -> tag/keyword plan, run
// server-side. Renders the chosen plan above the matching cards.
async function runAssistedSearch(q) {
  if (!q) {
    cancelSearchRequest();
    hideSearchThinking();
    renderEmpty("Describe a topic, e.g. cards about drugs that protect gastric ulcers.");
    hideAssistPlan();
    return;
  }
  const {reqId, controller} = beginSearchThinking();
  renderLoading("AI is building your search…");
  const started = performance.now();
  try {
    const res = await fetch("/api/search_assist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({ q, deck: state.deck, tags: [...state.activeTags], model: state.model, effort: state.effort, stream: true }),
    }).then((response) => readSearchResponse(response, reqId));
    if (reqId !== state.lastReq) return;
    const elapsed = (performance.now() - started).toFixed(0);
    renderAssisted(res, elapsed);
  } catch (e) {
    if (reqId === state.lastReq && e.name !== "AbortError") {
      renderSearchThinking({...state.searchDebug, streaming: false, error: String(e)});
      renderError(e);
    }
  } finally {
    if (reqId === state.lastReq) state.searchAbort = null;
  }
}


// Deep AI search: pool candidates, then screen each card. May come back with
// a `clarify` step asking the user to narrow a broad search before screening.
async function runDeepSearch(q, { confirm = false, viaRefine = false } = {}) {
  if (!q) {
    cancelSearchRequest();
    hideSearchThinking();
    renderEmpty("Describe what makes a card relevant. Deep search finds possible matches, then screens short excerpts.");
    hideAssistPlan();
    return;
  }
  // A new intent (typed in the search bar) resets prior narrowing.
  if (!viaRefine && q !== state.deepIntent) {
    state.deepIntent = q;
    state.deepRefinements = [];
  }
  const {reqId, controller} = beginSearchThinking();
  renderLoading(
    confirm ? "Reviewing candidate card excerpts…" : "Finding possible matches for Deep search…"
  );
  const started = performance.now();
  try {
    const res = await fetch("/api/deep_search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({
        q: state.deepIntent,
        tags: [...state.activeTags],
        refinements: state.deepRefinements,
        confirm,
        deck: state.deck,
        model: state.model, effort: state.effort,
        stream: true,
      }),
    }).then((response) => readSearchResponse(response, reqId));
    if (reqId !== state.lastReq) return;
    const elapsed = (performance.now() - started).toFixed(0);
    if (res.status === "clarify") renderDeepClarify(res, elapsed);
    else renderDeepResults(res, elapsed);
  } catch (e) {
    if (reqId === state.lastReq && e.name !== "AbortError") {
      renderSearchThinking({...state.searchDebug, streaming: false, error: String(e)});
      renderError(e);
    }
  } finally {
    if (reqId === state.lastReq) state.searchAbort = null;
  }
}

function renderDeepClarify(res, elapsedMs) {
  renderSearchThinking(res.debug || {}, elapsedMs);
  renderAssistPlan(res.plan || {});
  setCopyAllIds([]);
  $("#result-count").textContent = `${res.candidate_count} candidates`;
  $("#result-timing").textContent = `Deep · ${elapsedMs} ms`;

  const facets = (res.facets || [])
    .map(
      (f) =>
        `<button class="deep-facet" type="button" data-label="${escapeHtml(f.label)}" title="${escapeHtml(f.tag)}">${escapeHtml(f.label)} <span class="deep-facet-n">${f.count}</span></button>`
    )
    .join("");
  const applied = state.deepRefinements.length
    ? `<div class="deep-applied">Narrowing: ${state.deepRefinements
        .map((r) => `<span class="deep-applied-tag">${escapeHtml(r)}</span>`)
        .join("")}</div>`
    : "";

  const c = $("#results");
  c.innerHTML = `
    <div class="deep-clarify">
      <div class="deep-clarify-msg">${escapeHtml(res.message || "")}</div>
      ${facets ? `<div class="deep-facets">${facets}</div>` : ""}
      <form class="deep-refine" id="deep-refine-form" autocomplete="off">
        <input id="deep-refine-input" type="text"
               placeholder="Add a detail to narrow… (a subtopic, system, or what you want)" />
        <button type="submit">Refine</button>
      </form>
      ${applied}
      <button class="deep-screen-all" id="deep-screen-all" type="button">
        Screen all ${res.candidate_count} anyway
      </button>
    </div>
  `;

  const input = $("#deep-refine-input");
  c.querySelectorAll(".deep-facet").forEach((b) => {
    b.addEventListener("click", () => {
      const val = b.dataset.label || "";
      input.value = input.value.trim() ? `${input.value.trim()} ${val}` : val;
      input.focus();
    });
  });
  $("#deep-refine-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const v = input.value.trim();
    if (!v) return;
    state.deepRefinements.push(v);
    runDeepSearch(state.deepIntent, { viaRefine: true });
  });
  $("#deep-screen-all").addEventListener("click", () => {
    runDeepSearch(state.deepIntent, { confirm: true, viaRefine: true });
  });
  input.focus();
}

function renderDeepResults(res, elapsedMs) {
  const container = $("#results");
  const results = res.results || [];
  const debug = res.debug || {};
  renderSearchThinking(debug, elapsedMs);

  if (res.status === "error" || debug.error) {
    hideAssistPlan();
    setCopyAllIds([]);
    $("#result-count").textContent = "";
    $("#result-timing").textContent = `Deep · ${elapsedMs} ms`;
    container.innerHTML =
      `<div class="error">Deep search failed: ${escapeHtml(String(debug.error || "error"))}</div>`;
    return;
  }

  renderAssistPlan(res.plan || {});
  setCopyAllIds(res.ids || results.map((n) => n.nid).filter(Boolean));
  const screened = debug.screened != null ? ` · screened ${debug.screened}` : "";
  $("#result-count").textContent =
    `${results.length} kept${res.candidate_count != null ? ` of ${res.candidate_count}` : ""}`;
  $("#result-timing").textContent = `Deep · ${elapsedMs} ms${screened}`;

  if (!results.length) {
    container.innerHTML =
      `<div class="empty">No cards passed screening. Try a broader intent or different wording.</div>`;
    return;
  }
  container.innerHTML = "";
  for (const note of results) {
    // Surface the screening rationale using the existing rationale styling.
    if (note.deep_why) note.llm_why = note.deep_why;
    container.appendChild(renderNote(note));
  }
}


function toggleTagFilter(fullTag) {
  if (state.activeTags.has(fullTag)) state.activeTags.delete(fullTag);
  else state.activeTags.add(fullTag);
  renderActiveTags();
  refreshSidebarActive();
}
function removeTagFilter(fullTag) {
  state.activeTags.delete(fullTag);
  renderActiveTags();
  refreshSidebarActive();
  runCurrent();
}
function renderActiveTags() {
  const box = $("#active-tags");
  box.innerHTML = "";
  for (const t of state.activeTags) {
    const el = document.createElement("span");
    el.className = "active-tag";
    el.innerHTML = `<span>${escapeHtml(leafOf(t))}</span><span class="x">×</span>`;
    el.title = t;
    el.addEventListener("click", () => removeTagFilter(t));
    box.appendChild(el);
  }
}
function refreshSidebarActive() {
  $$(".tag-row").forEach((row) => {
    row.classList.toggle("active", state.activeTags.has(row.title));
  });
}

function updatePlaceholder() {
  const input = $("#q");
  const help = $("#search-mode-help");
  $("#semantic-query-label").hidden = !semanticState?.available || state.aiAssist || state.deep || state.byId;
  $("#card-state").disabled = state.aiAssist || state.deep;
  if ($("#card-state").disabled) $("#card-state").value = "";
  if (state.byId) {
    input.placeholder = "Enter IDs, e.g. 123, 456, 789";
    help.textContent = "Local lookup · Up to 100 IDs. Select the parent tag directly above the numbers.";
    return;
  }
  if (state.deep) {
    input.placeholder = "e.g. Gastric ulcer treatments that protect the mucosa rather than suppress acid";
    help.textContent = "Deep search finds possible matches, then AI screens short card excerpts for relevance. More AI calls; may take longer.";
  } else if (state.aiAssist) {
    input.placeholder = "e.g. Find cards about drugs that protect gastric ulcers";
    help.textContent = semanticState?.available
      ? "AI assist uses keywords, tags and similar concepts. Results are not individually screened."
      : "AI assist turns your request into a keyword-and-tag search. It returns matching cards without screening every result.";
  } else {
    input.placeholder = "Search your deck…  try: keywords  ·  tag:Topic keyword  ·  \"exact phrase\"";
    help.textContent = useSemantic()
      ? "Search by meaning and keywords. OpenRouter embeds your query. Quoted phrases and operators stay local."
      : "Keyword search matches words and tags in your deck. No AI call.";
  }
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

// Fast-search empty/loading/error states. The tutor manages its own
// in-conversation states, so these only ever target plain #results.
function renderEmpty(msg) {
  $("#results").innerHTML = `<div class="empty">${escapeHtml(msg)}</div>`;
  $("#result-count").textContent = "";
  $("#result-timing").textContent = "";
}

function renderLoading(msg = "Searching…") {
  $("#results").innerHTML =
    `<div class="loading"><span class="spinner"></span>${escapeHtml(msg)}</div>`;
}

function renderError(e) {
  $("#results").innerHTML =
    `<div class="error">Error: ${escapeHtml(String(e))}</div>`;
}

function renderResults(res, elapsedMs) {
  const container = $("#results");
  const results = res.results || [];
  const total = res.total ?? results.length;
  $("#result-count").textContent = total.toLocaleString() + (total === 1 ? " note" : " notes")
    + (res.broadened ? " · Broadened to any word" : "") + (res.semantic ? " · Includes similar notes" : "");
  $("#result-timing").textContent = elapsedMs + " ms";
  const page = $("#page-tools");
  page.hidden = !(total > res.limit);
  if (!page.hidden) {
    $("#page-label").textContent = (res.offset + 1) + "–" + (res.offset + results.length) + " of " + total;
    $("#previous-page").disabled = res.offset === 0;
    $("#next-page").disabled = res.offset + results.length >= total;
    $("#previous-page").onclick = () => runSearch(Math.max(0, res.offset - res.limit), true);
    $("#next-page").onclick = () => runSearch(res.offset + res.limit, true);
  }
  setCopyAllIds(results.map(n => n.nid).filter(Boolean));
  renderBlock(res.block);

  if (!results.length) {
    container.innerHTML = `<div class="empty">No notes matched.</div>`;
    return;
  }

  container.innerHTML = "";
  for (const note of results) container.appendChild(renderNote(note));
}

// AI-assisted result render: show the plan the model built, then the cards.
// `res.guids` is the full matching set for the Copy-all-IDs button.
function renderAssisted(res, elapsedMs) {
  const container = $("#results");
  const results = res.results || [];
  const plan = res.plan || {};
  const debug = res.debug || {};
  renderSearchThinking(debug, elapsedMs);
  const probes = Array.isArray(debug.tag_lookups) ? debug.tag_lookups.length : 0;

  if (debug.error) {
    hideAssistPlan();
    setCopyAllIds([]);
    $("#result-count").textContent = "";
    $("#result-timing").textContent = `AI · ${elapsedMs} ms`;
    container.innerHTML =
      `<div class="error">AI search failed: ${escapeHtml(String(debug.error))}</div>`;
    return;
  }

  renderAssistPlan(plan);
  setCopyAllIds(res.ids || results.map((n) => n.nid).filter(Boolean));
  $("#result-count").textContent =
    `${results.length} result${results.length === 1 ? "" : "s"}`;
  $("#result-timing").textContent =
    `AI · ${elapsedMs} ms · ${probes} tag probe${probes === 1 ? "" : "s"}`;

  if (!results.length) {
    container.innerHTML =
      `<div class="empty">No cards matched that. Try rephrasing, or uncheck AI assist for a raw search.</div>`;
    return;
  }
  container.innerHTML = "";
  for (const note of results) container.appendChild(renderNote(note));
}

function cancelSearchRequest() {
  ++state.lastReq;
  state.searchAbort?.abort();
  state.searchAbort = null;
}

function hideSearchThinking() {
  state.searchDebug = null;
  state.searchThinkingOpen = false;
  const container = $("#search-thinking");
  if (container) { container.hidden = true; container.innerHTML = ""; }
}

function beginSearchThinking() {
  cancelSearchRequest();
  hideSearchThinking();
  hideAssistPlan();
  setCopyAllIds([]);
  $("#result-count").textContent = "";
  $("#result-timing").textContent = "";
  const controller = new AbortController();
  state.searchAbort = controller;
  renderSearchThinking({model: state.model, thinking: [], streaming: true});
  return {reqId: state.lastReq, controller};
}

function renderSearchThinking(debug, elapsedMs) {
  const container = $("#search-thinking");
  if (!container) return;
  const scroll = container.querySelector(".tutor-thinking-body")?.scrollTop || 0;
  const thinking = Array.isArray(debug.thinking) ? [...debug.thinking] : [];
  if (debug.error) thinking.push({type: "error", text: String(debug.error)});
  state.searchDebug = {...debug, thinking, total_ms: debug.total_ms || Number(elapsedMs) || 0};
  container.hidden = false;
  container.innerHTML = renderTutorThinking(state.searchDebug, state.searchThinkingOpen);
  const body = container.querySelector(".tutor-thinking-body");
  if (body) body.scrollTop = scroll;
  const panel = container.querySelector("details");
  panel?.addEventListener("toggle", () => {
    if (panel.isConnected) state.searchThinkingOpen = panel.open;
  });
  if (debug.screen_errors?.length) {
    container.insertAdjacentHTML("beforeend", '<div class="search-thinking-warning">Some screening batches failed. These results may be incomplete; expand Thinking for details.</div>');
  }
}

function applySearchEvent(event) {
  const debug = state.searchDebug;
  if (!debug) return;
  if (event.event === "reasoning_delta") {
    const previous = debug.thinking.find((step) => step.type === "reasoning" &&
      step.phase === event.phase && step.batch === event.batch && step.iteration === event.iteration);
    if (previous) previous.text += event.text || "";
    else debug.thinking.push({type: "reasoning", text: event.text || "",
      phase: event.phase, batch: event.batch, iteration: event.iteration});
  } else if (event.event === "tool") {
    debug.thinking.push(event.step);
  }
}

function renderSearchProgress() {
  const container = $("#search-thinking");
  const body = container?.querySelector(".tutor-thinking-body");
  if (!body || !state.searchDebug) return;
  const scroll = body.scrollTop;
  const follow = body.scrollHeight - scroll - body.clientHeight < 30;
  body.innerHTML = renderTutorThinkingBody(state.searchDebug);
  body.scrollTop = follow ? body.scrollHeight : scroll;
}

async function readSearchResponse(response, reqId) {
  let timer = null;
  try {
    const data = response.headers?.get("content-type")?.includes("text/event-stream")
      ? await readTutorStream(response, (event) => {
          if (reqId !== state.lastReq || state.mode !== "fast") return;
          applySearchEvent(event);
          if (timer === null) timer = setTimeout(() => {
            timer = null;
            if (reqId === state.lastReq && state.mode === "fast") renderSearchProgress();
          }, 50);
        })
      : await response.json();
    if (data.error) data.debug = {...(data.debug || state.searchDebug), streaming: false,
      error: data.debug?.error || data.error};
    return data;
  } finally {
    clearTimeout(timer);
  }
}

function renderBlock(block) {
  const panel = $("#block-summary");
  panel.hidden = !block;
  if (!block) return;
  const total = block.total;
  const summary = [total.notes + " unique notes"];
  if (total.cards != null) summary.push(total.cards + " cards", total.mature + " mature", total.suspended + " suspended");
  panel.innerHTML = "<strong>" + summary.join(" · ") + "</strong>" +
    (block.unresolved.length ? "<p>No match in current filters — " + escapeHtml(block.unresolved.join(", ")) + "</p>" : "") +
    "<details><summary>Breakdown for " + block.groups.length + " IDs</summary>" +
    '<div class="id-table"><table><thead><tr><th>ID</th><th>Notes</th><th>Cards</th><th>Mature</th><th>Suspended</th></tr></thead><tbody>' +
    block.groups.map(g => "<tr>" + [g.question_id, g.notes, g.cards, g.mature, g.suspended]
      .map(v => "<td>" + escapeHtml(String(v ?? "—")) + "</td>").join("") + "</tr>").join("") +
    "</tbody></table></div><p>Counts include all in-scope cards of matching notes. Suspended cards can also be mature.</p></details>";
  if (block.anki_query) {
    const copy = document.createElement("button");
    copy.className = "copy-all-ids";
    copy.textContent = "Copy full block (" + total.notes + ")";
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(block.anki_query);
        copy.textContent = "Copied full block";
      } catch { copy.textContent = "Copy failed · Try again"; }
    };
    panel.appendChild(copy);
  }
}

function setCopyAllIds(ids) {
  state.pageIds = (ids || []).filter(Boolean);
  updateSelection();
}

function updateSelection() {
  state.lastIds = state.selected.size ? Array.from(state.selected) : state.pageIds;
  const label = state.selected.size ? "selected" : "shown";
  const btn = $("#copy-all-ids");
  if (!btn) return;
  btn.hidden = state.lastIds.length === 0;
  btn.textContent = state.lastIds.length
    ? `Copy ${label} (${state.lastIds.length})`
    : "Copy Anki search";
  const move = $("#move-to-deck");
  if (move) {
    move.hidden = state.lastIds.length === 0;
    move.textContent = state.lastIds.length ? `Move ${state.lastIds.length} ${label}…` : "Move to deck…";
  }
}

// ---------------------------------------------------------------------------
// Selecting a destination requests a read-only summary. Only Confirm writes.
// ---------------------------------------------------------------------------

let moveDialogGeneration = 0;
const moveUi = { nids: [], label: "", previewed: "", previewId: null, request: 0, busy: false, lastMoveId: null };

async function postJson(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await r.json(); } catch { /* non-JSON error page */ }
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

function moveStatus(html, kind = "") {
  const el = $("#move-status");
  if (!el) return;
  el.className = `move-status ${kind}`;
  el.innerHTML = html;
}

function openMoveDialog({ nids, label = "" }) {
  const generation = ++moveDialogGeneration;
  moveUi.source = state.deck;
  moveUi.nids = [...nids];
  moveUi.label = label || "";
  moveUi.previewed = "";
  moveUi.previewId = null;
  moveUi.busy = false;
  moveUi.lastMoveId = null;
  const n = moveUi.nids.length;
  const dlg = $("#move-dialog");
  dlg.innerHTML = `
    <div class="move-form">
      <div class="move-actions">
        <h2>Move ${n} note${n === 1 ? "" : "s"} to a deck</h2>
        <button type="button" class="move-secondary" data-act="close">Close</button>
        <button type="button" class="move-primary" data-act="confirm" disabled>Move cards</button>
      </div>
      <p class="move-sub"><strong>Pause reviews with Anki Agent Live enabled, or quit Anki before moving or undoing cards.</strong>
        All cards of these notes in the selected deck and its subdecks move together, keeping their review history and scheduling.</p>
      <label class="move-label" for="move-target">Destination deck</label>
      <input id="move-target" list="move-deck-list" autocomplete="off" spellcheck="false"
             placeholder="Pick a deck or type a new name, e.g. GI or Step 1::GI" />
      <datalist id="move-deck-list"></datalist>
      <div id="move-status" class="move-status" aria-live="polite"></div>
      <div id="move-preview" class="move-preview" aria-live="polite"></div>
      <div id="move-cards"></div>
      <details class="move-history">
        <summary>Recent changes</summary>
        <div id="move-history-list" class="move-history-list"></div>
      </details>
    </div>`;
  const input = $("#move-target");
  const confirmBtn = dlg.querySelector('[data-act="confirm"]');
  const decks = new Set();
  let timer;
  let lastTarget = "";
  function updateDestination(immediate = false) {
    if (generation !== moveDialogGeneration || !dlg.open || moveUi.busy) return;
    const target = input.value.trim();
    if (target === lastTarget && !(immediate && timer)) return;
    lastTarget = target;
    clearTimeout(timer);
    timer = null;
    // Invalidate immediately, even while waiting for typing to stop.
    moveUi.previewed = "";
    moveUi.previewId = null;
    ++moveUi.request;
    confirmBtn.disabled = true;
    confirmBtn.textContent = "Move cards";
    $("#move-preview").innerHTML = "";
    moveStatus("");
    if (!target) return;
    if (immediate || decks.has(target)) return previewMove();
    timer = setTimeout(() => {
      timer = null;
      if (generation === moveDialogGeneration && dlg.open) previewMove();
    }, 300);
  }
  input.addEventListener("input", () => updateDestination());
  input.addEventListener("change", () => updateDestination(true));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      clearTimeout(timer);
      timer = null;
      lastTarget = input.value.trim();
      previewMove();
    }
  });
  dlg.onclose = () => { if (!dlg.open) clearTimeout(timer); };
  dlg.querySelector('[data-act="close"]').addEventListener("click", () => dlg.close());
  confirmBtn.addEventListener("click", confirmMove);
  dlg.querySelector(".move-history").addEventListener("toggle", (e) => {
    if (e.target.open) loadMoveHistory();
  });
  dlg.showModal();
  input.focus();
  dlg.scrollTop = 0;
  mountPreviewCards($("#move-cards"), moveUi.nids, "Selected notes");

  fetch("/api/anki/decks").then(async (r) => {
    const data = await r.json();
    if (generation !== moveDialogGeneration || !dlg.open) return;
    if (!r.ok) throw new Error(data.error || "Couldn't load your Anki decks.");
    for (const name of data.decks || []) decks.add(name);
    $("#move-deck-list").innerHTML = (data.decks || [])
      .map((d) => `<option value="${escapeHtml(d)}"></option>`).join("");
  }).catch((e) => {
    if (generation === moveDialogGeneration && dlg.open && !input.value.trim()) moveStatus(escapeHtml(e.message), "error");
  });
}

// Every card in a pending change, as compact rows (front text + image
// thumbnails) that expand to the full card. Loads PREVIEW_PAGE at a time.
const PREVIEW_PAGE = 50;

function mountPreviewCards(container, nids, title) {
  const section = document.createElement("section");
  section.className = "preview-cards";
  section.innerHTML = `
    <h3 class="preview-cards-title">${escapeHtml(title)}
      <span class="muted">${nids.length} note${nids.length === 1 ? "" : "s"}</span></h3>
    <div class="preview-cards-list"></div>
    <p class="preview-cards-missing muted" hidden></p>
    <button type="button" class="move-secondary preview-cards-more" hidden></button>`;
  container.appendChild(section);
  const list = section.querySelector(".preview-cards-list");
  const more = section.querySelector(".preview-cards-more");
  const missingEl = section.querySelector(".preview-cards-missing");
  let offset = 0;
  let missing = 0;
  async function loadPage() {
    const page = nids.slice(offset, offset + PREVIEW_PAGE);
    offset += page.length;
    more.disabled = true;
    more.textContent = "Loading…";
    try {
      const r = await postJson("/api/notes", { nids: page });
      for (const note of r.notes || []) list.appendChild(renderPreviewCard(note));
      missing += (r.missing || []).length;
    } catch (e) {
      missingEl.hidden = false;
      missingEl.textContent = e.message;
    }
    const left = nids.length - offset;
    more.hidden = left <= 0;
    more.disabled = false;
    more.textContent = `Show ${Math.min(left, PREVIEW_PAGE)} more (${left} left)`;
    if (missing) {
      missingEl.hidden = false;
      missingEl.textContent = `${missing} note${missing === 1 ? " isn't" : "s aren't"} in this app's search index, so ${missing === 1 ? "it" : "they"} can't be shown. Restart the app to re-index.`;
    }
  }
  more.addEventListener("click", loadPage);
  if (nids.length) loadPage();
  else list.innerHTML = `<p class="muted">None.</p>`;
}

function renderPreviewCard(note) {
  const row = document.createElement("div");
  row.className = "preview-card";
  // Sanitized server HTML; a <template> is inert, so nothing loads here.
  const tpl = document.createElement("template");
  tpl.innerHTML = [note.front_html, note.back_html, ...(note.extras_html || [])].join("");
  const images = [...tpl.content.querySelectorAll("img")].slice(0, 6);
  const text = (note.front || "").trim();
  row.innerHTML = `
    <div class="preview-card-main">
      <div class="preview-card-text">${text ? escapeHtml(text.length > 220 ? text.slice(0, 219) + "…" : text) : '<span class="muted">(no text)</span>'}</div>
      <div class="preview-card-thumbs"></div>
    </div>
    <button type="button" class="move-undo preview-card-toggle" aria-expanded="false">Full card</button>
    <div class="preview-card-full" hidden></div>`;
  const thumbs = row.querySelector(".preview-card-thumbs");
  for (const source of images) {
    const img = document.createElement("img");
    img.src = source.getAttribute("src") || "";
    img.alt = source.getAttribute("alt") || "";
    img.loading = "lazy";
    img.className = "preview-thumb";
    img.title = "Click to expand";
    img.addEventListener("click", () => openCardImage(img));
    img.addEventListener("error", () => img.remove(), { once: true });
    thumbs.appendChild(img);
  }
  const toggle = row.querySelector(".preview-card-toggle");
  const full = row.querySelector(".preview-card-full");
  toggle.addEventListener("click", () => {
    if (!full.firstChild) full.appendChild(renderNote(note, { hideScore: true, inDialog: true }));
    full.hidden = !full.hidden;
    toggle.textContent = full.hidden ? "Full card" : "Hide card";
    toggle.setAttribute("aria-expanded", String(!full.hidden));
  });
  return row;
}

async function previewMove() {
  if (moveUi.busy || !$("#move-dialog").open) return;
  const generation = moveDialogGeneration;
  const request = ++moveUi.request;
  const dlg = $("#move-dialog");
  const target = $("#move-target").value.trim();
  const confirmBtn = $('#move-dialog [data-act="confirm"]');
  const current = () => generation === moveDialogGeneration && request === moveUi.request
    && dlg.open && $("#move-target").value.trim() === target;
  moveUi.previewed = "";
  moveUi.previewId = null;
  confirmBtn.disabled = true;
  confirmBtn.textContent = "Move cards";
  $("#move-preview").innerHTML = "";
  if (!target) { moveStatus("Choose a destination deck first.", "error"); return; }
  moveStatus("Checking with Anki…");
  try {
    const p = await postJson("/api/move/preview", { nids: moveUi.nids, source: moveUi.source, target });
    if (!current()) return;
    moveStatus("");
    const from = (p.from_decks || []).slice(0, 6).map((d) =>
      `<li><span>${escapeHtml(d.deck)}</span><b>${d.cards}</b></li>`).join("");
    const more = (p.from_decks || []).length > 6
      ? `<li class="muted">…and ${p.from_decks.length - 6} more decks</li>` : "";
    const notes = [];
    if (!p.target_exists) notes.push(`<b>${escapeHtml(p.target)}</b> doesn't exist yet. It will be created.`);
    if (p.already_in_target) notes.push(`${p.already_in_target} card${p.already_in_target === 1 ? " is" : "s are"} already there and will be skipped.`);
    if (p.outside_source) notes.push(p.outside_source + " cards outside the source or unavailable will be skipped.");
    if (p.missing_notes) notes.push(`${p.missing_notes} note${p.missing_notes === 1 ? " wasn't" : "s weren't"} found in Anki (deleted since indexing?).`);
    if (p.outside_index_scope) notes.push(`This deck is outside <b>${escapeHtml(p.index_scope)}</b>, the deck this app indexes. After the app re-indexes, these cards won't show in search here. To keep them searchable, choose a parent deck or the whole collection in Setup.`);
    $("#move-preview").innerHTML = `
      <p class="move-summary"><b>${p.cards_to_move}</b> card${p.cards_to_move === 1 ? "" : "s"}
        from <b>${p.notes}</b> note${p.notes === 1 ? "" : "s"} will move to
        <b>${escapeHtml(p.target)}</b>.</p>
      ${from ? `<p class="move-from-label">Currently in:</p><ul class="move-from">${from}${more}</ul>` : ""}
      ${notes.map((t) => `<p class="move-note">${t}</p>`).join("")}`;
    moveUi.previewed = target;
    moveUi.previewId = p.preview_id;
    confirmBtn.disabled = !moveUi.previewId || !(p.cards_to_move > 0);
    confirmBtn.textContent = p.cards_to_move ? `Move ${p.cards_to_move} card${p.cards_to_move === 1 ? "" : "s"}` : "Nothing to move";
  } catch (e) {
    if (current()) moveStatus(escapeHtml(e.message) + " Press Enter in the deck field to retry.", "error");
  }
}

async function confirmMove() {
  if (moveUi.busy) return;
  const generation = moveDialogGeneration;
  const current = () => generation === moveDialogGeneration && $("#move-dialog").open;
  const target = $("#move-target").value.trim();
  const confirmBtn = $('#move-dialog [data-act="confirm"]');
  if (!current() || confirmBtn.disabled || !target || target !== moveUi.previewed || !moveUi.previewId) return;
  const token = moveUi.previewId;
  moveUi.previewId = null;
  moveUi.previewed = "";
  moveUi.busy = true;
  $("#move-target").disabled = true;
  confirmBtn.disabled = true;
  $("#move-dialog").scrollTop = 0;
  moveStatus("Moving cards in Anki…");
  try {
    const r = await postJson("/api/move", { nids: moveUi.nids, source: moveUi.source, target, preview_id: token, label: moveUi.label });
    if (!current()) return;
    moveUi.lastMoveId = r.id;
    moveUi.previewed = "";
    $("#move-preview").innerHTML = "";
    $("#move-cards").innerHTML = "";
    confirmBtn.textContent = "Move cards";
    moveStatus(r.moved
      ? `Moved <b>${r.moved}</b> card${r.moved === 1 ? "" : "s"} to <b>${escapeHtml(r.target)}</b>.
         <button type="button" class="move-undo" data-id="${escapeHtml(r.id)}">Undo</button>`
      : "Those cards were already in that deck. Nothing changed.", "ok");
    $("#move-status .move-undo")?.addEventListener("click", (e) => undoMove(e.target.dataset.id));
    loadDecks();
    if ($("#move-dialog .move-history")?.open) loadMoveHistory();
  } catch (e) {
    if (!current()) return;
    $("#move-preview").innerHTML = "";
    confirmBtn.textContent = "Move cards";
    moveStatus(escapeHtml(e.message) + " Press Enter in the deck field to refresh the summary.", "error");
    if ($("#move-dialog .move-history")?.open) loadMoveHistory();
  } finally {
    if (generation === moveDialogGeneration) {
      moveUi.busy = false;
      $("#move-target").disabled = false;
    }
  }
}

async function undoMove(id) {
  moveStatus("Putting cards back…");
  try {
    const r = await postJson(`/api/moves/${encodeURIComponent(id)}/undo`, {});
    const skipped = r.skipped
      ? ` ${r.skipped} card${r.skipped === 1 ? " was" : "s were"} left alone because ${r.skipped === 1 ? "it was" : "they were"} moved again since.` : "";
    moveStatus(`Undone: <b>${r.restored}</b> card${r.restored === 1 ? "" : "s"} put back.${skipped}`, "ok");
    loadDecks();
    if ($("#move-dialog .move-history")?.open) loadMoveHistory();
  } catch (e) {
    moveStatus(escapeHtml(e.message), "error");
  }
}

async function loadMoveHistory() {
  const list = $("#move-history-list");
  if (!list) return;
  list.textContent = "Loading…";
  try {
    const { moves } = await fetch("/api/moves").then((r) => r.json());
    if (!moves?.length) { list.innerHTML = `<p class="muted">No changes yet.</p>`; return; }
    list.innerHTML = moves.map((m) => {
      const when = new Date((m.created || 0) * 1000).toLocaleString();
      const from = (m.from_decks || []).join(", ");
      const action = m.status === "undone"
        ? `<span class="muted">Undone</span>`
        : `<button type="button" class="move-undo" data-id="${escapeHtml(m.id)}">Undo</button>`;
      return `<div class="move-history-row">
        <div>${m.action === "suspend" || m.action === "unsuspend"
            ? `<b>${m.cards}</b> cards ${m.action}ed${m.target ? ` in <b>${escapeHtml(m.target)}</b>` : ""}`
            : `<b>${m.cards}</b> cards → <b>${escapeHtml(m.target)}</b>`}
          <div class="muted" title="${escapeHtml(from)}">${escapeHtml(when)}${m.label ? ` · “${escapeHtml(m.label)}”` : ""}</div></div>
        ${m.status === "pending" || m.status === "uncertain" ? '<span class="muted">Outcome unconfirmed — recovery available</span>' : ""}
        ${action}</div>`;
    }).join("");
    list.querySelectorAll(".move-undo").forEach((b) =>
      b.addEventListener("click", () => undoMove(b.dataset.id)));
  } catch {
    list.textContent = "Couldn't load move history.";
  }
}

function hideAssistPlan() {
  const el = $("#assist-plan");
  if (el) { el.hidden = true; el.innerHTML = ""; }
}

function renderAssistPlan(plan) {
  const el = $("#assist-plan");
  if (!el) return;
  const chips = [];
  const add = (label, val, cls) => {
    if (!val) return;
    chips.push(
      `<span class="plan-chip ${cls}"><b>${escapeHtml(label)}</b> ${escapeHtml(val)}</span>`
    );
  };
  (plan.tag_filters || []).forEach((t) => add("tag:", t, "plan-tag"));
  if ((plan.any_tags || []).length) {
    add("any tag:", plan.any_tags.join("  or  "), "plan-tag plan-or");
  }
  if (plan.keywords) add("text:", plan.keywords, "plan-kw");
  if ((plan.any_keywords || []).length) {
    add("any text:", plan.any_keywords.join("  or  "), "plan-kw plan-or");
  }

  if (!chips.length && !plan.explanation) { hideAssistPlan(); return; }
  el.hidden = false;
  el.innerHTML = `
    <div class="assist-plan-row">
      <span class="assist-plan-label">AI search</span>
      ${chips.join("")}
    </div>
    ${plan.explanation
      ? `<div class="assist-plan-note">${escapeHtml(plan.explanation)}</div>`
      : ""}
  `;
}

// ---------------------------------------------------------------------------
// Tutor mode — multi-turn tutor that grounds answers in the deck via agentic
// card search (search_deck + read_note) and cites the cards it used.
// ---------------------------------------------------------------------------

function renderTutor() {
  const results = $("#results");
  results.innerHTML = `
    <div class="tutor-shell" id="tutor-shell">
      <div class="tutor-main">
        <div class="tutor-toolbar">
          <div class="tutor-controls tutor-session">
            <button type="button" id="ambient-toggle" aria-pressed="false">Ambient</button>
            <button type="button" id="precept-card" hidden>Precept this card</button>
            <button type="button" id="live-toggle" aria-haspopup="dialog">Live</button>
            <output id="tutor-usage" aria-live="off">
              <strong id="tutor-cost"></strong>
              <span>Tokens · <span id="tutor-tokens"></span></span>
            </output>
          </div>
          <div class="tutor-controls tutor-actions">
            <label for="tutor-text-size">Text size</label>
            <select id="tutor-text-size">
              <option value="0.75">Small</option><option value="1">Default</option>
              <option value="1.25">Large</option><option value="1.5">Extra large</option>
            </select>
            <button type="button" id="tutor-open-settings">Settings</button>
            <button type="button" id="ambient-prompt-toggle" aria-expanded="false" aria-controls="tutor-messages" hidden>Show prompt</button>
            <button type="button" id="tutor-clear-chat">Clear chat</button>
          </div>
        </div>
        <dialog id="live-dialog" class="tutor-settings-dialog" aria-labelledby="live-title">
          <div class="tutor-settings-heading">
            <h2 id="live-title">Live review</h2>
            <button type="button" id="live-close">Close</button>
          </div>
          <p id="live-help" class="muted">Enable Tools → Anki Agent Live once per Anki profile. Uncheck it to turn it off. Install or update the optional add-on under Tutor → Ambient.</p>
          <p id="live-status" role="status"></p>
          <fieldset id="live-panel">
            <div id="live-start" hidden>
              <label for="live-deck">Deck name</label>
              <div class="live-row">
                <input id="live-deck" placeholder="Deck or Deck::Subdeck">
                <button type="button" id="live-begin">Start review</button>
              </div>
            </div>
            <div id="live-question"></div>
            <div id="live-answer" hidden></div>
            <button type="button" id="live-flip" hidden>Show answer</button>
            <div id="live-grades" hidden>
              <p class="muted">Choosing a grade records it in Anki.</p>
              <div class="live-row">
                <button type="button" data-grade="1">Again</button>
                <button type="button" data-grade="2">Hard</button>
                <button type="button" data-grade="3">Good</button>
                <button type="button" data-grade="4">Easy</button>
              </div>
            </div>
            <div id="live-actions" hidden>
              <div class="live-row">
                <select id="live-flag" aria-label="Card flag">
                  <option value="0">No flag</option><option value="1">Red</option><option value="2">Orange</option>
                  <option value="3">Green</option><option value="4">Blue</option><option value="5">Pink</option>
                  <option value="6">Turquoise</option><option value="7">Purple</option>
                </select>
                <button type="button" id="live-apply-flag">Set flag</button>
                <button type="button" id="live-browser">Show in Browser</button>
              </div>
            </div>
            <p class="muted" id="live-history"></p>
            <div class="live-row">
              <button type="button" id="live-refresh">Refresh</button>
              <button type="button" id="live-undo" disabled>Undo last grade</button>
              <button type="button" id="live-selected">Check Browser selection</button>
            </div>
            <p class="muted" id="live-selection" role="status"></p>
          </fieldset>
        </dialog>
        <dialog id="ambient-dialog" class="tutor-settings-dialog" aria-labelledby="ambient-title">
          <div class="tutor-settings-heading">
            <h2 id="ambient-title">Ambient Tutor</h2>
            <button type="button" id="ambient-close">Not now</button>
          </div>
          <p class="ambient-intro" id="ambient-intro"></p>
          <div class="ambient-connection" role="status" aria-live="polite" aria-atomic="true">
            <strong id="ambient-status"></strong>
            <p id="ambient-instructions"></p>
          </div>
          <p class="muted" id="ambient-install-status" role="status" hidden></p>
          <div id="ambient-session" hidden>
            <p id="ambient-scope"></p>
            <div class="ambient-style-options">
              <label for="ambient-style">Style</label>
              <select id="ambient-style" aria-describedby="ambient-style-help">
                <option value="full">Full explanation</option>
                <option value="preceptor">Preceptor on every card</option>
                <option value="ondemand">Preceptor when I ask</option>
              </select>
              <p class="muted" id="ambient-style-help"></p>
            </div>
            <div id="ambient-preview-options">
              <label><input type="checkbox" id="ambient-lookahead" checked>
                Prepare one card ahead</label>
              <p class="muted">When the question appears, Tutor also sends the likely next card to your model. It can use credits even if the order changes.</p>
              <p class="muted">With either setting, <strong>Again</strong> keeps the explanation in memory until Good, Easy, the next Anki day or you quit Desktop.</p>
            </div>
            <p class="muted"><span id="ambient-send-note"></span>
              <span id="ambient-cost-note"></span> Ambient chats stay out of saved history.
              Click Stop Ambient to end the session.</p>
          </div>
          <div class="tutor-settings-actions">
            <a id="ambient-download" href="/api/ambient/addon" download hidden>Download add-on</a>
            <button type="button" id="ambient-install" hidden>Install in Anki…</button>
            <button type="button" id="ambient-open" hidden>Open Anki</button>
            <button type="button" id="ambient-retry" hidden>Check again</button>
            <button type="button" id="ambient-start" hidden disabled>Start Ambient</button>
          </div>
          <details id="ambient-help" hidden>
            <summary>Having trouble connecting?</summary>
            <p class="muted">In Anki, open Tools → Add-ons. If Anki Agent is listed, make sure it’s enabled and restart Anki.</p>
            <p class="muted">If it’s missing, choose Get Add-ons and paste <code>1115347001</code>, or use Install from file with AnkiAgentAmbient.ankiaddon. Install one copy and restart Anki.</p>
            <button type="button" id="ambient-reveal" hidden>Show add-on in Finder</button>
          </details>
        </dialog>
        <div class="tutor-messages" id="tutor-messages"></div>
        <div id="preceptor-actions" hidden>
          <button type="button" id="preceptor-hint">Give me a hint</button>
          <button type="button" id="preceptor-explain">Show full explanation</button>
        </div>
        <form class="tutor-composer" id="tutor-composer" autocomplete="off">
          <div class="tutor-composer-box">
            <textarea id="tutor-input" rows="1"
                      placeholder="${escapeHtml(TUTOR_UI.placeholder)}"
                      spellcheck="true"></textarea>
            <button type="button" class="tutor-send" id="tutor-send"></button>
          </div>
        </form>
      </div>
      <aside class="tutor-sources-rail" id="tutor-sources-rail" hidden>
        <div class="tutor-sources-head">Sources</div>
        <button id="sources-toggle" type="button" aria-controls="tutor-sources-list" aria-expanded="false">Sources</button>
        <div class="tutor-sources-list" id="tutor-sources-list"></div>
      </aside>
    </div>
  `;
  $("#result-count").textContent = "";
  $("#result-timing").textContent = "";

  const input = $("#tutor-input");
  autoGrow(input);
  input.addEventListener("input", () => { autoGrow(input); updateComposerButton(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submitTutor();
    }
  });
  $("#tutor-composer").addEventListener("submit", (e) => {
    e.preventDefault();
    submitTutor();
  });
  // One button, two jobs (as in ChatGPT / Claude): Send when idle, Stop while
  // the reply is generating.
  $("#tutor-send").addEventListener("click", () => {
    if (state.tutorPending) stopTutor();
    else submitTutor();
  });

  renderTutorMessages();
  $("#tutor-clear-chat").addEventListener("click", () => resetTutor());
  $("#ambient-prompt-toggle").addEventListener("click", () => {
    if (!ambient?.revealed) return;
    ambient.showPrompt = !ambient.showPrompt;
    renderTutorMessages();
    if (ambient.showPrompt) $("#tutor-messages").scrollTop = 0;
  });
  $("#tutor-open-settings").addEventListener("click", openTutorSettings);
  $("#sources-toggle").addEventListener("click", (event) => {
    setSourcesExpanded(event.currentTarget.getAttribute("aria-expanded") !== "true");
  });
  bindAmbient();
  bindLive();
  applyTutorTextScale(readTutorTextScale());
  $("#tutor-text-size").addEventListener("change", (event) => setTutorTextScale(event.target.value));
  input.focus();
}

// Ambient is a temporary conversation per presentation of a card. Keep the
// normal chat and draft aside so neither is sent to the model or overwritten.
let ambient = null;
const AMBIENT_UNDO_LIMIT = 3;
const LOOKAHEAD_KEY = "ankiagent.ambientLookahead";
const AMBIENT_STYLE_KEY = "ankiagent.ambientStyle";
const AMBIENT_STYLE_HELP = {
  full: "See the whole explanation when you flip.",
  preceptor: "After you flip, Tutor asks you to explain the answer, then fills the gaps with hints. Replies and hints use extra requests. Uses its own instructions instead of your saved Ambient ones.",
  ondemand: "Nothing is sent to your model while you review. Flip a card and click Precept this card when you want help with it.",
};
// Keep only completed first replies in memory, outside persisted chat history.
const againCards = new Map();
let againDay = null;
let rolloverTimer;

function addUsage(previous, current) {
  const number = n => Number.isFinite(n) && n >= 0 ? n : 0;
  return {
    input_tokens: number(previous?.input_tokens) + number(current.input_tokens),
    output_tokens: number(previous?.output_tokens) + number(current.output_tokens),
    cost_usd: number(previous?.cost_usd) + number(current.cost_usd),
    estimated: !!(previous?.estimated || current.estimated),
    unpriced: !!(previous?.unpriced || current.unpriced),
  };
}

function renderTutorUsage() {
  const display = $("#tutor-usage");
  if (!display) return;
  let usage = (ambient || state).tutorUsage;
  // A follow-up and the next explanation may stream at the same time.
  for (const turn of ambient?.pending || []) {
    if (turn.usage) usage = addUsage(usage, turn.usage);
  }
  const cost = usage?.cost_usd || 0;
  const amount = cost > 0 && cost < .0001 ? "<$0.0001" : "$" + cost.toFixed(cost < 1 ? 4 : 2);
  const input = (usage?.input_tokens || 0).toLocaleString("en-US");
  const output = (usage?.output_tokens || 0).toLocaleString("en-US");
  $("#tutor-cost").textContent = usage?.unpriced ? "Cost unavailable" : "Est. " + amount;
  $("#tutor-tokens").textContent = (usage?.estimated ? "≈ " : "") + input + " in · " + output + " out";
  display.title = (ambient ? "Ambient session" : "Tutor chat") +
    " · " + input + " input tokens · " + output + " output tokens. " +
    (usage?.estimated ? "Includes estimated token counts for unfinished or unreported calls. " : "") +
    (usage?.unpriced ? "Pricing unavailable for this model." : "Estimated USD using provider cost or model rates, including tool rounds and retries.");
  display.setAttribute("aria-label", $("#tutor-cost").textContent + ". " + display.title);
}

function ambientReady(status) {
  return ["connected", "ambient_only", "legacy"].includes(status);
}

function updateAmbientActions(status) {
  const api = window.pywebview?.api;
  const update = status === "legacy" || status === "ambient_only";
  const offerInstall = update || status === "missing" || status === "confirm";
  const ready = ambientReady(status);
  const installed = status === "installed" || status === "disabled";
  $("#ambient-install").hidden = !offerInstall || !api?.open_ambient_addon;
  $("#ambient-install").textContent = update ? "Update add-on…" :
    status === "confirm" ? "Reopen installer…" : "Install in Anki…";
  $("#ambient-download").hidden = !offerInstall || !!api?.open_ambient_addon;
  $("#ambient-open").hidden = !installed || !api?.open_anki;
  $("#ambient-retry").hidden = status !== "error";
  $("#ambient-session").hidden = !ready;
  $("#ambient-preview-options").hidden = !["connected", "ambient_only"].includes(status)
    || $("#ambient-style").value === "ondemand";
  $("#ambient-start").hidden = $("#ambient-start").disabled = !ready;
  $("#ambient-help").hidden = !offerInstall && !installed;
  $("#ambient-reveal").hidden = !api?.reveal_ambient_addon;
}

// Local reviewer controls. Only a deliberate click sends a command. Never replay
// an action on a newer visit when the display changes while a request is in flight.
function bindLive() {
  const dialog = $("#live-dialog");
  let busy = false, card = null, latest = null, timer, generation = 0;
  const status = $("#live-status");
  const grades = ["Again", "Hard", "Good", "Easy"];
  const active = id => dialog.open && id === generation;
  const send = async (action, args = {}) => {
    if (!window.pywebview?.api?.live_review) throw new Error("Open Anki Agent Desktop to use Live controls.");
    const result = await window.pywebview.api.live_review(action, args);
    if (result.error) throw new Error(result.error);
    return result;
  };

  function draw(value) {
    card = value;
    $("#live-question").textContent = value?.question || (value?.visit ? "See the card in Anki." : "");
    $("#live-answer").textContent = value?.answer || "";
    $("#live-answer").hidden = value?.phase !== "answer";
    $("#live-flip").hidden = value?.phase !== "question";
    $("#live-grades").hidden = value?.phase !== "answer";
    $("#live-actions").hidden = !value?.visit;
    $("#live-start").hidden = value?.phase !== "idle";
    if (value?.visit) $("#live-flag").value = String(value.flag);
  }

  async function refresh(id) {
    const value = await send("get_current_card");
    if (!active(id)) return;
    draw(value);
    $("#live-help").hidden = true;
    status.textContent = value.deck || "Open a deck to begin reviewing.";
    const {reviews} = await send("get_session_history", {limit: 10});
    if (!active(id)) return;
    latest = reviews.at(-1);
    $("#live-history").textContent = (reviews.length ? "Recent grades · " : "") + (reviews.map(item =>
      grades[item.grade-1] + (item.undone ? " (undone)" : "")).join(" · ") || "No grades yet.");
    $("#live-undo").disabled = !latest || latest.undone;
    $("#live-undo").textContent = latest && !latest.undone ? "Undo last " + grades[latest.grade-1] : "Undo last grade";
  }

  async function perform(action, args = {}) {
    if (!dialog.open || busy) return;
    const id = generation;
    busy = true;
    const panel = $("#live-panel");
    panel.disabled = true;
    clearTimeout(timer);
    try {
      if (action) {
        const result = await send(action, args);
        if (!active(id)) return;
        if (action === "get_browser_selection") {
          $("#live-selection").textContent = result.open ?
            result.card_ids.length + " selected in scope" : "Open Anki Browser first.";
          return;
        }
        if (action === "open_in_browser") return;
        if (action === "answer_card" || action === "undo_review") {
          draw(null);
          status.textContent = "Checking Anki…";
          await new Promise(resolve => setTimeout(resolve, 350));
        }
      }
      if (active(id)) await refresh(id);
    } catch (error) {
      if (!active(id)) return;
      draw(null);
      $("#live-help").hidden = false;
      $("#live-undo").disabled = true;
      status.textContent = error.message + " Refresh to check the current card.";
    } finally {
      if (active(id)) {
        busy = false;
        panel.disabled = false;
        if (card) timer = setTimeout(checkVisit, 1250);
      }
    }
  }
  async function checkVisit() {
    if (!dialog.open || busy || !card) return;
    const previous = card;
    try {
      const current = await send("get_reviewer_state");
      if (!dialog.open || busy || previous !== card) return;
      if (current.visit !== card.visit || current.flag !== card.flag) return perform();
    } catch {
      if (dialog.open && !busy && previous === card) return perform();
    }
    if (dialog.open && !busy) timer = setTimeout(checkVisit, 1250);
  }
  $("#live-toggle").addEventListener("click", () => {
    // A pending read from a dismissed dialog must never restore its card or undo target.
    ++generation;
    busy = false;
    latest = null;
    $("#live-undo").disabled = true;
    $("#live-undo").textContent = "Undo last grade";
    dialog.showModal();
    $("#live-help").hidden = true;
    $("#live-deck").value = state.deck || "";
    $("#live-selection").textContent = "";
    $("#live-history").textContent = "";
    status.textContent = "Connecting…";
    draw(null);
    return perform();
  });
  dialog.addEventListener("close", () => {
    if (!dialog.open) { clearTimeout(timer); draw(null); }
  });
  $("#live-close").addEventListener("click", () => dialog.close());
  $("#live-refresh").addEventListener("click", () => perform());
  $("#live-begin").addEventListener("click", () => perform("start_review", {deck: $("#live-deck").value.trim()}));
  $("#live-flip").addEventListener("click", () => card && perform("show_answer", {visit: card.visit}));
  $("#live-grades").addEventListener("click", event => {
    const grade = Number(event.target.dataset.grade);
    if (grade && card?.phase === "answer") return perform("answer_card", {visit: card.visit, grade});
  });
  $("#live-apply-flag").addEventListener("click", () => card && perform("flag_card", {visit: card.visit, flag: Number($("#live-flag").value)}));
  $("#live-browser").addEventListener("click", () => card && perform("open_in_browser", {card_ids: [card.card_id]}));
  $("#live-selected").addEventListener("click", () => perform("get_browser_selection"));
  $("#live-undo").addEventListener("click", () => latest && perform("undo_review", {review_id: latest.review_id}));
}

function bindAmbient() {
  const dialog = $("#ambient-dialog");
  const ahead = $("#ambient-lookahead");
  ahead.checked = true;
  try { ahead.checked = localStorage.getItem(LOOKAHEAD_KEY) !== "false"; } catch { /* optional */ }
  ahead.addEventListener("change", () => {
    try { localStorage.setItem(LOOKAHEAD_KEY, String(ahead.checked)); } catch { /* optional */ }
  });
  const style = $("#ambient-style");
  style.value = "full";
  try {
    const saved = localStorage.getItem(AMBIENT_STYLE_KEY);
    if (Object.hasOwn(AMBIENT_STYLE_HELP, saved || "")) style.value = saved;
  } catch { /* optional */ }
  function describeStyle() {
    const asks = style.value === "ondemand";
    $("#ambient-style-help").textContent = AMBIENT_STYLE_HELP[style.value];
    $("#ambient-intro").textContent = asks
      ? "Tutor follows your cards in Anki and waits until you ask for help."
      : `Tutor prepares ${style.value === "preceptor" ? "a question" : "an explanation"} as each card appears in Anki. Flip the card to reveal it.`;
    $("#ambient-send-note").textContent = asks
      ? "Card text goes to your selected provider only when you click Precept this card."
      : "Starting sends card text to your selected provider automatically.";
    $("#ambient-cost-note").textContent = state.model === "openrouter/free"
      ? "Chat is free and subject to rate limits. Optional semantic searches can use credits."
      : asks ? "Each request, reply or hint can use API credits." : "Each card can use API credits, even if you skip it.";
  }
  describeStyle();
  style.addEventListener("change", () => {
    describeStyle();
    updateAmbientActions(dialog.dataset.status);
    try { localStorage.setItem(AMBIENT_STYLE_KEY, style.value); } catch { /* optional */ }
  });
  $("#precept-card").addEventListener("click", preceptCard);
  $("#preceptor-hint").addEventListener("click", () => askPreceptor("Give me a hint."));
  $("#preceptor-explain").addEventListener("click", () => askPreceptor("Show me the full explanation."));
  const feedback = $("#ambient-install-status");
  let timer, generation = 0;
  const steps = {
    checking: ["Checking for Anki…", "Looking for the Ambient Tutor add-on on this computer."],
    missing: ["Install the Anki add-on", "The included add-on tells Tutor when you change or flip cards. Open it in Anki and confirm the installation."],
    confirm: ["Confirm in Anki", "Select your profile if asked, then approve the add-on. Keep this window open while we check for it."],
    installed: ["Add-on installed", "If Anki is open, quit it completely with ⌘Q. Then open Anki and select your profile. We’ll check the connection automatically."],
    disabled: ["Enable the add-on", "In Anki, go to Tools → Add-ons. Enable Anki Agent, then quit and reopen Anki."],
    connected: ["Connected to Anki", "Start Ambient, then review a card in Anki. Press Space or click Show Answer to flip it."],
    ambient_only: ["Connected to Ambient Tutor", "Start Ambient now, or update the add-on and restart Anki to use Live controls too."],
    legacy: ["Add-on update available", "Update the optional add-on and restart Anki for Live controls and question-side preparation. Enable Live separately in Anki’s Tools menu."],
    no_cards: ["No review cards found", "Sync your cards in Anki. Choose a deck with cards in Setup or use Refresh deck in Search."],
    unsupported: ["Live review unavailable", "Use a local Anki profile on Mac or Linux. You can still use Search and Tutor."],
    error: ["Couldn’t check the connection", "Keep Anki Agent open and try again. You can return to Ambient from Tutor at any time."],
  };
  function showStep(status) {
    if (dialog.dataset.status === status) return;
    dialog.dataset.status = status;
    const [title, detail] = steps[status];
    $("#ambient-status").textContent = title;
    $("#ambient-instructions").textContent = detail;
    feedback.hidden = true;
    if (ambientReady(status)) {
      const deck = state.deck || $("#deck-name").textContent || "All decks";
      const model = $("#desktop-model-name").textContent || state.model;
      $("#ambient-scope").textContent = [deck, model].filter(Boolean).join(" · ");
      describeStyle();
    }
    updateAmbientActions(status);
  }
  function cancelChecks() {
    ++generation;
    clearTimeout(timer);
  }
  async function check() {
    const current = generation;
    let status;
    try {
      const response = await fetch("/api/ambient/status", {cache: "no-store"});
      if (!response.ok) throw new Error();
      status = (await response.json()).status;
      if (!Object.hasOwn(steps, status)) status = "error";
    } catch {
      status = "error";
    }
    if (!dialog.open || current !== generation || !dialog.isConnected) return;
    if (status === "missing" && dialog.dataset.status === "confirm") status = "confirm";
    showStep(status);
    if (["missing", "confirm", "installed", "disabled", "legacy", "ambient_only"].includes(status)) {
      timer = setTimeout(check, 2000);
    }
  }
  $("#ambient-toggle").addEventListener("click", () => {
    if (ambient) return stopAmbient();
    cancelChecks();
    $("#ambient-help").open = false;
    showStep("checking");
    dialog.showModal();
    return check();
  });
  dialog.addEventListener("close", cancelChecks);
  $("#ambient-close").addEventListener("click", () => dialog.close());
  $("#ambient-retry").addEventListener("click", () => { showStep("checking"); return check(); });
  function nativeAction(id, action, failure) {
    const button = $(id);
    button.addEventListener("click", async () => {
      const current = generation;
      button.disabled = true;
      try {
        await window.pywebview.api[action]();
        if (dialog.open && current === generation && action === "open_ambient_addon"
            && dialog.dataset.status === "missing") showStep("confirm");
      } catch {
        if (dialog.open && current === generation) {
          feedback.hidden = false;
          feedback.textContent = failure;
          $("#ambient-help").open = true;
        }
      } finally {
        button.disabled = false;
      }
    });
  }
  nativeAction("#ambient-install", "open_ambient_addon", "Couldn’t open Anki. Make sure Anki is installed, or install from Finder below.");
  nativeAction("#ambient-open", "open_anki", "Open Anki from Applications and select your profile.");
  nativeAction("#ambient-reveal", "reveal_ambient_addon", "Couldn’t show the file. Try reopening Anki Agent.");
  $("#ambient-start").addEventListener("click", () => {
    if (!dialog.open || !ambientReady(dialog.dataset.status)) return;
    dialog.close();
    startAmbient();
  });
}

function startAmbient() {
  if (ambient || !isChat(state.mode) || state.tutorPending) return;
  const style = $("#ambient-style").value;
  const onDemand = style === "ondemand";
  const lookahead = !onDemand && $("#ambient-lookahead").checked && $("#ambient-dialog").dataset.status !== "legacy";
  const stream = new EventSource("/api/ambient/events?" + new URLSearchParams({
    deck: state.deck, lookahead: lookahead ? "1" : "0",
  }));
  const input = $("#tutor-input");
  ambient = { stream, savedMessages: state.tutorMessages, draft: input.value, phase: "connecting",
    tutorUsage: null, showPrompt: false, card: null, recent: new Map(),
    pending: new Set(), lookahead, queued: null, preceptor: onDemand || style === "preceptor", onDemand, current: null };
  state.tutorMessages = [];
  input.value = "";
  if (ambient.preceptor) input.placeholder = "Explain your thinking…";
  $("#ambient-toggle").textContent = "Stop Ambient";
  $("#ambient-toggle").setAttribute("aria-pressed", "true");
  $("#tutor-clear-chat").hidden = true;
  renderTutorMessages();
  stream.onmessage = ({data}) => {
    if (ambient?.stream === stream) handleReviewEvent(JSON.parse(data));
  };
  stream.onerror = () => {
    if (ambient?.stream === stream) handleReviewEvent({phase: "disconnected"});
  };
}

function stopAmbient() {
  if (!ambient) return;
  ambient.stream.close();
  cancelLookahead();
  cancelTutorRequest();
  $("#image-viewer").close();
  state.tutorMessages = ambient.savedMessages;
  const input = $("#tutor-input");
  input.value = ambient.draft;
  input.placeholder = TUTOR_UI.placeholder;
  ambient = null;
  $("#ambient-toggle").textContent = "Ambient";
  $("#ambient-toggle").setAttribute("aria-pressed", "false");
  $("#tutor-clear-chat").hidden = false;
  $("#tutor-composer").hidden = false;
  autoGrow(input);
  renderTutorMessages();
}

function cancelLookahead() {
  if (!ambient?.queued) return;
  const {turn} = ambient.queued;
  ambient.queued = null;
  turn?.controller.abort();
}

function reviewDay(dayCutoff) {
  // Anki's study day can roll over hours after local midnight.
  const tomorrow = new Date();
  tomorrow.setHours(24, 0, 0, 0);
  const now = Date.now();
  const day = Number.isSafeInteger(dayCutoff) && dayCutoff * 1000 > now && dayCutoff * 1000 < now + 172800000
    ? dayCutoff : tomorrow.getTime() / 1000;
  if (day !== againDay) {
    againCards.clear();
    ambient.recent.clear();
    cancelLookahead();
    againDay = day;
    clearTimeout(rolloverTimer);
    rolloverTimer = setTimeout(() => {
      againCards.clear();
      ambient?.recent.clear();
      cancelLookahead();
      againDay = null;
    }, day * 1000 - now);
    rolloverTimer.unref?.(); // Allow a headless Node test process to exit.
  }
}

function ambientCard({cardId, text, reps}) {
  const key = JSON.stringify([cardId, text, state.deck, state.model, state.effort, againDay, ambient.preceptor]);
  // Undo restores the pre-grade repetition count. A scheduled repeat advances it.
  return {cardId, key, reps, undoKey: JSON.stringify([key, reps]), day: againDay};
}

function cachedReply(card) {
  const again = againCards.get(card.cardId);
  if (again?.key === card.key && again.reps === card.reps) return again.messages;
  return ambient.recent.get(card.undoKey);
}

function recordGrade({review, cardId, grade, reps}) {
  const card = ambient.card;
  if (review !== ambient.review || card?.cardId !== cardId || card.day !== againDay) return;
  if (grade === 3 || grade === 4) {
    againCards.delete(cardId);
    card.retry = false;
  } else if (grade === 1 || (grade === 2 && againCards.has(cardId))) {
    card.retry = true;
    card.retryReps = reps;
    rememberAgain(card);
  }
}

function rememberAgain(card) {
  if (!card.retry || !card.messages || card.day !== againDay || ambient?.card !== card) return;
  // Drop tool traces, follow-ups and uncited search results from the longer cache.
  const [prompt, reply] = card.messages;
  const sources = reply.sources.filter(source => source.cited);
  againCards.set(card.cardId, {key: card.key, reps: card.retryReps,
    messages: [prompt, {role: "assistant", content: reply.content, sources}]});
}

function prepareLookahead(next) {
  if (!ambient.lookahead || !next?.cardId || !next.text || next.cardId === ambient.card?.cardId) return;
  const card = ambientCard(next);
  if (ambient.queued?.undoKey === card.undoKey) return;
  cancelLookahead();
  if (cachedReply(card)) return;
  ambient.queued = card;
  requestTutor(next.text, next.cardId, card);
}

function switchAmbientCard(event) {
  const {card, recent, queued} = ambient;
  if (card?.messages && card.day === againDay) recent.set(card.undoKey, card.messages);
  const next = event && ambientCard(event);
  const restored = next && cachedReply(next);
  recent.delete(next?.undoKey);
  if (recent.size > AMBIENT_UNDO_LIMIT) recent.delete(recent.keys().next().value);
  if (next && !restored && queued?.undoKey === next.undoKey) {
    ambient.queued = null;
    ambient.card = queued;
    if (queued.turn) showTutorTurn(queued.turn);
    else state.tutorMessages = queued.messages.slice();
  } else {
    cancelLookahead();
    ambient.card = next;
    if (next) next.messages = restored;
    state.tutorMessages = restored ? restored.slice() : [];
  }
}

function handleReviewEvent(event) {
  if (!ambient) return;
  const {phase, review, text, cardId} = event;
  if (phase === "profile" || phase === "setup") againCards.clear();
  if (phase === "setup") return stopAmbient();
  if (phase === "unsupported") ambient.stream.close();
  if (phase === "graded") return recordGrade(event);
  const card = phase === "question" || phase === "answer";
  if (card && (!review || !text || !cardId)) return;
  // Enabling on the back is valid. A late flip for an older card must
  // never unlock the current explanation.
  if (phase === "answer" && ambient.review && review !== ambient.review) return;
  if (ambient.phase === phase && ambient.review === review) return;
  if (card) reviewDay(event.dayCutoff);
  const changed = review !== ambient.review;
  ambient.phase = phase;
  ambient.review = review;
  ambient.revealed = phase === "answer";
  ambient.current = card ? {text, cardId} : null;
  if (changed) {
    ambient.showPrompt = false;
    cancelTutorRequest();
    $("#image-viewer").close();
    switchAmbientCard(card ? event : null);
    $("#tutor-input").value = "";
  }
  if (ambient.revealed) {
    // A message needs the card before it, so wait for Precept this card.
    $("#tutor-composer").hidden = ambient.onDemand && !state.tutorMessages.length;
    autoGrow($("#tutor-input"));
  }
  if (changed && card && !ambient.onDemand && !ambient.card.messages && !state.tutorPending) requestTutor(text, cardId);
  else renderTutorMessages();
  // Start both requests on the question side. Flipping only reveals the current turn.
  if (changed && phase === "question") prepareLookahead(event.next);
}

function renderAmbientWaiting(list) {
  // Keep even intermediate text, search traces and source images out of
  // the DOM until the corresponding answer-side event arrives.
  $("#tutor-composer").hidden = true;
  $("#tutor-shell").classList.remove("has-sources");
  setSourcesExpanded(false);
  $("#tutor-sources-rail").hidden = true;
  $("#tutor-sources-list").innerHTML = "";
  const states = {
    connecting: ["Connecting to Anki…", ""],
    disconnected: ["Waiting for Anki", "Open Anki with the Ambient Tutor add-on enabled. If you just installed it, restart Anki."],
    idle: ["Connected to Anki", ambient.onDemand
      ? "Start reviewing. Nothing is sent until you ask for help." : "Start reviewing to get an explanation with each answer."],
    unsupported: ["Live review unavailable", "Choose an Anki profile on Mac or Linux."],
    profile: ["Different Anki profile", "Open the profile you selected in Setup."],
    outside: ["Outside the selected deck", "Review a card in the selected deck or change your deck selection."],
    missing: ["Card missing from the index", "Use Refresh deck in Search, then start Ambient again."],
    empty: ["No card text", "Tutor needs text to explain this card. Continue reviewing in Anki."],
    question: ["Flip the card in Anki", ambient.onDemand && !state.tutorMessages.length
      ? "You can ask for help after you flip." : state.tutorPending ? `Preparing your ${ambient.preceptor ? "question" : "explanation"}…`
      : ambient.preceptor ? "Your question is ready." : "Your response is ready."],
  };
  const [title, detail] = states[ambient.phase] || states.disconnected;
  list.innerHTML = `<div class="tutor-empty" role="status">
    <div class="tutor-empty-title">${title}</div>
    <div class="tutor-empty-sub">${detail}</div>
  </div>`;
}

const TUTOR_TEXT_SCALES = [0.75, 1, 1.25, 1.5];

const CHAT_HISTORY_KEY = "ankiagent.chatHistory";
const CLEAR_CHAT_KEY = "ankiagent.clearChatOnClose";

function readClearChatOnClose() {
  try { return localStorage.getItem(CLEAR_CHAT_KEY) !== "false"; }
  catch { return true; }
}

function persistChatHistory() {
  try {
    if (readClearChatOnClose()) {
      localStorage.removeItem(CHAT_HISTORY_KEY);
    } else {
      const tutor = (ambient?.savedMessages ?? state.tutorMessages).map(savedTutorMessage);
      localStorage.setItem(CHAT_HISTORY_KEY, JSON.stringify({ tutor, usage: state.tutorUsage || undefined }));
    }
    return true;
  } catch {
    $("#chat-history-status").textContent = "Couldn't save chat history on this device. Keep the app open to retain this chat.";
    return false;
  }
}

function savedTutorMessage({role, content, sources, debug, thinkingOpen, stopped, error}) {
  return {role, content, sources, debug, thinkingOpen, stopped, error};
}

function restoreChatHistory() {
  if (readClearChatOnClose()) { persistChatHistory(); return; }
  try {
    const saved = JSON.parse(localStorage.getItem(CHAT_HISTORY_KEY) || "{}");
    if (Array.isArray(saved?.tutor)) {
      state.tutorMessages = saved.tutor.filter(m => m &&
        ["user", "assistant"].includes(m.role) && typeof m.content === "string")
        .map(savedTutorMessage);
      state.tutorUsage = saved.usage ? addUsage(null, saved.usage) : null;
    }
  } catch { /* Ignore a damaged history file; the current chat stays usable. */ }
}

function setClearChatOnClose(enabled) {
  try {
    localStorage.setItem(CLEAR_CHAT_KEY, String(enabled));
    $("#chat-history-status").textContent = "";
    persistChatHistory();
  } catch {
    $("#chat-history-status").textContent = "Couldn't save this preference. Please try again.";
  }
  $("#clear-chat-on-close").checked = readClearChatOnClose();
}

function handleChatWindowClose() {
  if ($("#live-dialog")?.open) $("#live-dialog").close();
  const setup = $("#ambient-dialog");
  if (setup?.open) setup.close();
  stopAmbient();
  if (readClearChatOnClose()) resetTutor();
  else {
    if (state.tutorPending) stopTutor();
    persistChatHistory();
  }
}

function readTutorTextScale() {
  try {
    const value = Number(localStorage.getItem("ankiagent.tutorTextScale"));
    return TUTOR_TEXT_SCALES.includes(value) ? value : 1;
  } catch { return 1; }
}

function applyTutorTextScale(value) {
  if (state.mode === "tutor") {
    $("#tutor-shell")?.style.setProperty("--tutor-text-scale", String(value));
    const picker = $("#tutor-text-size");
    if (picker) picker.value = String(value);
  }
  const settingsPicker = $("#tutor-settings-size");
  if (settingsPicker) settingsPicker.value = String(value);
}

function setTutorTextScale(raw) {
  const value = Number(raw);
  if (!TUTOR_TEXT_SCALES.includes(value)) return false;
  try { localStorage.setItem("ankiagent.tutorTextScale", String(value)); } catch { /* Still resize this view. */ }
  applyTutorTextScale(value);
  return true;
}

let tutorSettingsRequest = 0;
let tutorPromptDefaults = null;
let promptMode = "tutor";
let promptDrafts = {};

function promptEndpoint() {
  return promptMode === "ambient" ? "/api/tutor/settings?mode=ambient" : "/api/tutor/settings";
}

function promptFields() {
  return {system_prompt: $("#tutor-system-prompt").value, first_turn_format: $("#tutor-first-turn").value};
}

function bindTutorSettings() {
  window.openTutorSettings = openTutorSettings;
  $("#tutor-settings-close").addEventListener("click", () => $("#tutor-settings-dialog").close());
  $("#tutor-settings-size").addEventListener("change", (event) => setTutorTextScale(event.target.value));
  $("#clear-chat-on-close").addEventListener("change", (event) => setClearChatOnClose(event.target.checked));
  $("#tutor-prompt-mode").addEventListener("change", (event) => {
    if (tutorPromptDefaults) promptDrafts[promptMode] = promptFields();
    return loadTutorPrompts(event.target.value);
  });
  $("#tutor-prompt-reset").addEventListener("click", () => {
    if (!tutorPromptDefaults) return;
    $("#tutor-system-prompt").value = tutorPromptDefaults.system_prompt;
    $("#tutor-first-turn").value = tutorPromptDefaults.first_turn_format;
    $("#tutor-settings-status").textContent = "Defaults restored in the editor. Click Save instructions to apply.";
  });
  $("#tutor-settings-form").addEventListener("submit", saveTutorSettings);
}

async function openTutorSettings() {
  const dialog = $("#tutor-settings-dialog");
  if (dialog.open) return;
  dialog.showModal();
  applyTutorTextScale(readTutorTextScale());
  $("#tutor-prompt-mode").disabled = false;
  $("#clear-chat-on-close").checked = readClearChatOnClose();
  $("#chat-history-status").textContent = "";
  promptDrafts = {};
  return loadTutorPrompts(ambient ? "ambient" : "tutor");
}

async function loadTutorPrompts(mode) {
  const dialog = $("#tutor-settings-dialog");
  promptMode = mode;
  $("#tutor-prompt-mode").value = mode;
  $("#tutor-prompt-help").textContent = mode === "ambient"
    ? "Applies to Ambient cards and follow-ups. Expand First-reply instructions below to edit the sections shown on each new card."
    : "Applies to regular Tutor chats. Ambient Tutor has separate instructions.";
  const request = ++tutorSettingsRequest;
  tutorPromptDefaults = null;
  $("#tutor-prompt-fields").disabled = true;
  $("#tutor-system-prompt").value = "";
  $("#tutor-first-turn").value = "";
  $("#tutor-settings-status").textContent = "Loading instructions…";
  try {
    const response = await fetch(promptEndpoint(), {cache: "no-store"});
    const data = await response.json();
    if (request !== tutorSettingsRequest || !dialog.open) return;
    if (!response.ok) throw new Error(data.error || "Couldn't load Tutor settings. Close and reopen to try again.");
    tutorPromptDefaults = data.defaults;
    const values = promptDrafts[mode] || data.settings;
    $("#tutor-system-prompt").value = values.system_prompt;
    $("#tutor-first-turn").value = values.first_turn_format;
    $("#tutor-prompt-fields").disabled = false;
    $("#tutor-settings-status").textContent = "";
  } catch (error) {
    if (request === tutorSettingsRequest && dialog.open) $("#tutor-settings-status").textContent = error.message;
  }
}

async function saveTutorSettings(event) {
  event.preventDefault();
  const request = ++tutorSettingsRequest;
  const mode = promptMode;
  const dialog = $("#tutor-settings-dialog");
  $("#tutor-prompt-mode").disabled = true;
  $("#tutor-prompt-fields").disabled = true;
  $("#tutor-settings-status").textContent = "Saving instructions…";
  try {
    const response = await fetch(promptEndpoint(), {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(promptFields()),
    });
    const data = await response.json();
    if (response.ok && mode === "ambient") {
      againCards.clear();
      cancelLookahead();
      if (ambient) {
        ambient.recent.clear();
        ambient.card = null; // An in-flight reply still belongs to the old prompt.
      }
    }
    if (request !== tutorSettingsRequest || !dialog.open) return;
    if (!response.ok) throw new Error(data.error || "Couldn't save Tutor settings. Please try again.");
    $("#tutor-settings-status").textContent = promptMode === "ambient"
      ? "Saved for Ambient Tutor. Changes apply to the next card or follow-up."
      : "Saved for Tutor. Changes apply to the next message.";
  } catch (error) {
    if (request === tutorSettingsRequest && dialog.open) $("#tutor-settings-status").textContent = error.message;
  } finally {
    if (request === tutorSettingsRequest) {
      $("#tutor-prompt-mode").disabled = false;
      $("#tutor-prompt-fields").disabled = false;
    }
  }
}

function autoGrow(ta) {
  if (!ta) return;
  ta.style.height = "auto";
  const max = 180;
  ta.style.height = Math.min(ta.scrollHeight, max) + "px";
}

const SEND_ICON = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const STOP_ICON = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><rect x="5" y="5" width="14" height="14" rx="2.5" fill="currentColor"/></svg>`;

function updateComposerButton() {
  const toggle = $("#ambient-toggle");
  if (toggle) toggle.disabled = !ambient && state.tutorPending;
  const btn = $("#tutor-send");
  if (!btn) return;
  const stopping = state.tutorPending;
  const mode = stopping ? "stop" : "send";
  if (btn.dataset.mode !== mode) {
    btn.dataset.mode = mode;
    btn.innerHTML = stopping ? STOP_ICON : SEND_ICON;
    btn.classList.toggle("is-stop", stopping);
    btn.title = stopping ? "Stop generating" : "Send message";
    btn.setAttribute("aria-label", btn.title);
  }
  btn.disabled = !stopping && !$("#tutor-input")?.value.trim();
}

function visibleTutorText(content) {
  return content.replace(
    /^\s*(?:#{1,6}\s*)?[*_ ]*(?:high[ -]yield(?: points?)?|key takeaways?)[*_ ]*(?:[:–—-][*_ ]*|\r?\n|$)\s*/i, ""
  );
}

// Stop the in-flight reply and keep whatever streamed so far.
function stopTutor() {
  if (!state.tutorPending) return;
  const live = state.tutorLive;
  cancelTutorRequest();
  const debug = live?.debug;
  if (debug) {
    debug.streaming = false;
    if (!debug.total_ms && live.startedAt) debug.total_ms = Date.now() - live.startedAt;
  }
  const partial = visibleTutorText(live?.content || "").trim();
  state.tutorMessages.push({
    role: "assistant",
    content: partial,
    sources: [],
    debug,
    thinkingOpen: live?.thinkingOpen,
    stopped: true,
    // An empty stopped turn is display-only; a partial answer stays in the
    // conversation so a follow-up like "continue" has context.
    error: !partial,
  });
  renderTutorMessages();
  $("#tutor-input")?.focus();
}

function cancelTutorRequest() {
  ++state.lastReq;
  state.tutorAbort?.abort();
  state.tutorAbort = null;
  state.tutorPending = false;
  state.tutorLive = null;
}

function resetTutor() {
  stopAmbient();
  cancelTutorRequest();
  $("#image-viewer").close();
  state.tutorMessages = [];
  state.tutorUsage = null;
  persistChatHistory();
  if (isChat(state.mode)) {
    renderTutorMessages();
    const input = $("#tutor-input");
    if (input) {
      input.value = "";
      autoGrow(input);
      input.focus();
    }
  }
}

function renderTutorMessages() {
  if (!ambient) persistChatHistory();
  const list = $("#tutor-messages");
  if (!list) return;
  renderTutorUsage();
  const prompt = $("#ambient-prompt-toggle");
  prompt.hidden = !ambient?.revealed || (ambient.onDemand && !state.tutorMessages.length);
  prompt.textContent = ambient?.showPrompt ? "Hide prompt" : "Show prompt";
  prompt.setAttribute("aria-expanded", String(!!ambient?.showPrompt));
  const last = state.tutorMessages.at(-1);
  $("#precept-card").hidden = !ambient?.onDemand;
  $("#precept-card").disabled = !canPrecept();
  $("#preceptor-actions").hidden = !(ambient?.preceptor && ambient.revealed && !state.tutorPending
    && last?.role === "assistant" && !last.error);
  if (ambient && !ambient.revealed) {
    renderAmbientWaiting(list);
    return;
  }
  const previousScroll = list.scrollTop;
  const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
  const thinkingScroll = new Map(Array.from(list.querySelectorAll(".tutor-thinking-body"),
    (body) => [body.parentElement.dataset.messageIndex, body.scrollTop]));
  renderTutorSources();
  updateComposerButton();
  if (!state.tutorMessages.length && !state.tutorPending) {
    list.innerHTML = `
      <div class="tutor-empty">
        <div class="tutor-empty-title">${ambient?.onDemand ? "Want to talk this card through?" : TUTOR_UI.emptyTitle || ""}</div>
        <div class="tutor-empty-sub">
          ${ambient?.onDemand ? "Click Precept this card, or keep reviewing. Nothing has been sent." : TUTOR_UI.emptySub || ""}
        </div>
      </div>
    `;
    return;
  }
  const parts = [];
  const lastIdx = state.tutorMessages.length - 1;
  for (let i = 0; i < state.tutorMessages.length; i++) {
    if (i === 0 && ambient && !ambient.showPrompt) continue;
    const m = state.tutorMessages[i];
    const isLatest = !state.tutorPending && i === lastIdx;
    parts.push(renderTutorBubble(m.role, m.content, isLatest, m.sources, m.debug, m.thinkingOpen, i, false, m.stopped));
  }
  if (state.tutorPending) {
    const live = state.tutorLive;
    parts.push(renderTutorBubble("assistant", visibleTutorText(live?.content || ""), true, [],
      live?.debug, live?.thinkingOpen, state.tutorMessages.length, true));
  }
  list.innerHTML = parts.join("");
  wireTutorCitations(list);
  list.querySelectorAll(".tutor-thinking").forEach((panel) => {
    const index = Number(panel.dataset.messageIndex);
    const message = state.tutorMessages[index] || state.tutorLive;
    const body = panel.querySelector(".tutor-thinking-body");
    if (body) body.scrollTop = thinkingScroll.get(panel.dataset.messageIndex) || 0;
    panel.addEventListener("toggle", () => {
      if (panel.isConnected && message) message.thinkingOpen = panel.open;
    });
  });
  if (state.tutorPending) {
    // While the answer is loading, keep the question + typing dots in view.
    list.scrollTop = nearBottom && !state.tutorLive?.thinkingOpen ? list.scrollHeight : previousScroll;
  } else {
    // Pin the top of the latest message to the top of the viewport so the
    // reader starts at the beginning of a long answer instead of its end.
    const latest = list.querySelector(".tutor-msg-latest");
    if (latest) {
      const TOP_GAP = 16; // small breathing room above the message
      const delta =
        latest.getBoundingClientRect().top -
        list.getBoundingClientRect().top -
        TOP_GAP;
      list.scrollTop += delta;
    } else {
      list.scrollTop = list.scrollHeight;
    }
  }
}

function renderTutorBubble(role, content, isLatest = false, sources, debug, thinkingOpen = false, messageIndex = 0, streaming = false, stopped = false) {
  let body;
  if (streaming) {
    // Incomplete Markdown and citations become interactive only on completion.
    body = `<div class="tutor-stream-answer">${escapeHtml(content)}</div>
      <div class="tutor-typing" aria-label="Generating answer"><span></span><span></span><span></span></div>`;
  } else if (role === "assistant") {
    // Protect [N] refs as placeholders BEFORE markdown parsing, render, then
    // swap them for pills. Doing it after marked let adjacent refs like
    // [1][2] be parsed as reference-links and silently collapse to empty
    // pills. Only the latest answer's pills are interactive (they map to the
    // cards in the rail, which always reflects the latest answer).
    body = renderTutorMarkdown(content, sources);
    body = restoreCitations(body, { interactive: isLatest });
  } else {
    body = `<p>${escapeHtml(content).replace(/\n/g, "<br>")}</p>`;
  }
  const cls = role === "assistant" ? "tutor-msg-assistant" : "tutor-msg-user";
  const latestCls = isLatest ? " tutor-msg-latest" : "";
  const thinking = role === "assistant" ? renderTutorThinking(debug, thinkingOpen, messageIndex) : "";
  const status = stopped ? '<div class="tutor-stopped">Stopped</div>' : "";
  return `
    <div class="tutor-msg ${cls}${latestCls}"${streaming ? " data-tutor-live" : ""}>
      <div class="tutor-bubble">${thinking}${body}${status}</div>
    </div>
  `;
}

function renderTutorThinking(debug, open = false, messageIndex = 0) {
  if (!debug) return "";
  return `<details class="tutor-thinking" data-message-index="${messageIndex}"${open ? " open" : ""}>
    <summary><span>Thinking</span><span class="tutor-thinking-meta">${tutorThinkingMeta(debug)}</span></summary>
    <div class="tutor-thinking-body">${renderTutorThinkingBody(debug)}</div>
  </details>`;
}

function tutorThinkingMeta(debug) {
  const elapsed = Number(debug.total_ms);
  const duration = Number.isFinite(elapsed) && elapsed > 0 ? `${(elapsed / 1000).toFixed(1)}s` : "";
  const retries = Number(debug.response_retries) || 0;
  return [debug.streaming ? "Generating…" : duration, retries ? `${retries} ${retries === 1 ? "retry" : "retries"}` : ""].filter(Boolean).join(" · ");
}

function renderTutorThinkingBody(debug) {
  const steps = Array.isArray(debug.thinking) ? debug.thinking : [];
  const hasReasoning = steps.some((step) => step.type === "reasoning");
  const retries = Number(debug.response_retries) || 0;
  const labels = { reasoning: "Reasoning", tool: "Deck activity", retry: "Retry", error: "Failed attempt" };
  const items = steps.map((step) => {
    const kind = Object.hasOwn(labels, step.type) ? step.type : "tool";
    const attempt = retries ? ` · Attempt ${Number(step.attempt) || 1}` : "";
    const phase = {plan: "Search planning", screen: "Screening"}[step.phase] || "";
    const batch = step.batch ? ` · Batch ${Number(step.batch)}` : "";
    return `<li class="tutor-thinking-step tutor-thinking-${kind}">
      <div class="tutor-thinking-label">${labels[kind]}${attempt}${phase ? ` · ${phase}` : ""}${batch}</div>
      <div class="tutor-thinking-text">${escapeHtml(String(step.text || ""))}</div>
    </li>`;
  }).join("");
  return `
      <div class="tutor-thinking-caption">${escapeHtml(String(debug.model || "Model"))} · Reasoning and activity</div>
      ${hasReasoning ? "" : `<div class="tutor-thinking-unavailable">${debug.streaming ? "No reasoning text received yet." : "The model did not return reasoning text for this reply."}</div>`}
      ${items ? `<ol class="tutor-thinking-steps">${items}</ol>` : ""}
  `;
}

function renderTutorProgress() {
  if (ambient && !ambient.revealed) return;
  const live = state.tutorLive;
  const list = $("#tutor-messages");
  const bubble = list?.querySelector("[data-tutor-live] .tutor-bubble");
  if (!live || !bubble) return;
  const follow = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
  // Keep the disclosure and its focus stable while updating only its contents.
  // A saved prompt can still ask for the old heading. Hide it while streaming too.
  bubble.querySelector(".tutor-stream-answer").textContent = visibleTutorText(live.content);
  bubble.querySelector(".tutor-thinking-meta").textContent = tutorThinkingMeta(live.debug);
  const body = bubble.querySelector(".tutor-thinking-body");
  const scroll = body.scrollTop;
  const followThought = body.scrollHeight - body.scrollTop - body.clientHeight < 30;
  body.innerHTML = renderTutorThinkingBody(live.debug);
  body.scrollTop = followThought ? body.scrollHeight : scroll;
  if (follow && !live.thinkingOpen) list.scrollTop = list.scrollHeight;
}

// Citation placeholders use private-use-area sentinels so `marked` passes
// them through untouched (it won't treat them as Markdown the way it does
// raw [N] brackets). <ref> per ref.
function protectCitations(md, sources) {
  const validRefs = new Set((sources || []).map((s) => String(s.ref)));
  // Only placeholders created here may become clickable source links.
  md = md.replace(/[]/g, "");
  if (!validRefs.size) return md;
  return md.replace(/\[[ \t]*(\d+(?:[ \t]*,[ \t]*\d+)*)[ \t]*\]/g, (_, group) =>
    group.split(",").map((ref) => {
      const n = ref.trim();
      return validRefs.has(n) ? "" + n + "" : "[" + n + "]";
    }).join("")
  );
}

// Swap citation placeholders in rendered HTML for pills. A run of adjacent
// refs is deduped and the pills are kept together so [1][1][2] renders as two
// tidy pills, not a wall of blue boxes. Interactive pills (latest answer
// only) carry a data-ref so a click can flash the matching source card.
function restoreCitations(html, { interactive } = {}) {
  return html.replace(/(?:\d+)+/g, (run) => {
    const seen = new Set();
    const pills = [];
    for (const match of run.matchAll(/(\d+)/g)) {
      const n = match[1];
      if (seen.has(n)) continue;
      seen.add(n);
      pills.push(
        interactive
          ? `<a href="#tutor-ref-${n}" class="cite" data-ref="${n}">${n}</a>`
          : `<span class="cite cite-inert">${n}</span>`
      );
    }
    return `<span class="cite-group">${pills.join("")}</span>`;
  });
}

// Wire citation-pill clicks (latest answer only) to scroll/flash the matching
// card in the sources rail.
function wireTutorCitations(scope) {
  scope.querySelectorAll(".cite[data-ref]").forEach((a) => {
    a.addEventListener("click", (e) => {
      e.preventDefault();
      const card = $(`#tutor-sources-list [data-source-ref="${a.dataset.ref}"]`);
      if (!card) return;
      setSourcesExpanded(true);
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.remove("flash");
      void card.offsetWidth;   // restart animation
      card.classList.add("flash");
    });
  });
}

function setSourcesExpanded(expanded) {
  $("#tutor-shell").classList.toggle("sources-expanded", expanded);
  $("#sources-toggle").setAttribute("aria-expanded", String(expanded));
}

// The sources rail shows the cards behind the most recent answer. Hidden
// (and the shell collapses to a single column) until an answer has sources.
function renderTutorSources() {
  const shell = $("#tutor-shell");
  const rail = $("#tutor-sources-rail");
  const listEl = $("#tutor-sources-list");
  if (!shell || !rail || !listEl) return;

  let latest = null;
  for (let i = state.tutorMessages.length - 1; !state.tutorPending && i >= 0; i--) {
    const m = state.tutorMessages[i];
    if (m.role === "assistant") {
      latest = m;
      break;
    }
  }

  if (!latest?.sources?.length) {
    setSourcesExpanded(false);
    shell.classList.remove("has-sources");
    rail.hidden = true;
    listEl.innerHTML = "";
    return;
  }

  shell.classList.add("has-sources");
  rail.hidden = false;
  listEl.innerHTML = "";
  for (const note of latest.sources) {
    const card = renderNote(note, { refLabel: note.ref, hideScore: true });
    card.dataset.sourceRef = note.ref;
    if (!note.cited) card.classList.add("source-uncited");
    listEl.appendChild(card);
  }
}

// Full Markdown → HTML via `marked` (vendored). GFM + soft line breaks.
// Falls back to the minimal inline parser if marked didn't load.
function renderTutorMarkdown(md, sources) {
  const protectedMd = protectCitations(md, sources);
  if (typeof marked !== "undefined" && marked.parse) {
    try {
      // Keep generated markup and remote resources out of the desktop webview.
      // Card citations are restored separately after parsing.
      const renderer = new marked.Renderer();
      renderer.html = escapeHtml;
      renderer.image = (_href, _title, alt) => escapeHtml(alt);
      renderer.link = (_href, _title, text) => text;
      return marked.parse(protectedMd, { gfm: true, breaks: true, renderer });
    } catch (e) {
      console.warn("marked failed, falling back:", e);
    }
  }
  // Fallback parser does its own [N] -> pill pass on the raw markdown;
  // restoreCitations then no-ops since there are no placeholders.
  return markdownishToHtml(md, sources);
}

async function readTutorStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true });
      buffer = buffer.replace(/\r\n/g, "\n");
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const lines = frame.split("\n");
        const payload = lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
        if (!payload) continue; // Heartbeat comment.
        const name = lines.find((line) => line.startsWith("event:"))?.slice(6).trim() || "message";
        const event = { ...JSON.parse(payload), event: name };
        if (name === "done" || name === "error") return event;
        onEvent(event);
      }
      if (done) throw new Error("The response stream ended before the answer finished. Please try again.");
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function applyTutorEvent(event, live = state.tutorLive) {
  if (!live) return;
  const debug = live.debug;
  const attempt = Number(event.attempt) || 1;
  if (event.event === "attempt") {
    live.content = "";
    debug.model = event.model;
    debug.response_retries = attempt - 1;
  } else if (event.event === "round" || event.event === "answer_reset") {
    live.content = "";
  } else if (event.event === "answer_delta") {
    live.content += event.text || "";
  } else if (event.event === "reasoning_delta") {
    const previous = debug.thinking.at(-1);
    if (previous?.type === "reasoning" && previous.attempt === attempt && previous.iteration === event.iteration) {
      previous.text += event.text || "";
    } else {
      debug.thinking.push({type: "reasoning", text: event.text || "", iteration: event.iteration, attempt});
    }
  } else if (event.event === "tool" || event.event === "retry") {
    debug.thinking.push({...event.step, attempt});
    if (event.event === "retry") live.content = "";
  }
}

async function submitTutor() {
  if (state.tutorPending || (ambient && !ambient.revealed)) return;
  const input = $("#tutor-input");
  if (!input) return;
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  autoGrow(input);
  return requestTutor(text);
}

function canPrecept() {
  return !!(ambient?.onDemand && ambient.revealed && ambient.current && !state.tutorPending
    && !state.tutorMessages.some(m => m.role === "assistant" && !m.error));
}

function preceptCard() {
  if (!canPrecept()) return;
  const {text, cardId} = ambient.current;
  state.tutorMessages = []; // Start over after a failed attempt.
  $("#tutor-composer").hidden = false;
  return requestTutor(text, cardId);
}

function askPreceptor(text) {
  // Leave any draft in the composer alone.
  if (!ambient?.preceptor || !ambient.revealed || state.tutorPending) return;
  return requestTutor(text);
}

function showTutorTurn(turn) {
  ++state.lastReq;
  state.tutorAbort = turn.controller;
  state.tutorMessages = turn.messages;
  state.tutorLive = turn.live;
  state.tutorPending = true;
}

async function requestTutor(text, ambientCardId, queued = null) {
  const session = ambient || state;
  const card = queued || (ambientCardId && ambient?.card);
  const controller = new AbortController();
  const live = {content: "", thinkingOpen: false, startedAt: Date.now(), debug: {
    model: state.model, streaming: true, thinking: [], response_retries: 0,
  }};
  const turn = {controller, live, messages: queued ? [] : state.tutorMessages};
  turn.messages.push({role: "user", content: text});
  if (queued) queued.turn = turn;
  else {
    showTutorTurn(turn);
    renderTutorMessages();
  }

  const visible = () => state.tutorAbort === controller && state.mode === "tutor";
  const active = () => !controller.signal.aborted && (visible() || (queued && ambient?.queued === queued));
  // Each stream reports cumulative snapshots. Commit its last known usage
  // exactly once, including an interrupted prediction or a stopped reply.
  const previousUsage = session.tutorUsage;
  session.pending?.add(turn);
  function finishUsage() {
    if (session.pending?.delete(turn) && turn.usage) {
      session.tutorUsage = addUsage(session.tutorUsage, turn.usage);
    }
  }
  controller.signal.addEventListener("abort", finishUsage, {once:true});
  function reportUsage(usage) {
    if (!usage) return;
    turn.usage = usage;
    if (session === state) session.tutorUsage = addUsage(previousUsage, usage);
    renderTutorUsage();
  }

  let renderTimer = null;
  const renderProgress = (event) => {
    if (!active()) return;
    if (event.event === "usage") return reportUsage(event.usage);
    applyTutorEvent(event, live);
    if (visible() && renderTimer === null) renderTimer = setTimeout(() => {
      renderTimer = null;
      if (visible()) renderTutorProgress();
    }, 50);
  };
  const messages = turn.messages.filter(m => !m.error).map(({role, content}) => ({role, content}));
  let data;
  try {
    const res = await fetch("/api/tutor", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      body: JSON.stringify({ messages, deck: state.deck, model: state.model, effort: state.effort, stream: true,
        ambient_card_id: ambientCardId, ambient: ambient && !ambientCardId ? true : undefined,
        ambient_style: ambient?.preceptor ? "preceptor" : undefined }),
    });
    data = res.headers?.get("content-type")?.includes("text/event-stream")
      ? await readTutorStream(res, renderProgress) : await res.json();
    if (active()) reportUsage(data.debug?.usage);
  } catch (e) {
    if (!active() || e.name === "AbortError") return;
    data = {error: String(e), network: true};
  } finally {
    clearTimeout(renderTimer);
    finishUsage();
    controller.signal.removeEventListener("abort", finishUsage);
  }
  if (!active()) return;
  live.debug.streaming = false;
  const reply = data.error
    ? {role: "assistant", content: "_" + (data.network ? "Network error" : "Error") + ": " + data.error + "_",
       sources: [], error: true, debug: data.debug || live.debug, thinkingOpen: live.thinkingOpen}
    : {role: "assistant", content: data.answer || "(no response)", sources: data.sources || [],
       debug: data.debug, thinkingOpen: live.thinkingOpen};
  turn.messages.push(reply);
  if (card && !data.error && data.answer?.trim()) {
    card.messages = turn.messages.slice();
    rememberAgain(card);
  }
  if (queued) queued.turn = null;
  if (!visible()) {
    // A failed background request is retried normally if this card appears.
    if (!card.messages) ambient.queued = null;
    return;
  }
  state.tutorPending = false;
  state.tutorAbort = null;
  state.tutorLive = null;
  renderTutorMessages();
  if (!ambientCardId) $("#tutor-input")?.focus();
}

// Minimal Markdown → HTML for tutor answers. Supports inline code, bold/italic,
// bulleted lists, paragraph breaks, and the [n] citation markers.
function markdownishToHtml(md, sources) {
  const validRefs = new Set((sources || []).map((s) => s.ref));
  // Escape first, then unescape the citation markers we emit ourselves.
  let s = escapeHtml(md);
  // Inline code
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  // Bold + italic
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(?<!\*)\*([^*\n]+)\*(?!\*)/g, "<em>$1</em>");

  // Citation pills (do this AFTER escape so the raw [1] survived)
  s = s.replace(/\[(\d+)\]/g, (m, n) => {
    if (!validRefs.has(n)) return m;
    return `<a href="#ref-${n}" class="cite" data-ref="${n}">${n}</a>`;
  });

  // Paragraphs, bullets, tables
  const blocks = s.split(/\n{2,}/);
  const htmlBlocks = blocks.map((blk) => {
    const lines = blk.split("\n");
    if (isTableBlock(lines)) return renderTableBlock(lines);
    const bulletLines = lines.filter((l) => /^\s*[-*]\s+/.test(l));
    if (bulletLines.length === lines.length && lines.length > 0) {
      const items = lines
        .map((l) => l.replace(/^\s*[-*]\s+/, ""))
        .map((l) => `<li>${l}</li>`)
        .join("");
      return `<ul>${items}</ul>`;
    }
    return `<p>${lines.join("<br>")}</p>`;
  });
  return htmlBlocks.join("");
}

function isTableBlock(lines) {
  const clean = lines.map((l) => l.trim()).filter(Boolean);
  if (clean.length < 2) return false;
  if (!clean.every((l) => l.includes("|"))) return false;
  return /^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(clean[1]);
}

function renderTableBlock(lines) {
  const clean = lines.map((l) => l.trim()).filter(Boolean);
  const splitRow = (l) => {
    const cells = l.split("|");
    if (cells.length && cells[0].trim() === "") cells.shift();
    if (cells.length && cells[cells.length - 1].trim() === "") cells.pop();
    return cells.map((c) => c.trim());
  };
  const header = splitRow(clean[0]);
  const bodyRows = clean.slice(2).map(splitRow);
  const thead = `<thead><tr>${header.map((c) => `<th>${c}</th>`).join("")}</tr></thead>`;
  const tbody = `<tbody>${bodyRows
    .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
    .join("")}</tbody>`;
  return `<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`;
}

function renderNote(note, opts = {}) {
  const el = document.createElement("article");
  el.className = "note";
  if (opts.refLabel) el.classList.add("note-with-ref");

  const tagChips = renderTags(note.tags || []);
  const score = opts.hideScore
    ? ""
    : note.semantic_only ? "Similar meaning" : note.match_by_meaning ? "Keyword + meaning"
    : (note.llm_score != null
        ? `llm ${Number(note.llm_score).toFixed(1)}`
        : (note.score ? `bm25 ${note.score.toFixed(2)}` : ""));

  const why = note.llm_why
    ? `<div class="llm-why" title="LLM rationale">${escapeHtml(note.llm_why)}</div>`
    : "";
  const snippetHtml = renderSnippets(note);

  const extrasBlock = note.extras_html && note.extras_html.length
    ? `<details class="note-extras">
         <summary>Extras (${note.extras_html.length})</summary>
         ${note.extras_html.map((h) => `<div class="extra-item">${h}</div>`).join("")}
       </details>`
    : "";

  const refBadge = opts.refLabel
    ? `<span class="ref-badge" title="Reference ${escapeHtml(opts.refLabel)}">${escapeHtml(opts.refLabel)}</span>`
    : "";

  // Deck breadcrumb (subdeck structure), clickable to scope the search to it.
  const deckLine = note.deck
    ? `<div class="note-deck" data-deck="${escapeHtml(note.deck)}" title="Filter to deck: ${escapeHtml(note.deck)}">
         ${escapeHtml(note.deck.split("::").join(" › "))}
       </div>`
    : "";

  // Anki's numeric note id (searchable as nid:<id>). Fall back to the guid
  // for TSV-sourced decks, which carry no note id.
  const noteId = note.nid ? String(note.nid) : (note.guid || "");
  const ankiSearch = note.nid ? `nid:${noteId}` : noteId;

  el.innerHTML = `
    <header class="note-header">
      <div class="guid-wrap">
        ${refBadge}
        <span class="guid-label">Note ID</span>
        <span class="guid">${escapeHtml(noteId)}</span>
        <button class="copy-btn" type="button" data-copy="${escapeHtml(ankiSearch)}"
                title="${note.nid ? "Copy a ready-to-paste Anki search" : "Copy note GUID"}">Copy</button>
      </div>
      <span class="score">${escapeHtml(score)}</span>
    </header>
    ${deckLine}
    <div class="note-tags">${tagChips}</div>
    ${why}
    ${snippetHtml}
    <div class="note-front">${note.front_html || escapeHtml(note.front || "")}</div>
    ${note.back_html ? `<div class="note-back">${note.back_html}</div>` : ""}
    ${extrasBlock}
  `;

  if (note.nid && !opts.inDialog && !opts.refLabel) {
    const check = document.createElement("input");
    check.type = "checkbox";
    check.className = "note-select";
    check.checked = state.selected.has(note.nid);
    check.setAttribute("aria-label", "Select note " + note.nid);
    check.onchange = () => {
      if (check.checked) state.selected.add(note.nid);
      else state.selected.delete(note.nid);
      updateSelection();
    };
    el.querySelector(".guid-wrap").prepend(check);
  }
  if (note.states && Object.keys(note.states).length) {
    const badges = document.createElement("div");
    badges.className = "note-states";
    badges.title = "Cards in the indexed snapshot. Suspended and buried can overlap learning stages.";
    for (const [name, count] of Object.entries(note.states)) {
      const badge = document.createElement("span");
      badge.className = "state-badge";
      badge.dataset.state = name;
      badge.textContent = (count > 1 ? count + " " : "") + name[0].toUpperCase() + name.slice(1);
      badges.appendChild(badge);
    }
    el.querySelector(".note-header").after(badges);
  }
  el.querySelectorAll(".note-front img, .note-back img, .note-extras img").forEach((img) => {
    img.classList.add("note-image-expandable");
    img.tabIndex = 0;
    img.setAttribute("role", "button");
    img.setAttribute("aria-label", img.alt ? `Expand image: ${img.alt}` : "Expand card image");
    img.setAttribute("aria-haspopup", "dialog");
    img.title = img.title ? `${img.title} — Click to expand` : "Click to expand";
    img.addEventListener("click", (event) => {
      // Some cards wrap images in links; expanding should keep the card open.
      event.preventDefault();
      event.stopPropagation();
      openCardImage(img);
    });
    img.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        event.stopPropagation();
        openCardImage(img);
      }
    });
    const showUnavailable = () => {
      const message = document.createElement("span");
      message.className = "note-image-unavailable";
      message.textContent = img.alt ? `Image unavailable: ${img.alt}` : "Image unavailable";
      img.replaceWith(message);
    };
    img.addEventListener("error", showUnavailable, { once: true });
    if (!img.getAttribute("src") || (img.complete && !img.naturalWidth)) showUnavailable();
  });

  // Copy button
  const copyBtn = el.querySelector(".copy-btn");
  copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(copyBtn.dataset.copy);
      copyBtn.classList.add("copied");
      copyBtn.textContent = "Copied";
      setTimeout(() => {
        copyBtn.classList.remove("copied");
        copyBtn.textContent = "Copy";
      }, 1200);
    } catch {
      /* ignore */
    }
  });

  // Tag chip clicks -> add exact-match filter (not inside a preview dialog,
  // where it would silently change the search behind it).
  if (!opts.inDialog) el.querySelectorAll(".tag-chip[data-tag]").forEach((chip) => {
    chip.addEventListener("click", () => {
      toggleTagFilter(chip.dataset.tag);
      runCurrent();
    });
  });

  // Deck breadcrumb click -> scope the search to that deck.
  const deckEl = el.querySelector(".note-deck[data-deck]");
  if (deckEl && !opts.inDialog) {
    deckEl.addEventListener("click", () => selectDeck(deckEl.dataset.deck));
  }

  // "+N more" expansion
  const more = el.querySelector(".tag-more");
  if (more) {
    more.addEventListener("click", () => {
      el.querySelectorAll(".tag-chip.tag-hidden").forEach((c) =>
        c.classList.remove("tag-hidden")
      );
      more.remove();
    });
  }

  // Collapse long content behind a clickable ellipsis fold.
  installEllipsisFold(el.querySelector(".note-front"));
  installEllipsisFold(el.querySelector(".note-back"));
  el.querySelectorAll(".note-extras .extra-item").forEach(installEllipsisFold);

  return el;
}

// If the element's rendered height exceeds COLLAPSE_PX, wrap it in a
// collapsible container with a fading ellipsis gradient and an "expand"
// affordance. Using rAF so measurements happen after layout.
const COLLAPSE_PX = 240;
function installEllipsisFold(el) {
  if (!el) return;
  let installed = false;
  const measure = () => requestAnimationFrame(() => {
    if (installed || el.scrollHeight <= COLLAPSE_PX + 24) return;
    installed = true;
    el.classList.add("collapsible", "collapsed");
    el.style.setProperty("--collapse-px", COLLAPSE_PX + "px");
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "fold-toggle";
    toggle.textContent = "Show more …";
    toggle.addEventListener("click", () => {
      const nowCollapsed = el.classList.toggle("collapsed");
      toggle.textContent = nowCollapsed ? "Show more …" : "Show less";
    });
    el.after(toggle);
  });
  measure();
  el.querySelectorAll("img").forEach((img) => {
    img.addEventListener("load", measure, { once: true });
  });
  const details = el.closest("details");
  if (details) details.addEventListener("toggle", measure);
}

function renderSnippets(note) {
  // The server already inserts <mark> in snippets. Still run through a
  // minimal allowlist so we don't inject raw HTML.
  const pieces = [];
  if (note.snippet_front) pieces.push(sanitizeSnippet(note.snippet_front));
  if (note.snippet_back) pieces.push(sanitizeSnippet(note.snippet_back));
  if (!pieces.length) return "";
  return `<div class="snippet">${pieces.join(" · ")}</div>`;
}

// Allow only <mark> inside snippets.
function sanitizeSnippet(s) {
  return escapeHtml(s)
    .replaceAll("&lt;mark&gt;", "<mark>")
    .replaceAll("&lt;/mark&gt;", "</mark>");
}

function renderTags(tags) {
  if (!tags.length) return `<span class="tag-chip" style="opacity:0.6">no tags</span>`;

  // Show tags in their natural order, deduped by full tag string. We keep the
  // full tag for exact-match filtering and show the leaf segment as the label.
  const ordered = [];
  const seen = new Set();
  for (const t of tags) {
    if (seen.has(t)) continue;
    seen.add(t);
    ordered.push(t);
  }

  const MAX_VISIBLE = 8;
  const visible = ordered.slice(0, MAX_VISIBLE);
  const hidden = ordered.slice(MAX_VISIBLE);

  function chipFor(fullTag, extra = "") {
    const label = leafOf(fullTag);
    return `<span class="tag-chip${extra}"
                  data-tag="${escapeHtml(fullTag)}"
                  title="${escapeHtml(fullTag)}">${escapeHtml(label)}</span>`;
  }

  const chips = visible.map((t) => chipFor(t));
  for (const t of hidden) chips.push(chipFor(t, " tag-hidden"));
  if (hidden.length) {
    chips.push(`<span class="tag-more">+${hidden.length} more</span>`);
  }
  return chips.join("");
}

function leafOf(tag) {
  const idx = tag.lastIndexOf("::");
  return idx >= 0 ? tag.slice(idx + 2) : tag;
}

function escapeHtml(s) {
  if (s == null) return "";
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

// Hide the "+N more" chips that are initially hidden via display:none but
// still counted. Handled inline above.

boot();
