const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="setup-token"]').content;
const providerNames = ["openrouter"];
let providers = {}, savedKeys = {}, keyTestRequests = {openrouter: 0};
let selectedPath = "", loadingDeck = 0, waitingForDeck = false;
let setupAmbient = false, setupSemantic = false;

function updateKeyFields() {
  for (const provider of providerNames) {
    const input = $(`${provider}-key`);
    const info = providers[provider];
    input.placeholder = savedKeys[provider] ? "Key saved. Leave blank to keep it." : `${info.prefix}…`;
    if (!input.value) fieldStatus(`${provider}-status`, savedKeys[provider] ? "Key saved. Leave blank to keep it." : "");
  }
}

async function api(path, body) {
  const response = await fetch(`/api/setup/${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {"Content-Type": "application/json", "X-AnkiAgent-Setup-Token": token},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Please try again.");
  return data;
}
function status(text, error = false) {
  $("status").hidden = !text;
  $("status").textContent = text;
  $("status").className = error ? "error" : "";
  if (text) $("status").scrollIntoView?.({block: "nearest"});
}
function fieldStatus(id, text, error = false) {
  $(id).textContent = text; $(id).className = `field-status${error ? " error" : ""}`;
}
function option(select, value, label) {
  const node = document.createElement("option"); node.value = value; node.textContent = label; select.appendChild(node);
}
async function chooseCollection(path, savedDeck = "") {
  const request = ++loadingDeck;
  selectedPath = path;
  $("profile-help").textContent = "";
  $("collection-path").value = path;
  $("deck").disabled = true;
  $("deck").replaceChildren(); option($("deck"), "", "Loading decks…");
  fieldStatus("deck-status", "Reading the deck list…");
  try {
    const data = await api("decks", {path});
    if (request !== loadingDeck) return;
    selectedPath = data.path;
    $("deck").replaceChildren(); option($("deck"), "", "All decks in this profile");
    data.decks.forEach((name) => option($("deck"), name, name.replaceAll("::", " › ")));
    $("deck").value = data.decks.includes(savedDeck) ? savedDeck : "";
    $("deck").disabled = false;
    fieldStatus("deck-status", "Your selection includes all subdecks.");
  } catch (error) {
    if (request !== loadingDeck) return;
    $("deck").replaceChildren(); option($("deck"), "", "Choose another collection");
    fieldStatus("deck-status", error.message, true);
  }
}
function fillProfiles(data) {
  const profiles = data.profiles || [];
  $("profile").replaceChildren(); option($("profile"), "", profiles.length ? "Choose a profile" : "No Anki profiles found");
  profiles.forEach((profile) => option($("profile"), profile.path, profile.name));
  const saved = data.config.deck_path;
  if (saved && !profiles.some((profile) => profile.path === saved)) option($("profile"), saved, "Saved collection");
  const path = saved || (profiles.length === 1 ? profiles[0].path : "");
  if (path) { $("profile").value = path; chooseCollection(path, data.config.deck_name); }
  else {
    clearCollection();
    $("profile-help").textContent = profiles.length ? "Choose the profile you use for reviews in Anki." :
      "Open Anki and sync your cards, then click Refresh. Or browse to your collection.anki2 file.";
  }
}
function clearCollection() {
  ++loadingDeck;
  selectedPath = "";
  $("collection-path").value = "";
  $("deck").disabled = true;
  $("deck").replaceChildren();
  option($("deck"), "", "Choose an Anki profile first");
  fieldStatus("deck-status", "");
}
async function checkState(initial = false) {
  try {
    const data = await api("state");
    providers = data.providers;
    savedKeys = data.saved_keys;
    if (data.status === "indexing") {
      $("setup-form").hidden = true;
      $("setup-fields").disabled = true;
      status("Preparing your deck… Keep this window open. Tutor will open automatically.");
      waitingForDeck = true;
      setTimeout(() => checkState(), 500);
      return;
    }
    if (data.status === "ready" && (waitingForDeck || window.location.pathname !== "/setup")) {
      const next = "/?mode=tutor" + (setupAmbient ? "&settings=ambient" : "");
      window.location.replace(next + (setupSemantic ? "&semantic=preview" : ""));
      return;
    }
    $("setup-form").hidden = false;
    $("setup-fields").disabled = false;
    $("back").hidden = data.status !== "ready";
    if (initial || waitingForDeck) {
      updateKeyFields();
      fillProfiles(data);
      $("enable-hotkey").checked = data.config.enable_hotkey === true;
    }
    waitingForDeck = false;
    status(data.message || "", !!data.message);
  } catch (error) {
    $("setup-form").hidden = false;
    $("setup-fields").disabled = false;
    status(error.message, true);
  }
}
for (const provider of providerNames) {
  $(`${provider}-show`).addEventListener("click", () => {
    const input = $(`${provider}-key`), showing = input.type === "password";
    input.type = showing ? "text" : "password";
    $(`${provider}-show`).textContent = showing ? "Hide" : "Show";
    $(`${provider}-show`).setAttribute("aria-label", `${showing ? "Hide" : "Show"} ${providers[provider].label} API key`);
  });
  $(`${provider}-key`).addEventListener("input", () => {
    ++keyTestRequests[provider];
    fieldStatus(`${provider}-status`, "");
    $(`${provider}-test`).disabled = false;
  });
  $(`${provider}-test`).addEventListener("click", async () => {
    const request = ++keyTestRequests[provider], label = providers[provider].label;
    $(`${provider}-test`).disabled = true;
    fieldStatus(`${provider}-status`, `Checking your key with ${label}…`);
    try {
      await api("test-key", {key: $(`${provider}-key`).value.trim(), provider});
      if (request === keyTestRequests[provider]) fieldStatus(`${provider}-status`, `Connected. Your key was accepted by ${label}.`);
    } catch (error) {
      if (request === keyTestRequests[provider]) fieldStatus(`${provider}-status`, error.message, true);
    } finally {
      if (request === keyTestRequests[provider]) $(`${provider}-test`).disabled = false;
    }
  });
}
$("profile").addEventListener("change", () => {
  if ($("profile").value) chooseCollection($("profile").value);
  else clearCollection();
});
function selectFile(path) {
  if (!path) return;
  if (!Array.from($("profile").options).some(item => item.value === path)) {
    option($("profile"), path, "Selected collection");
  }
  $("profile").value = path;
  return chooseCollection(path);
}
$("use-path").addEventListener("click", () => selectFile($("collection-path").value.trim()));
$("collection-path").addEventListener("keydown", event => {
  if (event.key === "Enter") {
    event.preventDefault();
    $("use-path").click();
  }
});
$("refresh-profiles").addEventListener("click", async () => {
  $("refresh-profiles").disabled = true;
  try { await checkState(true); }
  finally { $("refresh-profiles").disabled = false; }
});
$("browse").addEventListener("click", async () => {
  try { await selectFile(await window.pywebview.api.choose_collection()); }
  catch { status("Couldn’t open the file picker. Enter your collection path under Anki profile.", true); }
});
const nativeReady = () => { if (window.pywebview?.api) $("browse").hidden = false; };
window.addEventListener("pywebviewready", nativeReady); nativeReady();
$("setup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const keys = Object.fromEntries(providerNames.map(p => [p, $(`${p}-key`).value.trim()]));
  if (!providerNames.some(p => keys[p] || savedKeys[p])) {
    status("Add your OpenRouter API key.", true); return;
  }
  if (!selectedPath || $("deck").disabled) { status("Choose a readable Anki collection first.", true); return; }
  setupAmbient = $("setup-ambient").checked;
  setupSemantic = $("setup-semantic").checked;
  $("setup-fields").disabled = true; status("Checking your settings…");
  try {
    await api("save", {keys, path: selectedPath, deck: $("deck").value, enable_hotkey: $("enable-hotkey").checked});
    providerNames.forEach(p => { $(`${p}-key`).value = ""; ++keyTestRequests[p]; });
    waitingForDeck = true; await checkState();
  } catch (error) { $("setup-fields").disabled = false; status(error.message, true); }
});
checkState(true);
