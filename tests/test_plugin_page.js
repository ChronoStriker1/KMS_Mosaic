const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const page = fs.readFileSync(
  path.join(root, "unraid-plugin/package-root/usr/local/emhttp/plugins/kms.mosaic/KMSMosaic.page"),
  "utf8",
);
const script = page.slice(page.indexOf("<script>") + "<script>".length, page.lastIndexOf("</script>"))
  .replace(/<\?php.*?\?>/gs, '"page-token"');

class FakeElement {
  constructor() {
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.children = [];
    this.listeners = {};
    this.options = [];
    this.classList = { toggle() {}, add() {}, remove() {} };
  }
  addEventListener(name, run) { this.listeners[name] = run; }
  appendChild(child) { this.children.push(child); }
  add(option) { this.options.push(option); }
}

function openPage(respond) {
  const elements = {};
  const requests = [];
  const window = { location: { origin: "http://tower" }, addEventListener() {} };
  window.window = window;
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    requests.push({ url: new URL(url, "http://tower"), method: init?.method || "GET", body: init?.body });
    return respond(new URL(url, "http://tower"));
  };
  const context = vm.createContext(Object.assign(window, {
    URL, URLSearchParams, Request, console: { error() {} }, setTimeout: () => 0,
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    document: {
      head: new FakeElement(),
      getElementById: (id) => (elements[id] ||= new FakeElement()),
      createElement: () => new FakeElement(),
      querySelectorAll: () => [],
      addEventListener() {},
    },
  }));
  vm.runInContext(script, context);
  return { window: context, elements, requests };
}

const json = (value, ok = true) => ({
  ok, headers: { get: () => "application/json" }, json: async () => value, text: async () => JSON.stringify(value),
});

(async () => {
  {
    const { window } = openPage(() => json({}));
    assert.equal(
      window.kmsFilterRawConfigText("--pane-count 2\n--pane-model unified\r\n--layout row\n"),
      "--pane-count 2\n--layout row\n",
    );
    const html = window.kmsRewriteBackendHtml([
      "/api/state", "/api/connectors", "/api/config", "/api/raw_config", "/api/webrtc-offer", "/api/webrtc-close",
      "/api/webrtc-keepalive", "/api/thumb.jpg?path=a.mp4", "/api/media?path=a.mp4",
    ].join("\n"));
    const actions = "/plugins/kms.mosaic/include/actions.php?action=";
    assert.deepEqual(html.split("\n"), [
      `${actions}backend_state`,
      `${actions}backend_connectors`,
      `${actions}backend_config`,
      `${actions}backend_raw_config`,
      `${actions}backend_webrtc_offer`,
      `${actions}backend_api&path=%2Fapi%2Fwebrtc-close&csrf_token=page-token`,
      `${actions}backend_api&path=%2Fapi%2Fwebrtc-keepalive&csrf_token=page-token`,
      `${actions}backend_thumb&path=a.mp4`,
      `${actions}backend_media&path=a.mp4`,
    ]);
  }

  {
    const { window, requests } = openPage(() => json({}));
    window.kmsInstallFetchShim();
    await window.fetch("/api/history/diff?id=5");
    await window.fetch("/api/scenes/apply", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: '{"id":"é&1"}',
    });
    await window.fetch("/other/page");
    const [read, write, other] = requests;
    assert.equal(read.url.pathname, "/plugins/kms.mosaic/include/actions.php");
    assert.deepEqual(Object.fromEntries(read.url.searchParams), {
      action: "backend_api", path: "/api/history/diff?id=5", csrf_token: "page-token",
    });
    assert.equal(write.method, "POST");
    assert.equal(write.url.searchParams.get("path"), "/api/scenes/apply");
    assert.deepEqual(Object.fromEntries(new URLSearchParams(write.body)), {
      payload: '{"id":"é&1"}', csrf_token: "page-token",
    });
    assert.equal(other.url.href, "http://tower/other/page");
  }

  {
    const { window, requests } = openPage(() => json({}));
    await window.kmsPost("status");
    await window.kmsPost("restart");
    assert.deepEqual(requests.map((request) => request.method), ["GET", "POST"]);
    assert.equal(requests[0].url.searchParams.get("action"), "status");
    assert.deepEqual(Object.fromEntries(new URLSearchParams(requests[1].body)), {
      action: "restart", csrf_token: "page-token",
    });
  }

  {
    const { window, elements } = openPage(() => json({}));
    let shown;
    let saved;
    window.fillForm = (state, configPath, rawConfig) => {
      shown = { connectors: elements.connector.options.map((option) => option.value), rawConfig };
    };
    window.saveState = async () => { saved = elements.rawConfig.value; };
    window.kmsInstallEmbeddedRuntimeWrappers();
    window.kmsInstallEmbeddedRuntimeWrappers();
    window.fillForm({ connector: "monitor:Panel" }, "/boot/kms.conf", "--pane-model unified\n--pane-count 2\n");
    assert.deepEqual(shown, { connectors: ["monitor:Panel"], rawConfig: "--pane-count 2\n" });
    window.fillForm({ connector: "monitor:Panel" }, "/boot/kms.conf", "");
    assert.deepEqual(shown.connectors, ["monitor:Panel"]);
    elements.rawConfig.value = "--pane-model unified\n--layout row\n";
    await window.saveState();
    assert.equal(saved, "--layout row\n");
  }

  {
    const answers = { backend_html: json("no", false) };
    const { window, elements, requests } = openPage((url) => answers[url.searchParams.get("action")] || json({}));
    window.kmsBindPluginSettingsAutosave();
    elements.kmsConfigPath.value = "/boot/typed-while-loading.conf";
    await assert.rejects(window.kmsEnsureEmbeddedLoaded());
    assert.equal(elements.kmsEditorStatusSlot.children[0].textContent, '"no"');
    assert.equal(elements.kmsStudioPlaceholder.textContent, '"no"');
    elements.kmsConfigPath.listeners.blur();
    await window.kmsMaybeAutoSavePluginSettings();
    const saves = requests.map((request) => new URLSearchParams(request.body)).filter((form) => form.get("action") === "save");
    assert.equal(saves.length, 1);
    assert.equal(saves[0].get("CONFIG_PATH"), "/boot/typed-while-loading.conf");
    elements.kmsConfigPath.listeners.blur();
    await window.kmsMaybeAutoSavePluginSettings();
    assert.equal(requests.filter((request) => request.body?.includes("action=save")).length, 1);
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
