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
      isConnected: true, focus() {}, close() { this.open = false; this.listeners.close?.(); },
      showModal() { this.open = true; }, appendChild() {}, click() { return this.listeners.click?.(); },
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

test("Compact Tutor opens sources from a citation and collapses them on reset", () => {
  const f = fixture({render:true});
  f.run("renderTutor()");
  const button = f.node("#sources-toggle");
  button.getAttribute = key => button[key];
  assert.equal(button["aria-expanded"], "false");
  const citation = f.node(".cite");
  citation.dataset.ref = "1";
  f.node("#tutor-messages").querySelectorAll = () => [citation];
  f.node('#tutor-sources-list [data-source-ref="1"]').scrollIntoView = () => {};
  f.run('wireTutorCitations($("#tutor-messages"))');
  citation.listeners.click({preventDefault() {}});
  assert.equal(button["aria-expanded"], "true");
  button.listeners.click({currentTarget:button});
  assert.equal(button["aria-expanded"], "false");
  button.listeners.click({currentTarget:button});
  assert.equal(button["aria-expanded"], "true");
  f.run("renderTutorSources()");
  assert.equal(button["aria-expanded"], "false");
});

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

test("Effort is validated and remembered separately for each model", () => {
  const storage = new Map([["ankiagent.model.all", "google/gemini-3.8-flash"]]);
  const f = fixture({storage});
  f.run('window.addEventListener = () => {};');
  const model = f.node("#model-select"), effort = f.node("#effort-select");
  model.dataset.provider = "all";
  model.options = [
    {value: "luna", textContent: "Luna", dataset: {efforts: "none,low,high,max", defaultEffort: "low"}},
    {value: "hy", textContent: "Hy", dataset: {efforts: "none,high", defaultEffort: "none"}}
  ];
  effort.options = ["none", "low", "high", "max"].map(value => ({value}));
  model.value = "luna";
  f.run("bindModelPicker()");
  assert.equal(effort.value, "low");
  effort.value = "max";
  effort.listeners.change();
  assert.equal(f.state().effort, "max");
  f.run('setModel("hy")');
  assert.equal(effort.value, "none");
  assert.equal(effort.options[3].disabled, true);
  f.run('setModel("luna")');
  assert.equal(f.state().effort, "max");
  assert.equal(effort.options[3].disabled, false);
});

test("Free Router persists, uses Auto, flags paid embeddings and preserves the paid model effort", async () => {
  const storage = new Map([["ankiagent.effort.openrouter/free", "high"], ["ankiagent.effort.luna", "max"]]);
  const f = fixture({storage});
  f.run("window.addEventListener = () => {};");
  const select = f.node("#model-select"), effort = f.node("#effort-select");
  select.dataset.provider = "all";
  select.options = [
    {value: "luna", textContent: "Luna", dataset: {efforts: "low,max", defaultEffort: "low"}},
    {value: "openrouter/free", textContent: "OpenRouter Free Router", dataset: {efforts: "auto", defaultEffort: "auto"}},
  ];
  effort.options = ["auto","low","max"].map(value => ({value}));
  select.value = "luna";
  f.run("bindModelPicker()");
  select.value = "openrouter/free";
  select.listeners.change();
  assert.equal(storage.get("ankiagent.model.all"), "openrouter/free");
  assert.equal(effort.value, "auto");
  assert.equal(effort.disabled, true);
  assert.equal(f.node("#free-router-note").hidden, true);
  f.run("semanticState = {enabled:true}; updateFreeRouterNote()");
  assert.equal(f.node("#free-router-note").hidden, false);
  const done = f.send("Explain");
  assert.equal(f.requests[0].payload.model, "openrouter/free");
  assert.equal(f.requests[0].payload.effort, "auto");
  f.requests[0].respond({answer:"Answer", sources:[]});
  await done;
  f.run('setModel("luna")');
  assert.equal(effort.disabled, false);
  assert.equal(effort.value, "max");
  assert.equal(f.node("#free-router-note").hidden, true);
});

test("Removed provider choices fall back to OpenRouter", () => {
  const storage = new Map([['ankiagent.model', 'qwen/qwen3.8-27b']]);
  const f = fixture({storage});
  f.run('window.addEventListener = () => {};');
  const select = f.node('#model-select');
  select.dataset.provider = 'openrouter';
  select.options = [{value:'openai/gpt-6-luna', textContent:'Luna'}, {value:'deepseek/deepseek-v4.1-flash-1214', textContent:'DeepSeek'}];
  select.value = 'openai/gpt-6-luna';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'openai/gpt-6-luna');
  f.run('setModel("deepseek/deepseek-v4.1-flash-1214")');
  assert.equal(storage.get('ankiagent.model.openrouter'), 'deepseek/deepseek-v4.1-flash-1214');
  select.value = 'openai/gpt-6-luna';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'deepseek/deepseek-v4.1-flash-1214');
  assert.equal(f.run('setModel("qwen/qwen3.8-27b")'), false);
});


