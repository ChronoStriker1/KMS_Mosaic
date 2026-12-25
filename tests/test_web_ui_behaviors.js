const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const toolPath = path.join(root, "tools", "kms_mosaic_web.py");
const html = execFileSync("python3", [toolPath, "--print-html"], { encoding: "utf8" });

function extractFunction(source, name) {
  let start = source.indexOf(`async function ${name}(`);
  if (start < 0) start = source.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`Missing function ${name}`);
  const end = source.indexOf("\n    }\n", start);
  return source.slice(start, end + "\n    }\n".length);
}

{
  const src = [
    extractFunction(html, "parseMpvOptionGroups"),
    extractFunction(html, "buildMpvOptsFromParts"),
    extractFunction(html, "syncInspectorPaneMpvOpts"),
  ].join("\n");
  const fields = {
    inspectorPanePanscan: { value: "0.25" },
    inspectorPaneShaders: { value: "" },
    inspectorPaneMpvOpts: { value: "profile=fast" },
    inspectorPaneWatchdog: { value: "0" },
    inspectorPaneHwdec: { value: "" },
    inspectorPaneScale: { value: "" },
    inspectorPaneDeband: { value: "" },
    inspectorPaneInterpolation: { value: "" },
    inspectorPaneVideoSync: { value: "" },
    inspectorPaneSyncGroup: { value: "" },
  };
  const ctx = {
    state: {
      pane_mpv_opts: [["vid=no", "profile=fast"]],
      pane_panscan: [""],
      pane_watchdogs: [0],
      pane_sync_groups: [""],
    },
    document: { getElementById: (id) => fields[id] || null },
  };
  vm.runInNewContext(`${src}\nsyncInspectorPaneMpvOpts(0);`, ctx);
  assert.ok(ctx.state.pane_mpv_opts[0].includes("vid=no"), `vid=no was dropped: ${JSON.stringify(ctx.state.pane_mpv_opts[0])}`);
}

{
  const src = extractFunction(html, "removeSelectedPane");
  const selects = [];
  const ctx = {
    selectedRole: 0,
    state: {
      pane_count: 4,
      fullscreen_pane: 2,
      osd_pane: 0,
      focus_pane: 3,
      pane_commands: ["a", "b", "c", "d"],
      pane_types: ["terminal", "terminal", "terminal", "terminal"],
      pane_type_raw: ["", "", "", ""],
      pane_type_settings: [{}, {}, {}, {}],
      pane_playlists: ["", "", "", ""],
      pane_playlist_extended: ["", "", "", ""],
      pane_playlist_fifos: ["", "", "", ""],
      pane_mpv_outs: ["", "", "", ""],
      pane_video_rotate: ["", "", "", ""],
      pane_panscan: ["", "", "", ""],
      pane_watchdogs: [0, 0, 0, 0],
      pane_sync_groups: ["", "", "", ""],
      pane_video_paths: [[], [], [], []],
      pane_mpv_opts: [[], [], [], []],
    },
    captureStudioHistorySnapshot: () => "snap",
    ensureSplitTreeModel: () => ({}),
    splitTreeCollapseRole: () => true,
    splitTreeReplaceLeaf: () => true,
    ensurePaneCommands() {},
    syncSplitTreeState() {},
    commitStudioHistory() {},
    selectRole() {},
    renderStudioBoard() {},
    renderStudioInspector() {},
    fillPaneSelect: (id, val) => selects.push([id, val]),
    document: { getElementById: () => null },
  };
  vm.runInNewContext(`${src}\nremoveSelectedPane();`, ctx);
  assert.equal(ctx.state.fullscreen_pane, 1);
  assert.equal(ctx.state.osd_pane, -1);
  assert.equal(ctx.state.focus_pane, 2);
  assert.deepEqual(selects, [["fullscreenPane", 1], ["osdPane", -1]]);
}

{
  const src = extractFunction(html, "setRemoteVisibility");
  const calls = [];
  const ctx = {
    remoteState: { pane_count: 2, pane_commands: ["stale-cmd", "b"], visibility_mode: "neither" },
    sceneCatalog: { scenes: [] },
    renderRemoteControls() {},
    setRemoteStatus() {},
    fetch: async (url, init) => {
      calls.push({ url, method: init?.method || "GET", body: init?.body });
      if (url === "/api/state") {
        return {
          ok: true,
          json: async () => ({ state: { pane_count: 2, pane_commands: ["fresh-cmd", "b"], visibility_mode: "neither" } }),
        };
      }
      const parsed = JSON.parse(init.body);
      return { ok: true, json: async () => ({ state: parsed.state }) };
    },
  };
  vm.runInNewContext(`${src}\nvar p = setRemoteVisibility("no-terminal");`, ctx);
  ctx.p.then(() => {
    assert.equal(calls[0].url, "/api/state");
    const posted = JSON.parse(calls[1].body).state;
    assert.equal(posted.pane_commands[0], "fresh-cmd");
    assert.equal(posted.visibility_mode, "no-terminal");
  }).catch((err) => {
    console.error(err);
    process.exit(1);
  });
}

{
  const hasChain = html.includes("function chainTreeForRoles(");
  assert.ok(hasChain, "presetTreeFromState should build pure row/col chains for stack/row");
  const resizeCtxSrc = extractFunction(html, "splitTreeResizeContext");
  assert.ok(!resizeCtxSrc.includes("ensureSplitTreeModel()"), "splitTreeResizeContext must not mutate state.split_tree");
}

{
  const updateSrc = extractFunction(html, "updateQueueGroup");
  assert.ok(!updateSrc.includes("renderPlaylistEditor()"), "updateQueueGroup should not destroy focused inputs on input events");
  const inspectorSrc = extractFunction(html, "renderStudioInspector");
  assert.ok(inspectorSrc.includes('selectedPaneQueueField()'), "renderStudioInspector must bind #videoList input listener");
  assert.ok(html.includes('media.pause()') || html.includes('video.pause()') && html.includes('removeAttribute("src")'), "mouseleave must pause and unload hover preview video");
}

{
  const harness = fs.readFileSync(path.join(root, "tests", "integration.test.html"), "utf8");
  const updateSummarySrc = extractFunction(harness, "updateSummary");
  const counts = {};
  const ctx = {
    testResults: {
      a: { status: "pass" },
      b: { status: "skip" },
      c: { status: "warn" },
      d: { status: "fail" },
    },
    document: {
      getElementById: (id) => ({ set textContent(v) { counts[id] = v; } }),
    },
  };
  vm.runInNewContext(`${updateSummarySrc}\nupdateSummary();`, ctx);
  assert.equal(counts["total-tests"], 4);
  assert.equal(counts["passed-count"], 1);
  assert.equal(counts["failed-count"], 1);

  assert.ok(harness.includes("String(noVideoLayout.visibleRoles[0]) === '1'"));
  assert.ok(harness.includes("noTerminalLayout.visibleRoles.join(',') === '0,2'"));
  assert.ok(harness.includes("!btn.closest('.test-suite')"));
  assert.ok(harness.includes("if (suiteRunning) return;"));
}

console.log("web ui behaviors ok");
