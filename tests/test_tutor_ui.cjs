// Run with: node --test tests/test_tutor_ui.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const marked = require("../ankiagent/static/marked.min.js");
const source = fs.readFileSync(path.join(__dirname, "../ankiagent/static/app.js"), "utf8")
  .replace(/boot\(\);\s*$/, "");

function fixture({ render = false, storage = new Map() } = {}) {
  const nodes = new Map();
  const requests = [];
  function node(selector) {
    if (!nodes.has(selector)) nodes.set(selector, {
      value: "", style: { setProperty(key, value) { this[key] = value; } }, dataset: {}, scrollHeight: 24, innerHTML: "old source", hidden: false,
      focus() {}, close() { this.open = false; }, showModal() { this.open = true; }, appendChild() {},
      listeners: {}, addEventListener(name, handler) { this.listeners[name] = handler; },
      insertAdjacentHTML(_where, html) { this.innerHTML += html; },
      querySelectorAll() { return []; }, querySelector() { return null; },
      classList: { add() {}, remove() {}, toggle() {} },
      setAttribute(name, value) { this[name] = String(value); },
    });
    return nodes.get(selector);
  }
  const context = vm.createContext({
    document: { querySelector: node }, console, AbortController,
    localStorage: {getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key)},
    TextDecoder, setTimeout, clearTimeout, marked,
    performance, URLSearchParams,
    fetch: (url, options = {}) => new Promise((resolve, reject) => requests.push({
      url, payload: options.body ? JSON.parse(options.body) : null, signal: options.signal, reject,
      respond: (data, status = 200) => resolve({ ok: status < 400, status, json: async () => data }),
      respondStream: () => {
        let controller;
        const body = new ReadableStream({ start(c) { controller = c; } });
        options.signal.addEventListener("abort", () => {
          controller.error(Object.assign(new Error("Aborted"), {name: "AbortError"}));
        });
        resolve({headers: {get: () => "text/event-stream"}, body});
        return {
          raw: (bytes) => controller.enqueue(bytes),
          event: (event, data = {}) => controller.enqueue(new TextEncoder().encode(
            `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
          )),
          close: () => controller.close(),
        };
      },
    })),
  });
  // Classic browser scripts share global function bindings with window.
  // A separate mock window hides accidental function replacement at startup.
  context.window = context;
  context.location = {search: ""};
  vm.runInContext(source, context);
  if (!render) vm.runInContext("renderTutorMessages = () => {};", context);
  vm.runInContext('state.mode = "tutor";', context);
  const run = (code) => vm.runInContext(code, context);
  const state = () => JSON.parse(run("JSON.stringify(state)"));
  function send(text) {
    node("#tutor-input").value = text;
    return run("submitTutor()");
  }
  return { node, requests, run, state, send };
}

test("Tutor text size updates immediately, persists across renders, and rejects invalid values", () => {
  const f = fixture();
  assert.equal(f.run("readTutorTextScale()"), 1);
  assert.equal(f.run("setTutorTextScale('1.5')"), true);
  assert.equal(f.node("#tutor-shell").style["--tutor-text-scale"], "1.5");
  f.run("renderTutor()");
  assert.equal(f.node("#tutor-text-size").value, "1.5");
  assert.equal(f.run("setTutorTextScale('999')"), false);
  assert.equal(f.run("readTutorTextScale()"), 1.5);
  f.run('state.mode = "fast"');
  f.node("#tutor-shell").style["--tutor-text-scale"] = "1";
  f.run("applyTutorTextScale(1.5)");
  assert.equal(f.node("#tutor-shell").style["--tutor-text-scale"], "1");
});

async function bootMode(f, mode) {
  f.run('state.mode = "fast"; window.location.search = "?mode=' + mode + '";' +
    'bindUi = applyModeUi = updatePlaceholder = () => {};' +
    'loadStats = loadTags = loadDecks = async () => {};');
  await f.run("boot()");
}

test("Old Organize bookmarks open Search without calling a chat endpoint", async () => {
  const f = fixture();
  await bootMode(f, "agent");
  assert.equal(f.state().mode, "fast");
  assert.deepEqual(f.requests, []);
});

test("Clear chat cancels pending replies and clears saved Tutor history", async () => {
  const storage = new Map();
  const f = fixture({render:true, storage});
  await bootMode(f, "tutor");
  assert.match(f.node("#results").innerHTML, /id="tutor-clear-chat">Clear chat/);
  f.run('state.tutorMessages = [{role:"user", content:"Tutor message"}]; setClearChatOnClose(false);');
  const pending = f.send("Pending message");
  const request = f.requests[0];
  assert.equal(request.url, "/api/tutor");
  f.node("#tutor-clear-chat").listeners.click();
  assert(request.signal.aborted);
  request.respond({answer:"Late reply", sources:[]});
  await pending;
  assert.deepEqual(f.state().tutorMessages, []);
  assert.equal(f.node("#tutor-input").value, "");
  assert.match(f.node("#tutor-messages").innerHTML, /tutor-empty/);
  const reopened = fixture({storage});
  reopened.run("restoreChatHistory()");
  assert.deepEqual(reopened.state().tutorMessages, []);
});

test("Automatic clearing defaults on, including when closing from Search", () => {
  const f = fixture();
  assert.equal(f.run("readClearChatOnClose()"), true);
  f.run('state.tutorMessages = [{role:"user", content:"Tutor"}]; state.mode = "fast"; handleChatWindowClose();');
  assert.deepEqual(f.state().tutorMessages, []);
});

test("Only Tutor history survives reopening with saved legacy actions", () => {
  const storage = new Map();
  const f = fixture({render:true, storage});
  f.run('bindTutorSettings(); state.tutorMessages = [{role:"user", content:"Tutor"}];');
  f.node("#clear-chat-on-close").listeners.change({target:{checked:false}});
  f.run("handleChatWindowClose()");
  const history = JSON.parse(storage.get("ankiagent.chatHistory"));
  history.agent = [{role:"assistant", content:"Organize", proposals:[{id:"old-action"}]}];
  history.tutor[0].proposals = [{id:"old-action"}];
  storage.set("ankiagent.chatHistory", JSON.stringify(history));
  const reopened = fixture({render:true, storage});
  reopened.run("restoreChatHistory(); renderTutorMessages(); persistChatHistory();");
  assert.equal(reopened.run("readClearChatOnClose()"), false);
  assert.deepEqual(reopened.state().tutorMessages, [{role:"user", content:"Tutor"}]);
  assert.deepEqual(JSON.parse(storage.get("ankiagent.chatHistory")), {tutor:reopened.state().tutorMessages});
  reopened.run("setClearChatOnClose(true)");
  assert.equal(storage.has("ankiagent.chatHistory"), false);
  assert.equal(reopened.state().tutorMessages.length, 1);
  reopened.run("handleChatWindowClose()");
  assert.deepEqual(reopened.state().tutorMessages, []);
});

test("Tutor displays the question, live reply, and final formatted answer in chat", async () => {
  const f = fixture({render: true});
  const chat = f.node("#tutor-messages");
  f.run("renderNote = () => ({dataset: {}})");
  const pending = f.send("Explain <this> card");
  assert.match(chat.innerHTML, /tutor-bubble"><p>Explain &lt;this&gt; card<\/p>/);
  assert.match(chat.innerHTML, /data-tutor-live>[\s\S]*tutor-bubble[\s\S]*tutor-stream-answer/);
  assert.match(chat.innerHTML, /tutor-typing/);
  const stream = f.requests[0].respondStream();
  stream.event("answer_delta", {text: "Partial <answer>"});
  await new Promise(setImmediate);
  f.run("renderTutorMessages()");
  assert.match(chat.innerHTML, /tutor-stream-answer">Partial &lt;answer&gt;<\/div>/);
  stream.event("done", {answer: "**Final answer** [1]", sources: [{ref: 1, cited: true}], debug: {thinking: []}});
  await pending;
  assert.match(chat.innerHTML, /Explain &lt;this&gt; card/);
  assert.match(chat.innerHTML, /tutor-thinking" data-message-index="1"/);
  assert.match(chat.innerHTML, /<strong>Final answer<\/strong>/);
  assert.match(chat.innerHTML, /class="cite" data-ref="1"/);
  assert.doesNotMatch(chat.innerHTML, /tutor-typing|Partial|data-tutor-live/);
});

test("Tutor displays stopped replies and request errors", async () => {
  const f = fixture({render: true});
  const chat = f.node("#tutor-messages");
  const pending = f.send("Question");
  const stream = f.requests[0].respondStream();
  stream.event("answer_delta", {text: "Partway through"});
  await new Promise(setImmediate);
  f.run("stopTutor()");
  await pending;
  assert.match(chat.innerHTML, /Partway through[\s\S]*tutor-stopped">Stopped/);
  const retry = f.send("Continue");
  f.requests[1].respond({error: "Provider unavailable"});
  await retry;
  assert.match(chat.innerHTML, /Provider unavailable/);
});

test("Tutor displays HTML as text and keeps image references inert", async () => {
  const f = fixture({render: true});
  const pending = f.send("Card");
  f.requests[0].respond({answer: "Example <b>literal</b> ![diagram](https://example.com/chart.png)"});
  await pending;
  const html = f.node("#tutor-messages").innerHTML;
  assert.match(html, /&lt;b&gt;literal&lt;\/b&gt;/);
  assert.match(html, /diagram/);
  assert.doesNotMatch(html, /<img|<b>/);
});

test("Tutor ignores any change proposals in a response", async () => {
  const f = fixture({render:true});
  const pending = f.send("Move cards");
  f.requests[0].respond({answer:"Read only", sources:[], proposals:[{nids:[1], target:"GI"}]});
  await pending;
  assert.equal(f.state().tutorMessages.at(-1).content, "Read only");
  assert.equal(f.state().tutorMessages.at(-1).proposals, undefined);
  assert.doesNotMatch(f.node("#tutor-messages").innerHTML, /move-proposal/);
});

test("Default startup discards old saved history and corrupt history is ignored", () => {
  const storage = new Map([["ankiagent.chatHistory", '{"tutor":[{"role":"user","content":"Old"}]}']]);
  const f = fixture({storage});
  f.run("restoreChatHistory()");
  assert.equal(storage.has("ankiagent.chatHistory"), false);
  storage.set("ankiagent.clearChatOnClose", "false");
  storage.set("ankiagent.chatHistory", "broken JSON");
  f.run("restoreChatHistory()");
  assert.deepEqual(f.state().tutorMessages, []);
});

test("Tutor settings load, restore defaults in the editor, and save edited instructions", async () => {
  const f = fixture();
  f.run("bindTutorSettings()");
  const opening = f.run("openTutorSettings()");
  const defaults = {system_prompt: "Default prompt", first_turn_format: "Default first reply"};
  f.requests[0].respond({settings: {system_prompt: "Saved prompt", first_turn_format: ""}, defaults});
  await opening;
  assert.equal(f.node("#tutor-system-prompt").value, "Saved prompt");
  f.node("#tutor-prompt-reset").listeners.click();
  assert.equal(f.node("#tutor-system-prompt").value, "Default prompt");
  assert.equal(f.requests.length, 1); // Reset is a draft until Save.
  f.node("#tutor-system-prompt").value = "Explain with examples.";
  f.node("#tutor-first-turn").value = "";
  const saving = f.node("#tutor-settings-form").listeners.submit({preventDefault() {}});
  assert.deepEqual(f.requests[1].payload, {system_prompt: "Explain with examples.", first_turn_format: ""});
  f.requests[1].respond({settings: f.requests[1].payload, defaults});
  await saving;
  assert.match(f.node("#tutor-settings-status").textContent, /Saved/);
  assert.equal(f.node("#tutor-prompt-fields").disabled, false);
});

test("Failed Tutor settings saves retain edits and allow another attempt", async () => {
  const f = fixture();
  f.node("#tutor-settings-dialog").showModal();
  f.node("#tutor-system-prompt").value = "My unsaved instructions";
  const saving = f.run("saveTutorSettings({preventDefault() {}})");
  f.requests[0].respond({error: "Couldn't save settings."}, 500);
  await saving;
  assert.equal(f.node("#tutor-system-prompt").value, "My unsaved instructions");
  assert.equal(f.node("#tutor-prompt-fields").disabled, false);
  assert.match(f.node("#tutor-settings-status").textContent, /Couldn't save/);
});

test("A stale settings load cannot overwrite a reopened editor", async () => {
  const f = fixture();
  const old = f.run("openTutorSettings()");
  f.node("#tutor-settings-dialog").close();
  const current = f.run("openTutorSettings()");
  const defaults = {system_prompt: "Default", first_turn_format: ""};
  f.requests[1].respond({settings: {system_prompt: "Current", first_turn_format: ""}, defaults});
  await current;
  f.requests[0].respond({settings: {system_prompt: "Old", first_turn_format: ""}, defaults});
  await old;
  assert.equal(f.node("#tutor-system-prompt").value, "Current");
});

test("Tutor does not check the desktop move backend or display Organize setup", () => {
  const f = fixture();
  f.run("renderTutor()");
  assert.equal(f.requests.length, 0);
  assert.doesNotMatch(f.node("#results").innerHTML, /organize-connection/);
});

test("New chat aborts its request and ignores a reply that arrives afterwards", async () => {
  const f = fixture();
  const pending = f.send("Earlier card");
  f.run("resetTutor()");
  assert(f.requests[0].signal.aborted);
  f.requests[0].respond({ answer: "Earlier answer", sources: [{ guid: "old" }] });
  await pending;
  assert.deepEqual(f.state().tutorMessages, []);
  assert.equal(f.state().tutorPending, false);
});

test("A late reply cannot overwrite a new conversation or clear its pending request", async () => {
  const f = fixture();
  const old = f.send("Earlier card");
  f.run("resetTutor()");
  const current = f.send("Current card\n\nAnswer\n\nSketchy Bootcamp\n\n1");
  f.requests[0].respond({ answer: "Stale answer", sources: [{ guid: "stale" }] });
  await old;
  assert.equal(f.state().tutorMessages.length, 1);
  assert.equal(f.state().tutorPending, true);
  assert.equal(f.run("state.tutorAbort.signal.aborted"), false);
  assert.equal(f.requests[1].payload.messages[0].content, "Current card\n\nAnswer\n\nSketchy Bootcamp\n\n1");
  f.requests[1].respond({ answer: "Current explanation", sources: [{ guid: "current" }] });
  await current;
  assert.equal(f.state().tutorMessages[1].content, "Current explanation");
  assert.equal(f.state().tutorMessages[1].sources[0].guid, "current");
});

test("A late failure is ignored after reset or when leaving Tutor", async () => {
  for (const action of ['resetTutor()', 'cancelTutorRequest(); state.mode = "fast"']) {
    const f = fixture();
    const pending = f.send("Current card");
    f.run(action);
    f.requests[0].reject(new Error("Old network failure"));
    await pending;
    assert.equal(f.state().tutorMessages.some((m) => m.role === "assistant"), false);
    assert.equal(f.state().tutorPending, false);
  }
});

test("Errors and source-card HTML are not replayed to the model", async () => {
  const f = fixture();
  f.run(`state.tutorMessages = [
    {role: "user", content: "Original card"},
    {role: "assistant", content: "Explanation", sources: [{front_html: "private markup"}]},
    {role: "assistant", content: "Display error", error: true, sources: []}
  ];`);
  const pending = f.send("Follow-up");
  assert.deepEqual(f.requests[0].payload.messages, [
    { role: "user", content: "Original card" },
    { role: "assistant", content: "Explanation" },
    { role: "user", content: "Follow-up" },
  ]);
  f.requests[0].respond({ error: "Please try again", sources: [] });
  await pending;
  assert.equal(f.state().tutorMessages.at(-1).error, true);
});

test("A source-free latest answer hides older sources", () => {
  const f = fixture({ render: true });
  f.run(`state.tutorMessages = [
    {role: "assistant", content: "Earlier answer", sources: [{guid: "unrelated"}]},
    {role: "user", content: "New card"},
    {role: "assistant", content: "Please try again", sources: [], error: true}
  ]; renderTutorSources();`);
  assert.equal(f.node("#tutor-sources-rail").hidden, true);
  assert.equal(f.node("#tutor-sources-list").innerHTML, "");
});

test("Resetting a conversation clears the source rail even in the empty state", () => {
  const f = fixture({ render: true });
  f.run("resetTutor()");
  assert.equal(f.node("#tutor-sources-rail").hidden, true);
  assert.equal(f.node("#tutor-sources-list").innerHTML, "");
});

test("Old sources are hidden while a new answer is loading", () => {
  const f = fixture({ render: true });
  f.run(`state.tutorMessages = [
    {role: "assistant", content: "Old answer", sources: [{guid: "old"}]}
  ]; state.tutorPending = true; renderTutorSources();`);
  assert.equal(f.node("#tutor-sources-rail").hidden, true);
});

test("Thinking starts collapsed, escapes model text, and supports reopening", () => {
  const f = fixture();
  f.run(`globalThis.debug = {
    model: "qwen/qwen3.8-27b", total_ms: 2300, response_retries: 1,
    thinking: [{type: "reasoning", text: '<img src=x onerror="alert(1)">', attempt: 1},
      {type: "tool", text: 'search_deck(q="sucralfate") → 2 cards', attempt: 2}]
  };`);
  const html = f.run("renderTutorThinking(debug, false, 2)");
  assert.match(html, /<details class="tutor-thinking" data-message-index="2">/);
  assert.match(html, /Thinking/);
  assert.match(html, /2\.3s · 1 retry/);
  assert.match(html, /&lt;img/);
  assert.doesNotMatch(html, /<img/);
  assert.match(html, /Deck activity · Attempt 2/);
  assert.match(f.run("renderTutorThinking(debug, true, 2)"), /data-message-index="2" open/);
});

test("Unavailable reasoning is stated explicitly", () => {
  const f = fixture();
  const html = f.run('renderTutorThinking({model: "GPT-OSS", thinking: []})');
  assert.match(html, /did not return reasoning text/);
  assert.equal(f.run("renderTutorThinking(undefined)"), "");
});

test("Thinking is stored per reply and never replayed in follow-up requests", async () => {
  const f = fixture();
  const first = f.send("Card");
  const debug = {model: "GPT-OSS", thinking: [{type: "reasoning", text: "Reasoning only."}]};
  f.requests[0].respond({ answer: "Answer.", sources: [], debug });
  await first;
  assert.deepEqual(f.state().tutorMessages[1].debug, debug);
  const next = f.send("Follow-up");
  assert.deepEqual(f.requests[1].payload.messages, [
    {role: "user", content: "Card"}, {role: "assistant", content: "Answer."},
    {role: "user", content: "Follow-up"},
  ]);
  f.requests[1].respond({ error: "All attempts failed", debug: {thinking: [{type: "error", text: "Failed."}]} });
  await next;
  assert.equal(f.state().tutorMessages.at(-1).debug.thinking[0].type, "error");
});

test("Partial answer and reasoning arrive before completion without entering history", async () => {
  const f = fixture();
  const pending = f.send("Card");
  assert.equal(f.requests[0].payload.stream, true);
  const stream = f.requests[0].respondStream();
  stream.event("attempt", {attempt: 1, model: "GPT-OSS"});
  stream.event("reasoning_delta", {text: "Check ", iteration: 1, attempt: 1});
  stream.event("reasoning_delta", {text: "the card.", iteration: 1, attempt: 1});
  stream.event("answer_delta", {text: "First part", iteration: 1, attempt: 1});
  await new Promise(setImmediate);
  assert.equal(f.state().tutorPending, true);
  assert.equal(f.state().tutorLive.content, "First part");
  assert.equal(f.state().tutorLive.debug.thinking[0].text, "Check the card.");
  assert.equal(f.state().tutorMessages.length, 1);
  stream.event("done", {answer: "First part, completed.", sources: [], debug: {thinking: []}});
  await pending;
  assert.equal(f.state().tutorMessages[1].content, "First part, completed.");
  assert.equal(f.state().tutorLive, null);
  assert.equal(f.state().tutorPending, false);
});

test("SSE parser handles byte-split Unicode, CRLF, and heartbeat frames", async () => {
  const f = fixture();
  const pending = f.send("Card");
  const stream = f.requests[0].respondStream();
  const frames = ': keepalive\r\n\r\nevent: reasoning_delta\r\ndata: {"text":"β→","iteration":1}\r\n\r\n' +
    'event: done\r\ndata: {"answer":"Bicarbonate → protection β","sources":[]}\r\n\r\n';
  for (const byte of new TextEncoder().encode(frames)) stream.raw(new Uint8Array([byte]));
  await pending;
  assert.equal(f.state().tutorMessages[1].content, "Bicarbonate → protection β");
});

test("Retry clears incomplete answer while retaining earlier thinking", async () => {
  const f = fixture();
  const pending = f.send("Card");
  const stream = f.requests[0].respondStream();
  stream.event("reasoning_delta", {text: "Earlier reasoning.", iteration: 1, attempt: 1});
  stream.event("answer_delta", {text: "Failed partial"});
  stream.event("retry", {attempt: 1, step: {type: "retry", text: "Retrying…"}});
  stream.event("attempt", {attempt: 2, model: "Qwen"});
  stream.event("answer_delta", {text: "Replacement"});
  await new Promise(setImmediate);
  assert.equal(f.state().tutorLive.content, "Replacement");
  assert.equal(f.state().tutorLive.debug.response_retries, 1);
  assert.deepEqual(f.state().tutorLive.debug.thinking.map((step) => step.type), ["reasoning", "retry"]);
  stream.event("done", {answer: "Replacement", sources: []});
  await pending;
});

test("Interrupted stream becomes an error and never stores its partial answer", async () => {
  const f = fixture();
  const pending = f.send("Card");
  const stream = f.requests[0].respondStream();
  stream.event("answer_delta", {text: "Incomplete answer"});
  stream.close();
  await pending;
  assert.equal(f.state().tutorMessages[1].error, true);
  assert.doesNotMatch(f.state().tutorMessages[1].content, /Incomplete answer/);
  assert.equal(f.state().tutorLive, null);
});

test("Reset cancels an active stream and protects the next request", async () => {
  const f = fixture();
  const old = f.send("Old card");
  const stream = f.requests[0].respondStream();
  stream.event("answer_delta", {text: "Old partial"});
  await new Promise(setImmediate);
  f.run("resetTutor()");
  const current = f.send("New card");
  await old;
  assert.equal(f.state().tutorLive.content, "");
  assert.equal(f.state().tutorPending, true);
  assert.equal(f.state().tutorMessages[0].content, "New card");
  f.requests[1].respond({answer: "New answer", sources: []});
  await current;
  assert.equal(f.state().tutorMessages[1].content, "New answer");
});

test("Progress updates keep the disclosure stable and escape reasoning text", () => {
  const f = fixture();
  const answer = {textContent: ""};
  const meta = {textContent: ""};
  const body = {innerHTML: "", scrollTop: 12, scrollHeight: 100, clientHeight: 25};
  const children = {".tutor-stream-answer": answer, ".tutor-thinking-meta": meta, ".tutor-thinking-body": body};
  const list = f.node("#tutor-messages");
  const initialHtml = list.innerHTML;
  list.querySelector = () => ({querySelector: (selector) => children[selector]});
  f.run(`state.tutorLive = {content: "Partial <b>text</b>", thinkingOpen: true, debug: {
    streaming: true, thinking: [{type:"reasoning", text:"<script>unsafe</script>"}]
  }}; renderTutorProgress();`);
  assert.equal(answer.textContent, "Partial <b>text</b>");
  assert.match(body.innerHTML, /&lt;script&gt;/);
  assert.doesNotMatch(body.innerHTML, /<script>/);
  assert.equal(meta.textContent, "Generating…");
  assert.equal(body.scrollTop, 12);
  assert.equal(list.innerHTML, initialHtml);
});

test("AI assist streams reasoning and retains it with empty results", async () => {
  const f = fixture();
  const pending = f.run('state.mode = "fast"; runAssistedSearch("ulcer")');
  assert.equal(f.requests[0].payload.stream, true);
  const stream = f.requests[0].respondStream();
  stream.event("reasoning_delta", {text: "Search the topic.", phase: "plan", iteration: 1});
  await new Promise(setImmediate);
  assert.equal(f.state().searchDebug.thinking[0].text, "Search the topic.");
  stream.event("done", {results: [], plan: {}, debug: {thinking: [{type: "reasoning", text: "Search the topic."}]}});
  await pending;
  assert.equal(f.node("#search-thinking").hidden, false);
  assert.match(f.node("#search-thinking").innerHTML, /Search the topic/);
  assert.match(f.node("#results").innerHTML, /No cards matched/);
  assert.doesNotMatch(f.node("#search-thinking").innerHTML, /Generating…/);
});

test("Deep search keeps reasoning at the narrowing step", async () => {
  const f = fixture();
  const pending = f.run('state.mode = "fast"; runDeepSearch("ulcer")');
  f.requests[0].respond({status: "clarify", candidate_count: 121, message: "Narrow this search", facets: [],
    debug: {thinking: [{type: "reasoning", text: "Broad search rationale."}]}});
  await pending;
  assert.match(f.node("#search-thinking").innerHTML, /Broad search rationale/);
  assert.match(f.node("#results").innerHTML, /Screen all 121 anyway/);
});

test("Overlapping AI searches cancel old reasoning without replacing the new search", async () => {
  const f = fixture();
  const old = f.run('state.mode = "fast"; runAssistedSearch("old query")');
  const stream = f.requests[0].respondStream();
  stream.event("reasoning_delta", {text: "Old thought", phase: "plan", iteration: 1});
  await new Promise(setImmediate);
  const current = f.run('runAssistedSearch("new query")');
  await old;
  assert.equal(f.requests[0].signal.aborted, true);
  assert.equal(f.state().searchDebug.thinking.length, 0);
  f.requests[1].respond({results: [], plan: {}, debug: {thinking: [{type: "reasoning", text: "New thought"}]}});
  await current;
  assert.match(f.node("#search-thinking").innerHTML, /New thought/);
  assert.doesNotMatch(f.node("#search-thinking").innerHTML, /Old thought/);
});

test("Plain keyword search hides and invalidates earlier AI reasoning", async () => {
  const f = fixture();
  f.run('state.mode = "fast"; renderSearchThinking({thinking:[{type:"reasoning",text:"Old thought"}]})');
  f.node("#q").value = "ulcer";
  const pending = f.run("runSearch()");
  assert.equal(f.node("#search-thinking").hidden, true);
  assert.equal(f.state().searchDebug, null);
  f.requests[0].respond({results: [], mode: "fast"});
  await pending;
});

test("Concurrent screening reasoning stays grouped by batch", () => {
  const f = fixture();
  f.run(`renderSearchThinking({streaming:true, thinking:[]});
    applySearchEvent({event:"reasoning_delta",text:"Second ",phase:"screen",batch:2,iteration:1});
    applySearchEvent({event:"reasoning_delta",text:"First batch",phase:"screen",batch:1,iteration:1});
    applySearchEvent({event:"reasoning_delta",text:"batch",phase:"screen",batch:2,iteration:1});`);
  const steps = f.state().searchDebug.thinking;
  assert.equal(steps.length, 2);
  assert.equal(steps[0].text, "Second batch");
  assert.equal(steps[1].text, "First batch");
});

test("Search errors retain escaped reasoning and clear generating state", async () => {
  const f = fixture();
  const pending = f.run('state.mode = "fast"; runAssistedSearch("query")');
  const stream = f.requests[0].respondStream();
  stream.event("reasoning_delta", {text: "<script>sample</script>", phase: "plan", iteration: 1});
  await new Promise(setImmediate);
  stream.event("error", {error: "Search failed"});
  await pending;
  const html = f.node("#search-thinking").innerHTML;
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>/);
  assert.doesNotMatch(html, /Generating…/);
  assert.match(f.node("#results").innerHTML, /Search failed/);
});

test("Failed screening batches show an incomplete-results notice", () => {
  const f = fixture();
  f.run(`renderSearchThinking({screen_errors:["Timeout"],thinking:[
    {type:"error", text:"This batch failed",phase:"screen",batch:2}
  ]});`);
  assert.match(f.node("#search-thinking").innerHTML, /results may be incomplete/);
  assert.match(f.node("#search-thinking").innerHTML, /Batch 2/);
});

test("Interrupted search stream retains reasoning without a generating indicator", async () => {
  const f = fixture();
  const pending = f.run('state.mode = "fast"; runAssistedSearch("query")');
  const stream = f.requests[0].respondStream();
  stream.event("reasoning_delta", {text: "Partial planning", phase: "plan", iteration: 1});
  stream.close();
  await pending;
  assert.match(f.node("#search-thinking").innerHTML, /Partial planning/);
  assert.doesNotMatch(f.node("#search-thinking").innerHTML, /Generating…/);
  assert.match(f.node("#results").innerHTML, /stream ended/);
});

function moveFixture() {
  const f = fixture();
  f.node("#move-dialog").querySelector = (s) => f.node(`#move-dialog ${s}`);
  f.run("mountPreviewCards = () => {}; loadDecks = () => {}; ");
  return f;
}

const movePreview = (token) => ({preview_id: token, cards_to_move: 2, notes: 1,
  target: "GI", target_exists: true, from_decks: []});

test("Move confirmation sends the reviewed token and requires a new preview after failure", async () => {
  const f = moveFixture();
  f.run('openMoveDialog({nids:[1]})');
  f.requests[0].respond({decks:["GI"]});
  f.node("#move-target").value = "GI";
  const preview = f.run("previewMove()");
  f.requests[1].respond(movePreview("reviewed"));
  await preview;
  const confirm = f.run("confirmMove()");
  assert.equal(f.requests[2].payload.preview_id, "reviewed");
  await f.run("confirmMove()"); // Double click cannot create another request.
  assert.equal(f.requests.length, 3);
  f.requests[2].respond({error:"Cards changed; preview again", preview_required:true}, 409);
  await confirm;
  assert.equal(f.run("moveUi.previewId"), null);
  assert.equal(f.node('#move-dialog [data-act="confirm"]').disabled, true);
  const again = f.run("previewMove()");
  f.requests[3].respond(movePreview("fresh"));
  await again;
  assert.equal(f.run("moveUi.previewId"), "fresh");
  assert.equal(f.node('#move-dialog [data-act="confirm"]').disabled, false);
});

test("Out-of-order move previews cannot restore an older confirmation token", async () => {
  const f = moveFixture();
  f.run('openMoveDialog({nids:[1]})');
  f.requests[0].respond({decks:[]});
  f.node("#move-target").value = "GI";
  const old = f.run("previewMove()");
  const fresh = f.run("previewMove()");
  f.requests[2].respond(movePreview("fresh"));
  await fresh;
  f.requests[1].respond(movePreview("old"));
  await old;
  assert.equal(f.run("moveUi.previewId"), "fresh");
  f.node("#move-target").listeners.input();
  assert.equal(f.run("moveUi.previewId"), null);
  assert.equal(f.node('#move-dialog [data-act="confirm"]').disabled, true);
});

test("A preview from a closed move dialog cannot authorize another selection", async () => {
  const f = moveFixture();
  f.run('openMoveDialog({nids:[1]})');
  f.requests[0].respond({decks:[]});
  f.node("#move-target").value = "GI";
  const old = f.run("previewMove()");
  f.node("#move-dialog").close();
  f.run('openMoveDialog({nids:[2]})');
  f.requests[2].respond({decks:[]});
  f.node("#move-target").value = "GI";
  f.requests[1].respond(movePreview("old"));
  await old;
  assert.equal(f.run("moveUi.previewId"), null);
});

test("Uncertain history is visibly distinguished from confirmed changes", async () => {
  const f = moveFixture();
  const loading = f.run("loadMoveHistory()");
  f.requests[0].respond({moves:[{id:"recover",status:"uncertain",cards:2,target:"GI",created:1}]});
  await loading;
  assert.match(f.node("#move-history-list").innerHTML, /Outcome unconfirmed/);
  assert.match(f.node("#move-history-list").innerHTML, /data-id="recover"/);
});

test("Model choices persist separately for Groq and OpenRouter", () => {
  const storage = new Map([['ankiagent.model', 'qwen/qwen3.8-27b']]);
  const f = fixture({storage});
  f.run('window.addEventListener = () => {};');
  const select = f.node('#model-select');
  select.dataset.provider = 'groq';
  select.options = [{value:'openai/gpt-oss-120b', textContent:'GPT OSS'}, {value:'qwen/qwen3.8-27b', textContent:'Qwen'}];
  select.value = 'openai/gpt-oss-120b';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'qwen/qwen3.8-27b');
  select.dataset.provider = 'openrouter';
  select.options = [{value:'openai/gpt-6-luna', textContent:'Luna'}, {value:'google/gemini-3.8-flash', textContent:'Gemini'}];
  select.value = 'openai/gpt-6-luna';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'openai/gpt-6-luna');
  f.run('setModel("google/gemini-3.8-flash")');
  assert.equal(storage.get('ankiagent.model.groq'), 'qwen/qwen3.8-27b');
  assert.equal(storage.get('ankiagent.model.openrouter'), 'google/gemini-3.8-flash');
  select.value = 'openai/gpt-6-luna';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'google/gemini-3.8-flash');
  assert.equal(f.run('setModel("qwen/qwen3.8-27b")'), false);
});


test("Combined model picker remembers the selected provider's model and rejects removed choices", () => {
  const storage = new Map();
  const f = fixture({storage});
  f.run('window.addEventListener = () => {};');
  const select = f.node('#model-select');
  select.dataset.provider = 'all';
  select.options = [{value:'openai/gpt-oss-120b',textContent:'GPT OSS'}, {value:'openai/gpt-6-luna',textContent:'Luna'}];
  select.value = 'openai/gpt-oss-120b';
  f.run('bindModelPicker()');
  f.run('setModel("openai/gpt-6-luna")');
  select.value = 'openai/gpt-oss-120b';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'openai/gpt-6-luna');
  select.options = [select.options[0]];
  select.value = 'openai/gpt-oss-120b';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'openai/gpt-oss-120b');
  assert.equal(f.run('setModel("google/gemini-2.5-flash-lite")'), false);
});

test("Clearing a search removes stale selections and move actions", async () => {
  const f = fixture();
  f.run('state.mode="fast"; setCopyAllIds([101,102]); state.selected.add(101);');
  await f.run("runSearch()");
  assert.deepEqual(f.state().lastIds, []);
  assert.equal(f.node("#move-to-deck").hidden, true);
  assert.equal(f.node("#copy-all-ids").hidden, true);
});

test("Question IDs only go to the local lookup route and reject prose", async () => {
  const f = fixture();
  f.run('state.mode="fast"; state.byId=true');
  f.node("#id-branch").value = "Local::A";
  f.node("#q").value = "123, 456";
  const pending = f.run("runSearch()");
  assert.equal(f.requests[0].url, "/api/question-ids");
  assert.deepEqual(f.requests[0].payload.ids, ["123", "456"]);
  assert.equal(f.requests[0].payload.tag_prefix, "Local::A");
  assert.equal(f.requests[0].payload.q, undefined);
  f.requests[0].respond({results:[],total:0});
  await pending;
  f.node("#q").value = "not a number";
  await f.run("runSearch()");
  assert.equal(f.requests.length, 1);
  assert.match(f.node("#results").innerHTML, /numeric IDs/);
});

test("Checked notes carry over to another page only for the same search", async () => {
  const f = fixture();
  f.run('state.mode="fast"; setCopyAllIds([1,2]); state.selected.add(1); setCopyAllIds([3,4]);');
  assert.deepEqual(f.state().lastIds,[1]);
  f.node("#q").value = "fresh";
  const pending = f.run("runSearch()");
  assert.deepEqual(f.state().lastIds,[]);
  f.requests[0].respond({results:[],total:0});
  await pending;
  assert.equal(f.run("state.selected.size"),0);
});

test("All search modes send full sidebar paths, including commas and multiple tags", async () => {
  const tags = ["Yield::High", "Topic::Bladder,Kidney"];
  for (const mode of ["keyword", "byId", "aiAssist", "deep"]) {
    const f = fixture();
    f.run('state.mode = "fast"; state.activeTags = new Set(' + JSON.stringify(tags) + ')');
    if (mode !== "keyword") f.run("state." + mode + " = true");
    f.node("#q").value = "123";
    f.node("#id-branch").value = "Practice";
    const task = f.run("runSearch()");
    const req = f.requests[0];
    assert.deepEqual(req.payload ? req.payload.tags : new URL(req.url, "http://localhost").searchParams.getAll("tag"), tags);
    req.respond({results: [], total: 0});
    await task;
  }
});

test("Choosing a deck checks it immediately and only a separate click writes", async () => {
  const f = moveFixture();
  f.run('state.deck = "Study"; openMoveDialog({nids:[3]})');
  const markup = f.node("#move-dialog").innerHTML;
  assert.doesNotMatch(markup, /data-act="preview"/);
  assert(markup.indexOf('data-act="confirm"') < markup.indexOf('id="move-target"'));
  f.requests[0].respond({decks:["GI","Renal"]});
  await new Promise(setImmediate);
  const input = f.node("#move-target");
  const move = f.node('#move-dialog [data-act="confirm"]');
  input.value = "GI";
  const checking = input.listeners.input();
  input.listeners.change();
  assert.equal(f.requests.length, 2);
  assert.equal(f.requests[1].url, "/api/move/preview");
  assert.deepEqual(f.requests[1].payload, {nids:[3], source:"Study", target:"GI"});
  assert.equal(move.disabled, true);
  f.requests[1].respond(movePreview("GI-token"));
  await checking;
  assert.equal(move.disabled, false);
  assert.match(f.node("#move-preview").innerHTML, /GI/);
  input.value = "Renal";
  const again = input.listeners.input();
  assert.equal(move.disabled, true);
  assert.equal(f.node("#move-preview").innerHTML, "");
  await move.listeners.click();
  assert.equal(f.requests.length, 3);
  f.requests[2].respond({...movePreview("new-token"), target:"Renal", cards_to_move:1});
  await again;
  assert.equal(move.textContent, "Move 1 card");
  const writing = move.listeners.click();
  assert.equal(input.disabled, true);
  assert.equal(f.requests[3].url, "/api/move");
  assert.equal(f.requests[3].payload.preview_id, "new-token");
  f.requests[3].respond({id:"done", moved:1, target:"Renal"});
  await writing;
  assert.equal(input.disabled, false);
  assert.match(f.node("#move-status").innerHTML, /Undo/);
});

test("Typed decks wait for a pause, cleared targets invalidate summaries, zero moves stay disabled", async () => {
  const f = moveFixture();
  f.run('let tick; setTimeout = fn => { tick = fn; return 1; }; clearTimeout = () => { tick = null; }; openMoveDialog({nids:[1]})');
  const input = f.node("#move-target");
  for (const text of ["G", "GI", "GI::New"]) {
    input.value = text;
    input.listeners.input();
  }
  assert.equal(f.requests.length, 1);
  f.run("tick()");
  assert.equal(f.requests[1].payload.target, "GI::New");
  input.value = "";
  input.listeners.input();
  f.requests[1].respond({...movePreview("late"),target:"GI::New"});
  await new Promise(setImmediate);
  assert.equal(f.run("moveUi.previewId"), null);
  assert.equal(f.node("#move-status").innerHTML, "");
  input.value = "GI";
  input.listeners.input();
  const checking = input.listeners.change();
  assert.equal(f.run("tick"), null);
  f.requests[2].respond({...movePreview("empty"), cards_to_move:0});
  await checking;
  assert.equal(f.node('#move-dialog [data-act="confirm"]').disabled, true);
  await f.run("confirmMove()");
  assert.equal(f.requests.length, 3);
});

test("Large selections can be checked before the first page of notes finishes loading", async () => {
  const f = fixture();
  const dialog = f.node("#move-dialog");
  dialog.querySelector = s => f.node("#move-dialog " + s);
  const section = f.node("section");
  section.querySelector = s => f.node("section " + s);
  f.run('document.createElement = name => document.querySelector(name)');
  f.run('openMoveDialog({nids:Array.from({length:85}, (_, i) => i+1)})');
  assert.equal(f.requests[0].url, "/api/notes");
  assert.equal(f.requests[0].payload.nids.length, 50);
  f.node("#move-target").value = "Study";
  const check = f.node("#move-target").listeners.change();
  assert.equal(f.requests[2].payload.nids.length, 85);
  f.requests[2].respond({...movePreview("checked"), target:"Study", cards_to_move:100, notes:85});
  await check;
  assert.equal(f.node('#move-dialog [data-act="confirm"]').textContent, "Move 100 cards");
  f.requests[0].respond({notes:[]});
  await new Promise(setImmediate);
  assert.equal(f.node("section .preview-cards-more").hidden, false);
  assert.equal(f.run("moveUi.previewId"), "checked");
  assert.equal(dialog.scrollTop, 0);
});