test("Combined model picker remembers the selected provider's model and rejects removed choices", () => {
  const storage = new Map();
  const f = fixture({storage});
  f.run('window.addEventListener = () => {};');
  const select = f.node('#model-select');
  select.dataset.provider = 'all';
  select.options = [{value:'deepseek/deepseek-v4.1-flash-1214',textContent:'DeepSeek'}, {value:'openai/gpt-6-luna',textContent:'Luna'}];
  select.value = 'deepseek/deepseek-v4.1-flash-1214';
  f.run('bindModelPicker()');
  f.run('setModel("openai/gpt-6-luna")');
  select.value = 'deepseek/deepseek-v4.1-flash-1214';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'openai/gpt-6-luna');
  select.options = [select.options[0]];
  select.value = 'deepseek/deepseek-v4.1-flash-1214';
  f.run('bindModelPicker()');
  assert.equal(f.state().model, 'deepseek/deepseek-v4.1-flash-1214');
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

test("Ordinary Tutor never checks or installs Ambient on startup", async () => {
  const f = fixture({render:true});
  f.run('window.pywebview = {api:{open_ambient_addon(){ throw Error("Unexpected install"); }}}');
  await bootMode(f, "tutor");
  assert.deepEqual(f.requests, []);
  assert(!f.node("#ambient-dialog").open);
  assert.equal(f.run("ambient"), null);
});

test("Optional setup guides installation and restart without enabling a session", async () => {
  const f = fixture({render:true});
  f.run(`
    window.installs = 0;
    window.pywebview = {api:{open_ambient_addon(){ ++installs; }, open_anki(){}, reveal_ambient_addon(){}}};
    window.setTimeout = fn => { window.poll = fn; };
  `);
  await bootMode(f, "tutor&settings=ambient");
  assert(f.node("#ambient-dialog").open);
  async function respond(status) {
    assert.equal(f.requests.length, 1);
    const check = f.requests.shift();
    assert.equal(check.url, "/api/ambient/status");
    check.respond({status});
    await new Promise(setImmediate);
  }
  await respond("missing");
  assert.equal(f.run("installs"), 0);
  assert(!f.node("#ambient-install").hidden);
  assert(f.node("#ambient-start").disabled);
  await f.node("#ambient-install").click();
  assert.equal(f.run("installs"), 1);
  assert.match(f.node("#ambient-status").textContent, /Confirm/);
  for (const status of ["installed", "disabled", "connected"]) {
    f.run("poll()");
    await respond(status);
    assert(f.node("#ambient-install").hidden);
    assert.equal(f.node("#ambient-start").disabled, status !== "connected");
    assert.equal(f.run("ambient"), null);
    assert.deepEqual(f.requests, []);
  }
  f.node("#ambient-close").click();
  assert.equal(f.run("installs"), 1);
  assert.equal(f.run("ambient"), null);
});

test("Ambient checks stop on dismissal and a failed handoff offers Finder", async () => {
  const f = fixture({render:true});
  f.run(`
    window.pywebview = {api:{open_ambient_addon(){throw Error("unavailable");},reveal_ambient_addon(){}}};
    renderTutor();
  `);
  const first = f.node("#ambient-toggle").click();
  f.node("#ambient-close").click();
  const second = f.node("#ambient-toggle").click();
  f.requests[0].respond({status:"connected"});
  await first;
  assert(f.node("#ambient-start").disabled);
  f.requests[1].respond({status:"missing"});
  await second;
  await f.node("#ambient-install").click();
  assert(f.node("#ambient-help").open);
  assert(!f.node("#ambient-reveal").hidden);
  f.node("#ambient-close").click();
  assert.equal(f.run("ambient"), null);
});

async function ambientFixture({ahead, style, status = "connected"} = {}) {
  const storage = new Map([["ankiagent.clearChatOnClose", "false"]]);
  if (ahead !== undefined) storage.set("ankiagent.ambientLookahead", String(ahead));
  if (style) storage.set("ankiagent.ambientStyle", style);
  const f = fixture({render: true, storage});
  f.run(`
    window.EventSource = class {
      constructor(url) { window.events = this; this.url = url; }
      close() { this.closed = true; }
    };
    renderNote = () => ({dataset:{}, classList:{add(){}}});
    state.tutorMessages = [{role:"user",content:"Manual chat"}];
    state.model = "chosen-model";
    state.deck = "Test::Study";
    renderTutor();
  `);
  f.node("#tutor-input").value = "Unsaved draft";
  assert.equal(f.run("window.events"), undefined);
  const check = f.node("#ambient-toggle").click();
  assert.equal(f.requests.length, 1);
  f.requests.shift().respond({status});
  await check;
  assert.equal(f.run("window.events"), undefined); // no subscription without opt-in
  f.node("#ambient-start").listeners.click();
  const events = f.run("window.events");
  assert.match(events.url, /deck=Test%3A%3AStudy/);
  function review(phase, id = "one") {
    events.onmessage({data: JSON.stringify({phase, review:id, text:"Secret " + id, cardId:id === "one" ? "11" : "12"})});
  }
  return {...f, storage, events, review, chat: f.node("#tutor-messages")};
}

function study(f, phase, id, extra = {}) {
  f.run("window.events").onmessage({data:JSON.stringify({
    phase, review:"visit" + id, text:"Card " + id, cardId:String(id), reps:0, ...extra,
  })});
}
const prediction = {cardId:"2", text:"Card 2", reps:0};

test("The Ambient-only add-on can start a session with lookahead without installing Live", async () => {
  const f = await ambientFixture({status:"ambient_only"});
  assert.match(f.events.url, /lookahead=1/);
  assert.equal(f.node("#ambient-dialog").open, false);
  assert.equal(f.node("#ambient-preview-options").hidden, false);
  assert.equal(f.requests.length, 0);
  study(f, "question", 1, {next:prediction});
  assert.deepEqual(f.requests.map(r => r.payload.ambient_card_id), ["1", "2"]);
  f.run("stopAmbient()");
});

test("Lookahead defaults on, remembers opt-out and leaves the older add-on usable", async () => {
  const f = await ambientFixture();
  assert.equal(f.node("#ambient-lookahead").checked, true);
  assert.match(f.events.url, /lookahead=1/);
  f.node("#ambient-lookahead").checked = false;
  f.node("#ambient-lookahead").listeners.change();
  assert.equal(f.storage.get("ankiagent.ambientLookahead"), "false");
  for (const opts of [{ahead:false}, {status:"legacy"}]) {
    const off = await ambientFixture(opts);
    assert.match(off.events.url, /lookahead=0/);
    study(off,"question",1,{next:prediction});
    study(off,"answer",1);
    assert.equal(off.requests.length,1);
    if (opts.status) assert.equal(off.node("#ambient-download").hidden,false);
    off.run("stopAmbient()");
  }
});

test("The question starts both turns immediately and each flip reveals only its own reply", async () => {
  const f = await ambientFixture();
  study(f,"question",1,{next:prediction});
  assert.equal(f.requests.length,2);
  assert.equal(f.requests[0].payload.ambient_card_id,"1");
  assert.deepEqual(f.requests[1].payload.messages,[{role:"user",content:"Card 2"}]);
  assert.equal(f.requests[1].payload.ambient_card_id,"2");
  study(f,"question",1,{next:prediction});
  f.requests[1].respond({answer:"Future fact [1]", sources:[{ref:"1",cited:true}],debug:{usage:usage(100,30,.02)}});
  f.requests[0].respond({answer:"Reading now", debug:{usage:usage(50,15,.01)}});
  await new Promise(setImmediate);
  study(f,"answer",4);
  assert.doesNotMatch(f.chat.innerHTML,/Reading now|Future fact|Card 2/);
  assert(f.node("#tutor-sources-rail").hidden);
  study(f,"answer",1,{next:{cardId:"3",text:"Wrong forecast"}});
  assert.equal(f.requests.length,2);
  assert.match(f.chat.innerHTML,/Reading now/);
  assert.doesNotMatch(f.chat.innerHTML,/Future fact|Card 2/);
  assert.equal(f.node("#tutor-tokens").textContent,"150 in · 45 out");
  study(f,"question",2);
  assert(!f.state().tutorPending);
  assert.doesNotMatch(f.chat.innerHTML,/Future fact|Reading now/);
  assert(f.node("#tutor-sources-rail").hidden);
  study(f,"answer",2);
  assert.match(f.chat.innerHTML,/Future fact/);
  assert(!f.node("#tutor-sources-rail").hidden);
  assert.equal(f.requests.length,2);
  assert.equal(f.node("#tutor-tokens").textContent,"150 in · 45 out");
});

test("Advancing reuses the pending prediction and immediately starts exactly one more", async () => {
  const f = await ambientFixture();
  study(f,"question",1,{next:prediction});
  study(f,"answer",1);
  study(f,"question",2,{next:{cardId:"3",text:"Card 3",reps:0}});
  assert.deepEqual(f.requests.map(r=>r.payload.ambient_card_id),["1","2","3"]);
  assert(f.requests[0].signal.aborted);
  assert(!f.requests[1].signal.aborted);
  f.requests[2].respond({answer:"Third answer"});
  f.requests[1].respond({answer:"Second answer"});
  await new Promise(setImmediate);
  assert.doesNotMatch(f.chat.innerHTML,/Second answer|Third answer/);
  study(f,"answer",2);
  assert.match(f.chat.innerHTML,/Second answer/);
  assert.doesNotMatch(f.chat.innerHTML,/Third answer/);
  study(f,"question",3);
  study(f,"answer",3);
  assert.match(f.chat.innerHTML,/Third answer/);
  assert.equal(f.requests.length,3);
});

test("Lookahead can be promoted mid-stream, with independent follow-up costs and hidden tools", async () => {
  const f = await ambientFixture();
  study(f,"question",1,{next:prediction});
  const queue = f.requests[1].respondStream();
  queue.event("usage",{usage:usage(100,7,.03,true)});
  queue.event("answer_delta",{text:"Incoming"});
  queue.event("tool",{step:{type:"tool",text:"Future search"}});
  f.requests[0].respond({answer:"First",debug:{usage:usage(20,4,.01)}});
  await new Promise(setImmediate);
  assert.equal(f.node("#tutor-tokens").textContent,"≈ 120 in · 11 out");
  study(f,"answer",1);
  const sent = f.send("Explain again");
  assert.deepEqual(f.requests[2].payload.messages.map(m=>m.content),["Card 1","First","Explain again"]);
  f.requests[2].respond({answer:"Follow up",debug:{usage:usage(15,5,.005)}});
  await sent;
  assert.doesNotMatch(f.chat.innerHTML,/Future search|Incoming/);
  study(f,"question",2);
  assert(!f.requests[1].signal.aborted);
  assert.equal(f.requests.length,3);
  assert(f.state().tutorPending);
  assert.doesNotMatch(f.chat.innerHTML,/Future search|Incoming/);
  study(f,"answer",2);
  assert.match(f.chat.innerHTML,/Future search[\s\S]*Incoming/);
  queue.event("done",{answer:"Second",debug:{usage:usage(102,13,.04)}});
  await new Promise(setImmediate);
  assert.match(f.chat.innerHTML,/Second/);
  assert.equal(f.node("#tutor-tokens").textContent,"137 in · 22 out");
  assert.equal(f.node("#tutor-cost").textContent,"Est. $0.0550");
});

test("A changed card, failed prediction, changed model or stop cannot leak an old prediction", async () => {
  for (const reason of ["other", "edit", "failure", "model", "stop"]) {
    const f = await ambientFixture();
    study(f,"question",1,{next:prediction});
    if (reason === "failure") {
      f.requests[1].respond({error:"not ready"});
      await new Promise(setImmediate);
    }
    if (reason === "stop") {
      f.run("stopAmbient()");
      assert(f.requests[1].signal.aborted && f.requests[0].signal.aborted);
      continue;
    }
    if (reason === "model") f.run('state.model = "other"');
    const id = reason === "other" ? 3 : 2;
    study(f,"question",id,reason === "edit" ? {text:"Edited card"} : {});
    assert.equal(f.requests.length,3);
    if (reason !== "failure") {
      assert(f.requests[1].signal.aborted);
      f.requests[1].respond({answer:"Wrong prediction"});
    }
    f.requests[2].respond({answer:"Correct"});
    await new Promise(setImmediate);
    study(f,"answer",id);
    assert.match(f.chat.innerHTML,/Correct/);
    assert.doesNotMatch(f.chat.innerHTML,/Wrong prediction|not ready/);
  }
});

test("Again survives undo eviction, Hard and a pause. Good and Easy release it", async () => {
  for (const grade of [3,4]) {
    const f = await ambientFixture();
    study(f,"answer",2);
    f.requests[0].respond({answer:"Reusable [1]",sources:[{cited:true,ref:"1"}],debug:{usage:usage(30,20,.001)}});
    await new Promise(setImmediate);
    study(f,"graded",2,{grade:1,reps:1});
    for (let i=3;i<8;i++) {
      study(f,"question",i,i === 7 ? {next:{...prediction,reps:1}} : {});
      f.requests.at(-1).respond({answer:"Other"});
      await new Promise(setImmediate);
    }
    study(f,"answer",7);
    assert.equal(f.requests.length,6);
    study(f,"question",2,{reps:1});
    assert.doesNotMatch(f.chat.innerHTML,/Reusable/);
    study(f,"answer",2,{reps:1});
    assert.match(f.chat.innerHTML,/Reusable/);
    assert(!f.node("#tutor-sources-rail").hidden);
    assert.equal(f.node("#tutor-tokens").textContent,"30 in · 20 out");
    study(f,"graded",2,{grade:2,reps:2});
    f.run("stopAmbient(); startAmbient()");
    study(f,"answer",2,{reps:2});
    assert.equal(f.requests.length,6);
    assert.match(f.chat.innerHTML,/Reusable/);
    assert.equal(f.node("#tutor-tokens").textContent,"0 in · 0 out");
    study(f,"graded",2,{grade,reps:3});
    assert.equal(f.run("againCards.size"),0);
    study(f,"question",8);
    study(f,"question",2,{reps:3});
    assert.equal(f.requests.length,8);
    assert.doesNotMatch(f.storage.get("ankiagent.chatHistory"),/Reusable/);
  }
});

test("Again expires at the Anki day boundary and cannot reuse changed review inputs", async () => {
  for (const reason of ["day","edit","effort","gradeWhilePaused"]) {
    const f = await ambientFixture({ahead:false});
    const dayCutoff = Math.ceil(Date.now()/1000)+3600;
    study(f,"answer",2,{dayCutoff});
    f.requests[0].respond({answer:"Prior day"});
    await new Promise(setImmediate);
    study(f,"graded",2,{grade:1,reps:1,dayCutoff});
    study(f,"question",3,{dayCutoff});
    if (reason === "effort") f.run('state.effort="high"');
    study(f,"question",2,{reps:reason === "gradeWhilePaused" ? 2 : 1,
      dayCutoff:reason === "day" ? dayCutoff+86400 : dayCutoff,
      text:reason === "edit" ? "Updated" : "Card 2"});
    assert.equal(f.requests.length,3);
    if (reason === "day") assert.equal(f.run("againCards.size"),0);
  }
});

test("Ambient prefetches once, hiding the card, sources and full answer until the matching flip", async () => {
  const f = await ambientFixture();
  f.review("question");
  f.review("question");
  assert.equal(f.requests.length, 1);
  assert.deepEqual(f.requests[0].payload, {
    messages:[{role:"user",content:"Secret one"}], deck:"Test::Study", model:"chosen-model",
    ambient_card_id:"11", stream:true,
  });
  assert.equal(f.node("#tutor-composer").hidden, true);
  assert.doesNotMatch(f.chat.innerHTML, /Secret|Thinking/);
  f.requests[0].respond({answer:"Hidden fact [1]",sources:[{ref:"1",cited:true}],debug:{thinking:[]}});
  await new Promise(setImmediate);
  f.review("answer", "wrong");
  assert.doesNotMatch(f.chat.innerHTML, /Secret|Thinking|Hidden fact/);
  assert.equal(f.node("#tutor-sources-rail").hidden, true);
  assert.doesNotMatch(f.storage.get("ankiagent.chatHistory"), /Secret|Hidden fact/);
  f.review("answer");
  f.review("answer");
  assert.equal(f.requests.length, 1);
  assert.doesNotMatch(f.chat.innerHTML, /Secret one/);
  assert.match(f.chat.innerHTML, /Hidden fact/);
  assert(!f.node("#ambient-prompt-toggle").hidden);
  f.node("#ambient-prompt-toggle").click();
  assert.match(f.chat.innerHTML, /Secret one[\s\S]*Hidden fact/);
  f.node("#ambient-prompt-toggle").click();
  assert.doesNotMatch(f.chat.innerHTML, /Secret one/);
  assert.equal(f.node("#tutor-sources-rail").hidden, false);
  assert.equal(f.node("#tutor-composer").hidden, false);
  const followup = f.send("Why?");
  assert.equal(f.requests[1].payload.ambient, true);
  assert.equal(f.requests[1].payload.messages[0].content, "Secret one");
  assert.equal(f.requests[1].payload.messages[1].content, "Hidden fact [1]");
  assert.equal(f.requests[1].payload.ambient_card_id, undefined);
  f.requests[1].respond({answer:"Because"});
  await followup;
  assert.match(f.chat.innerHTML, /Why\?/);
  assert.doesNotMatch(f.chat.innerHTML, /Secret one/);
  f.node("#ambient-toggle").listeners.click();
  assert(f.events.closed);
  assert.equal(f.node("#tutor-input").value,"Unsaved draft");
  assert.deepEqual(f.state().tutorMessages, [{role:"user",content:"Manual chat"}]);
  assert.doesNotMatch(f.storage.get("ankiagent.chatHistory"), /Secret|Hidden fact|Because/);
});

test("Preceptor waits for the flip, then offers hints and the full explanation", async () => {
  const f = await ambientFixture({style:"preceptor"});
  const actions = f.node("#preceptor-actions");
  assert.equal(f.node("#ambient-style").value, "preceptor");
  f.review("question");
  assert.equal(f.requests[0].payload.ambient_style, "preceptor");
  assert.match(f.chat.innerHTML, /Preparing your question/);
  f.requests[0].respond({answer:"Why is this right?"});
  await new Promise(setImmediate);
  assert.doesNotMatch(f.chat.innerHTML, /Why is this right/);
  assert.equal(actions.hidden, true);
  f.node("#preceptor-hint").click();
  assert.equal(f.requests.length, 1);
  f.review("answer");
  assert.match(f.chat.innerHTML, /Why is this right/);
  assert.equal(actions.hidden, false);
  assert.equal(f.node("#tutor-input").placeholder, "Explain your thinking…");
  f.node("#tutor-input").value = "My draft";
  const hint = f.node("#preceptor-hint").click();
  assert.equal(actions.hidden, true);
  assert.equal(f.node("#tutor-input").value, "My draft");
  assert.equal(f.requests[1].payload.ambient, true);
  assert.equal(f.requests[1].payload.ambient_style, "preceptor");
  assert.equal(f.requests[1].payload.messages.at(-1).content, "Give me a hint.");
  f.requests[1].respond({answer:"Think about the enzyme."});
  await hint;
  const full = f.node("#preceptor-explain").click();
  assert.match(f.requests[2].payload.messages.at(-1).content, /full explanation/);
  f.requests[2].respond({answer:"Everything"});
  await full;
  f.run("stopAmbient()");
  assert.equal(actions.hidden, true);
  assert.notEqual(f.node("#tutor-input").placeholder, "Explain your thinking…");
});

test("Preceptor on request sends nothing until the button is clicked on a flipped card", async () => {
  const f = await ambientFixture({style:"ondemand"});
  const button = f.node("#precept-card");
  assert.match(f.events.url, /lookahead=0/);
  assert.equal(button.hidden, false);
  for (const id of [1, 2, 3]) {
    study(f, "question", id, {next:{cardId:String(id + 1), text:"Card " + (id + 1), reps:0}});
    assert.equal(button.disabled, true);
    button.click();
    study(f, "answer", id);
    assert.equal(button.disabled, false);
    assert.equal(f.node("#tutor-composer").hidden, true);
    assert.match(f.chat.innerHTML, /Nothing has been sent/);
  }
  assert.equal(f.requests.length, 0);
  const failed = button.click();
  button.click();
  assert.equal(f.requests.length, 1);
  assert.equal(f.requests[0].payload.ambient_card_id, "3");
  assert.equal(f.requests[0].payload.ambient_style, "preceptor");
  assert.deepEqual(f.requests[0].payload.messages, [{role:"user", content:"Card 3"}]);
  f.requests[0].respond({error:"Offline"}, 502);
  await failed;
  assert.equal(button.disabled, false);
  const retry = button.click();
  assert.deepEqual(f.requests[1].payload.messages, [{role:"user", content:"Card 3"}]);
  f.requests[1].respond({answer:"Why is it right?"});
  await retry;
  assert.equal(button.disabled, true);
  assert.equal(f.node("#tutor-composer").hidden, false);
  assert.equal(f.node("#preceptor-actions").hidden, false);
  const reply = f.send("Because of the enzyme");
  assert.equal(f.requests[2].payload.ambient, true);
  assert.equal(f.requests[2].payload.messages[0].content, "Card 3");
  f.requests[2].respond({answer:"Right"});
  await reply;
  study(f, "question", 4);
  assert.equal(f.requests.length, 3);
  assert.equal(f.node("#preceptor-actions").hidden, true);
  f.run("stopAmbient()");
  assert.equal(button.hidden, true);
  assert.equal(f.node("#tutor-composer").hidden, false);
});

test("Ambient keeps full explanations by default and never reuses a reply from the other style", async () => {
  const f = await ambientFixture({ahead:false});
  assert.equal(f.node("#ambient-style").value, "full");
  study(f, "question", 1);
  assert.equal(f.requests[0].payload.ambient_style, undefined);
  f.requests[0].respond({answer:"Explained"});
  await new Promise(setImmediate);
  study(f, "answer", 1);
  assert.equal(f.node("#preceptor-actions").hidden, true);
  study(f, "graded", 1, {grade:1, reps:1});
  f.run("stopAmbient()");
  f.node("#ambient-style").value = "preceptor";
  f.node("#ambient-style").listeners.change();
  assert.equal(f.storage.get("ankiagent.ambientStyle"), "preceptor");
  f.run("startAmbient()");
  study(f, "question", 1, {review:"again", reps:1});
  assert.equal(f.requests.length, 2);
  assert.equal(f.requests[1].payload.ambient_style, "preceptor");
  f.run("stopAmbient()");
});

test("Ambient can undo three cards with citations, no spoilers, no inference and no new charges", async () => {
  const f = await ambientFixture();
  const event = (phase, review, id) => f.events.onmessage({data:JSON.stringify({
    phase, review, cardId:String(id), text:"Secret " + id,
  })});
  for (let i = 1; i <= 4; i++) {
    event("question", "turn" + i, i);
    f.requests.at(-1).respond({answer:"Answer " + i + " [1]", sources:[{ref:"1", cited:true}],
      debug:{usage:usage(50, 10, .001)}});
    await new Promise(setImmediate);
    event("answer", "turn" + i, i);
  }
  f.node("#ambient-prompt-toggle").click();
  for (let i = 3; i >= 1; i--) {
    event("question", "undo" + i, i);
    assert.equal(f.requests.length, 4);
    assert.equal(f.run("ambient.recent.size"), 3);
    assert.doesNotMatch(f.chat.innerHTML, /Answer|Secret/);
    assert(f.node("#tutor-sources-rail").hidden);
    event("answer", "turn" + i, i); // old presentation cannot reveal this one
    assert.doesNotMatch(f.chat.innerHTML, /Answer|Secret/);
    event("answer", "undo" + i, i);
    assert.match(f.chat.innerHTML, new RegExp("Answer " + i));
    assert.doesNotMatch(f.chat.innerHTML, /Secret/);
    assert(!f.node("#tutor-sources-rail").hidden);
    assert.equal(f.node("#tutor-tokens").textContent, "200 in · 40 out");
    assert.equal(f.node("#tutor-cost").textContent, "Est. $0.0040");
  }
  const follow = f.send("Why?");
  assert.equal(f.requests[4].payload.messages[1].content, "Answer 1 [1]");
  f.requests[4].respond({answer:"Follow-up"});
  await follow;
  event("question", "again", 1);
  event("answer", "again", 1);
  assert.equal(f.requests.length, 5);
  assert.doesNotMatch(f.chat.innerHTML, /Follow-up|Why/);
  f.run("stopAmbient(); startAmbient()");
  f.run('handleReviewEvent({phase:"question",review:"new",text:"Secret 1",cardId:"1"})');
  assert.equal(f.requests.length, 6);
  assert.doesNotMatch(f.storage.get("ankiagent.chatHistory"), /Answer|Secret/);
});

test("Ambient evicts the oldest response and misses for different inputs, errors and empty replies", async () => {
  const f = await ambientFixture();
  let n = 0;
  async function fresh(cardId, text = "Same", reply = {answer:"OK"}) {
    f.events.onmessage({data:JSON.stringify({phase:"question", review:"turn" + ++n, text, cardId})});
    assert.equal(f.requests.length, n);
    f.requests.at(-1).respond(reply);
    await new Promise(setImmediate);
    assert(f.run("ambient.recent.size") <= 3);
  }
  for (const id of ["1", "2", "3", "4", "5", "1"]) await fresh(id);
  await fresh("1", "Edited");
  f.run('state.effort = "high"');
  await fresh("1", "Edited");
  f.run('state.model = "new-model"');
  await fresh("1", "Edited");
  await fresh("6", "Broken", {error:"try again"});
  await fresh("6", "Broken", {answer:""});
  await fresh("6", "Broken");
});

test("Ambient groups only retrieved citations and strips old headings on flip and stop", async () => {
  const f = await ambientFixture();
  const html = f.run('restoreCitations(protectCitations("Example [1,3, 3, 99]", [{ref:"1"},{ref:"3"}]), {interactive:true})');
  assert.deepEqual(Array.from(html.matchAll(/data-ref="(\d+)"/g), m => m[1]), ["1", "3"]);
  f.review("question");
  const reply = f.requests[0].respondStream();
  reply.event("answer_delta", {text:"**High Yield**: Example"});
  await new Promise(setImmediate);
  f.review("answer");
  assert.match(f.chat.innerHTML, /Example/);
  assert.doesNotMatch(f.chat.innerHTML, /High Yield/);
  f.run("stopTutor()");
  assert.doesNotMatch(f.chat.innerHTML, /High Yield/);
});

test("Ambient hides streaming tokens and tools, then reveals partial and subsequent text on flip", async () => {
  const f = await ambientFixture();
  f.review("question");
  const reply = f.requests[0].respondStream();
  reply.event("tool", {step: {type: "tool", text: "Hidden query"}});
  reply.event("answer_delta", {text: "Partial answer"});
  await new Promise(setImmediate);
  assert.equal(f.state().tutorLive.content, "Partial answer");
  f.run("renderTutorProgress(); renderTutorMessages()");
  assert.doesNotMatch(f.chat.innerHTML, /Secret|Partial answer|Hidden query|Thinking/);
  f.review("answer");
  assert.match(f.chat.innerHTML, /Hidden query[\s\S]*Partial answer/);
  reply.event("done", {answer: "Completed explanation", sources: []});
  await new Promise(setImmediate);
  assert.match(f.chat.innerHTML, /Completed explanation/);
  f.review("question", "two");
  assert.doesNotMatch(f.chat.innerHTML, /Completed explanation|Secret|Hidden query/);
  f.run("handleChatWindowClose()");
  assert(f.requests[1].signal.aborted && f.events.closed);
  f.review("answer", "two");
  assert.equal(f.requests.length, 2);
  assert.equal(f.state().tutorMessages[0].content, "Manual chat");
});

test("Ambient ignores stale completions and retries a repeated unfinished card", async () => {
  const f = await ambientFixture();
  for (const phase of ["idle", "profile", "outside", "empty", "missing", "disconnected"]) {
    f.events.onmessage({data: JSON.stringify({phase})});
  }
  assert.equal(f.requests.length, 0);
  f.review("answer"); // switched on mid-review
  f.review("question", "two");
  assert(f.requests[0].signal.aborted);
  f.requests[0].respond({answer:"Stale"});
  await new Promise(setImmediate);
  assert.equal(f.state().tutorPending,true);
  assert.doesNotMatch(f.chat.innerHTML, /Stale|Secret/);
  assert.deepEqual(f.requests[1].payload.messages, [{role:"user",content:"Secret two"}]);
  f.events.onmessage({data:JSON.stringify({phase:"question",review:"again",text:"Secret two",cardId:"12"})});
  assert(f.requests[1].signal.aborted);
  assert.equal(f.requests.length,3);
  f.events.onerror();
  assert(f.requests[2].signal.aborted);
  assert.match(f.chat.innerHTML, /Waiting for Anki/);
  f.run("stopAmbient()");
  f.review("question", "three");
  assert.equal(f.requests.length, 3);
});

function usage(input, output, cost, estimated = false) {
  return {input_tokens: input, output_tokens: output, cost_usd: cost, estimated};
}

test("Tutor totals replace provisional counts, span models, and reset with the chat", async () => {
  const storage = new Map([["ankiagent.clearChatOnClose", "false"]]);
  const f = fixture({render:true, storage});
  f.run("renderTutor()");
  const counts = f.node("#tutor-tokens"), cost = f.node("#tutor-cost");
  assert.equal(counts.textContent, "0 in · 0 out");
  const first = f.send("First");
  const reply = f.requests[0].respondStream();
  reply.event("usage", {usage:usage(105, 5, .0003, true)});
  await new Promise(setImmediate);
  assert.equal(counts.textContent,"≈ 105 in · 5 out");
  reply.event("usage", {usage:usage(100, 9, .0001)});
  reply.event("usage", {usage:usage(300, 20, .0004)});
  reply.event("done", {answer:"Answer", debug:{usage:usage(300, 20, .0004)}});
  await first;
  assert.equal(counts.textContent,"300 in · 20 out");
  assert.equal(cost.textContent, "Est. $0.0004");
  f.run('state.model = "another-model"');
  const second = f.send("Follow-up");
  f.requests[1].respond({answer:"Answer", debug:{usage:usage(800, 110, .003)}});
  await second;
  assert.equal(counts.textContent, "1,100 in · 130 out");
  assert.equal(cost.textContent, "Est. $0.0034");
  const reopened = fixture({render:true, storage});
  reopened.run("restoreChatHistory(); renderTutor()");
  assert.equal(reopened.node("#tutor-tokens").textContent, counts.textContent);
  reopened.node("#tutor-clear-chat").click();
  assert.equal(reopened.node("#tutor-tokens").textContent, "0 in · 0 out");
  assert.equal(reopened.node("#tutor-cost").textContent, "Est. $0.0000");
});

test("Ambient counts consecutive cards, manual follow-ups and interrupted work independently", async () => {
  const f = await ambientFixture();
  f.run('state.tutorUsage = {input_tokens: 55, output_tokens: 42, cost_usd: 0.1}');
  const counts = f.node("#tutor-tokens");
  assert.equal(counts.textContent, "0 in · 0 out");
  f.review("question");
  f.requests[0].respond({answer:"Hidden",debug:{usage:usage(510, 50, .001)}});
  await new Promise(setImmediate);
  assert.equal(counts.textContent,"510 in · 50 out");
  assert(f.node("#ambient-prompt-toggle").hidden);
  assert.doesNotMatch(f.chat.innerHTML,/Secret|Hidden/);
  f.review("answer");
  f.node("#ambient-prompt-toggle").click();
  const followup = f.send("Elaborate");
  f.requests[1].respond({answer:"More",debug:{usage:usage(290, 25, .002)}});
  await followup;
  f.review("question", "two");
  const live = f.requests[2].respondStream();
  live.event("usage", {usage:usage(100, 12, .001, true)});
  await new Promise(setImmediate);
  f.review("question", "three");
  assert(f.requests[2].signal.aborted);
  f.requests[3].respond({answer:"Third",debug:{usage:usage(300, 80, .002)}});
  await new Promise(setImmediate);
  f.review("answer","three");
  assert.doesNotMatch(f.chat.innerHTML, /Secret three/);
  assert.equal(counts.textContent,"≈ 1,200 in · 167 out");
  assert.equal(f.node("#tutor-cost").textContent,"Est. $0.0060");
  f.run("stopAmbient()");
  assert.equal(counts.textContent, "55 in · 42 out");
  assert.equal(f.node("#tutor-cost").textContent,"Est. $0.1000");
  f.run("startAmbient()");
  assert.equal(counts.textContent, "0 in · 0 out");
});

test("Settings opens on the active mode and keeps Tutor and Ambient drafts separate", async () => {
  const f = await ambientFixture();
  f.run("bindTutorSettings()");
  const opening = f.run("openTutorSettings()");
  const ambient = {system_prompt:"Brief", first_turn_format:"One example"};
  const normal = {system_prompt:"Explain", first_turn_format:"Long"};
  assert.equal(f.requests[0].url, "/api/tutor/settings?mode=ambient");
  f.requests[0].respond({settings:ambient,defaults:ambient});
  await opening;
  const picker = f.node("#tutor-prompt-mode");
  assert.equal(picker.value, "ambient");
  f.node("#tutor-system-prompt").value = "Draft for Ambient";
  const other = picker.listeners.change({target:{value:"tutor"}});
  assert.equal(f.requests[1].url, "/api/tutor/settings");
  f.requests[1].respond({settings:normal,defaults:normal});
  await other;
  assert.equal(f.node("#tutor-system-prompt").value, normal.system_prompt);
  const back = picker.listeners.change({target:{value:"ambient"}});
  f.requests[2].respond({settings:ambient,defaults:ambient});
  await back;
  assert.equal(f.node("#tutor-system-prompt").value, "Draft for Ambient");
  const saving = f.node("#tutor-settings-form").listeners.submit({preventDefault() {}});
  assert.equal(f.requests[3].url, "/api/tutor/settings?mode=ambient");
  assert.equal(f.requests[3].payload.system_prompt,"Draft for Ambient");
  f.review("question");
  f.requests[4].respond({answer:"Old instructions"});
  await new Promise(setImmediate);
  f.requests[3].respond({settings:ambient,defaults:ambient});
  await saving;
  f.events.onmessage({data:JSON.stringify({phase:"question",review:"again",text:"Secret one",cardId:"11"})});
  assert.equal(f.requests.length, 6);
});

const semanticPreview = {
  token:"preview", deck:"Study", total:28667, remaining:28667, shortened:0, skipped:0,
  enabled:false, available:false, automatic:true, running:false, size:0, updated:"",
  batches:224, estimate:0.0353, full_cost:0.0353, cost:0, model:"example", error:"",
};

test("Semantic preview stays local and preserves the open Tutor when indexing begins", async () => {
  const f = fixture({render:true});
  f.run("document.querySelectorAll = () => []; renderTutor(); bindSemantic();");
  const original = f.node("#results").innerHTML;
  const opening = f.run("openSemantic(true)");
  assert.equal(f.requests[0].url, "/api/semantic");
  assert.equal(f.requests[0].payload, null);
  f.requests[0].respond(semanticPreview);
  await new Promise(setImmediate);
  assert.match(f.node("#semantic-estimate").textContent, /0.0353.*2–6/);
  assert.equal(f.requests.length, 1);
  f.node("#semantic-auto").checked = false;
  f.node("#semantic-auto").listeners.change();
  assert.equal(f.requests.length, 1);
  const saving = f.node("#semantic-update").click();
  assert.deepEqual(f.requests[1].payload,{action:"update", token:"preview",automatic:false});
  f.requests[1].respond({...semanticPreview, remaining:0, size:65000, enabled:true, available:true});
  await saving;
  await opening;
  assert.equal(f.node("#results").innerHTML,original);
  assert.equal(f.node("#semantic-dialog").open,false);
  assert.equal(f.node("#semantic-query-label").hidden,false);
  assert.equal(f.node("#semantic-query").checked,true);
});

test("Semantic lookup requires an available index and respects keyword-only mode", async () => {
  const f = fixture();
  f.run("state.mode='fast'; bindSemantic();");
  f.node("#q").value = "weather";
  f.node("#semantic-query").checked = true;
  f.run("renderSemantic("+JSON.stringify(semanticPreview)+")");
  const before = f.run("runSearch()");
  assert.match(f.requests[0].url, /^\/api\/search\?/);
  f.requests[0].respond({results:[]}); await before;
  f.run("renderSemantic("+JSON.stringify({...semanticPreview,enabled:true,available:true,remaining:0})+")");
  const after = f.run("runSearch()");
  assert.equal(f.requests[1].url, "/api/hybrid-search");
  assert.equal(f.requests[1].payload.q, "weather");
  f.requests[1].respond({results:[]}); await after;
  f.node("#semantic-query").checked = false;
  f.node("#semantic-query").listeners.change();
  const local = f.run("runSearch()");
  assert.match(f.requests[2].url, /^\/api\/search\?/);
  f.requests[2].respond({results:[]}); await local;
});

test("Reopening Live ignores late history and undo targets from the previous dialog", async (t) => {
  const {node, run} = fixture();
  run(`
    let finishHistory, opening = 0;
    window.pywebview = {api: {live_review: async action => {
      if (action === "get_session_history") {
        if (opening === 1) return new Promise(resolve => { finishHistory = resolve; });
        return {reviews: []};
      }
      return {phase:"question", question:"Prompt " + ++opening, visit:"token" + opening, flag:0};
    }}};
    bindLive();
  `);
  t.after(() => node("#live-dialog").close());
  const old = node("#live-toggle").click();
  await new Promise(setImmediate);
  node("#live-dialog").close();
  await node("#live-toggle").click();
  run("finishHistory({reviews:[{review_id:'old', grade:3}]})");
  await old;
  assert.equal(node("#live-question").textContent, "Prompt 2");
  assert.equal(node("#live-history").textContent, "No grades yet.");
  assert.equal(node("#live-undo").disabled, true);
});

test("Live follows the displayed side, grades only that visit and clears stale content", async (t) => {
  const {node, run, requests} = fixture();
  run(`
    let liveCalls = [], liveSide = "question";
    window.pywebview = {api: {live_review: async (action, args) => {
      liveCalls.push([action, args]);
      if (action === "get_session_history") return {reviews: []};
      if (action === "show_answer") liveSide = "answer";
      if (action === "answer_card") return {error: "Stale review."};
      return {phase:liveSide, question:"Prompt", answer:liveSide === "answer" ? "Explanation" : "",
        visit:liveSide + "-token", deck:"Study", card_id:5, flag:0};
    }}};
    bindLive();
  `);
  t.after(() => node("#live-dialog").close());
  await node("#live-toggle").click();
  assert.equal(node("#live-question").textContent, "Prompt");
  assert.equal(node("#live-answer").hidden, true);
  assert.equal(node("#live-grades").hidden, true);
  await node("#live-flip").click();
  assert.equal(node("#live-answer").textContent, "Explanation");
  assert.equal(node("#live-grades").hidden, false);
  await node("#live-grades").listeners.click({target:{dataset:{grade:"3"}}});
  assert.deepEqual(JSON.parse(run("JSON.stringify(liveCalls.at(-1))")), ["answer_card", {visit:"answer-token",grade:3}]);
  assert.match(node("#live-status").textContent, /Stale review/);
  assert.equal(node("#live-answer").textContent, "");
  assert.equal(node("#live-actions").hidden, true);
  assert.equal(requests.length, 0);
});
