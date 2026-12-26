const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const providers = {
  openrouter: {label: 'OpenRouter', prefix: 'sk-or-', keys_url: 'https://openrouter.ai/settings/keys'},
};
async function fixture(savedKeys = {openrouter: true}) {
  const elements = {}, requests = [];
  function element(id) {
    return elements[id] ||= {
      value: '', textContent: '', type: 'password', disabled: false, hidden: false,
      listeners: {}, children: [],
      addEventListener(event, handler) { this.listeners[event] = handler; },
      setAttribute(name, value) { this[name] = value; },
      appendChild(child) { this.children.push(child); },
      replaceChildren() { this.children = []; },
      focus() { this.focused = true; },
    };
  }
  const state = {status: 'ready', config: {provider: 'openrouter', deck_path: '/fixture/collection.anki2', deck_name: 'Study'},
    providers, saved_keys: savedKeys, profiles: []};
  let testReply = async () => ({ok: true});
  const context = vm.createContext({
    document: {getElementById: element, querySelector: () => ({content: 'token'}), createElement: () => element(Symbol())},
    window: {location: {pathname: '/setup', replace() {}}, addEventListener() {}},
    setTimeout() {},
    async fetch(url, options) {
      const body = options.body && JSON.parse(options.body);
      requests.push({url, body});
      const data = url.endsWith('/state') ? state : url.endsWith('/decks') ? {path: '/fixture/collection.anki2', decks: ['Study']} :
        url.endsWith('/test-key') ? await testReply() : {ok: true};
      return {ok: true, json: async () => data};
    },
  });
  vm.runInContext(fs.readFileSync('ankiagent/static/setup.js', 'utf8'), context);
  await new Promise(setImmediate);
  return {element, requests, state, window: context.window, context, setTestReply(fn) {testReply = fn;},
    submit() {return element('setup-form').listeners.submit({preventDefault() {}});}};
}

test('Setup goes straight to ordinary Tutor unless the user requests Ambient setup', async () => {
  for (const optIn of [false, true]) {
    const f = await fixture({groq:false,openrouter:false});
    const destinations = [];
    f.window.location.replace = url => destinations.push(url);
    f.window.location.pathname = "/";
    f.element("openrouter-key").value = "sk-or-fixture";
    assert(!f.element("setup-ambient").checked);
    if (optIn) f.element("setup-ambient").checked = true;
    f.state.status = "indexing";
    let poll;
    f.context.setTimeout = fn => {poll = fn;};
    await f.submit();
    assert.equal(f.element("setup-form").hidden, true);
    assert.deepEqual(destinations, []);
    f.state.status = "ready";
    await poll();
    assert.deepEqual(destinations, [optIn ? "/?mode=tutor&settings=ambient" : "/?mode=tutor"]);
    assert.equal(f.requests.some(r => r.url.includes("ambient")), false);
    assert.equal(f.requests.some(r => r.body && JSON.stringify(r.body).includes("ambient")), false);
  }
});

test("Refreshing profiles clears stale deck selections if the profile disappears", async () => {
  const f = await fixture();
  f.state.config.deck_path = "";
  await f.element("refresh-profiles").listeners.click();
  assert.equal(f.element("deck").disabled, true);
  assert.match(f.element("profile-help").textContent, /sync/);
  await f.submit();
  assert.equal(f.requests.some(r => r.url.endsWith('/save')), false);
});

test('only an OpenRouter key permits setup', async () => {
  const saved = await fixture({openrouter:true});
  await saved.submit();
  assert(saved.requests.some(r => r.url.endsWith('/save')));
  const f = await fixture({groq:true,openrouter:false});
  await f.submit();
  assert.match(f.element('status').textContent, /OpenRouter API key/);
  assert.equal(f.requests.some(r => r.url.endsWith('/save')), false);
});

test('previewing semantic search with Ambient requests no embeddings in setup', async () => {
  const f = await fixture({openrouter:false});
  f.element('openrouter-key').value = 'sk-or-fixture';
  await f.element('openrouter-test').listeners.click();
  const tested = f.requests.filter(r => r.url.endsWith('/test-key')).map(r => r.body);
  assert.deepEqual(tested, [{key:'sk-or-fixture',provider:'openrouter'}]);
  assert.match(f.element('openrouter-status').textContent, /accepted by OpenRouter/);
  f.element('setup-semantic').checked = true;
  f.element('setup-ambient').checked = true;
  let dest;
  f.window.location.replace = url => {dest = url;};
  await f.submit();
  assert.equal(dest, "/?mode=tutor&settings=ambient&semantic=preview");
  assert(!f.requests.some(r => r.url.includes("semantic")));
  const saved = f.requests.find(r => r.url.endsWith('/save')).body;
  assert.deepEqual(saved.keys, {openrouter:'sk-or-fixture'});
  assert.equal(saved.path, '/fixture/collection.anki2');
  assert.equal(f.element('openrouter-key').value, '');
});

test('editing a key while its test is pending clears stale success', async () => {
  const f = await fixture();
  let complete;
  f.setTestReply(() => new Promise(resolve => {complete = resolve;}));
  const pending = f.element('openrouter-test').listeners.click();
  f.element('openrouter-key').value = 'sk-or-new';
  f.element('openrouter-key').listeners.input();
  complete({ok:true});
  await pending;
  assert.equal(f.element('openrouter-status').textContent, '');
  assert.equal(f.element('openrouter-test').disabled, false);
});

test('saved keys stay hidden and can be retained without reentry', async () => {
  const f = await fixture({groq:true,openrouter:true});
  for (const p of ['openrouter']) {
    assert.match(f.element(`${p}-key`).placeholder, /Key saved/);
    assert.equal(f.element(`${p}-key`).value, '');
    await f.element(`${p}-test`).listeners.click();
  }
  await f.submit();
  assert.deepEqual(f.requests.find(r => r.url.endsWith('/save')).body.keys, {openrouter:''});
});
