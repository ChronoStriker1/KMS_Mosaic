const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const toolPath = path.join(root, "tools", "kms_mosaic_web.py");
const html = execFileSync("python3", [toolPath, "--print-html"], { encoding: "utf8" });

function extractFunction(source, name) {
  const start = source.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`Missing function ${name}`);
  const end = source.indexOf("\n    }\n", start);
  return source.slice(start, end + "\n    }\n".length);
}

function queueRenders(name, call) {
  const context = {
    renders: 0,
    selectedRole: 0,
    state: new Proxy({ pane_count: 2 }, { get: (target, key) => (key in target ? target[key] : (target[key] = [])) }),
    renderStudioBoard() {},
    renderPlaylistEditor() { context.renders += 1; },
    renderStudioInspector() { context.renderPlaylistEditor(); },
    applyPreviewGeometry() {},
    setStatus() {},
    ensurePaneCommands() {},
    ensureSplitTreeModel: () => ({}),
    syncSplitTreeState() {},
    captureStudioHistorySnapshot: () => "before",
    commitStudioHistory() {},
    splitTreeRemapRoles() {},
    splitTreeReplaceLeaf: () => true,
    splitTreeCollapseRole: () => true,
    selectRole() {},
    computeStudioRects: () => [{ x: 0, y: 0, w: 50, h: 100 }, { x: 50, y: 0, w: 50, h: 100 }],
    transformStudioPaneRect: (rect) => rect,
    queueEditorContext: () => ({ editable: true, paths: [], apply() {} }),
    document: { getElementById: () => null },
  };
  vm.runInNewContext(`${extractFunction(html, name)}\n${call}`, context);
  return context.renders;
}

assert.equal(queueRenders("rotatePanels", 'rotatePanels("cw")'), 1);
assert.equal(queueRenders("addQueueItem", "addQueueItem()"), 1);
assert.equal(queueRenders("splitSelectedRole", 'splitSelectedRole("col")'), 1);
assert.equal(queueRenders("removeSelectedPane", "removeSelectedPane()"), 1);
assert.equal(queueRenders("applyPaneTemplate", 'applyPaneTemplate({ name: "t", pane: {} })'), 1);

const fieldBinding = html.match(/\[\n      "mode","connector",[\s\S]*?\n    \}\);\n/)[0];
const events = [];
vm.runInNewContext(fieldBinding, {
  document: { getElementById: (id) => (id === "flagSmooth" ? { addEventListener: (type) => events.push(type) } : null) },
  syncFormToState() {},
});
assert.deepEqual(events, ["input"]);
