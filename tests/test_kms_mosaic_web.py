import asyncio
import http.client
import pathlib
import sys
import tempfile
import textwrap
import threading
import time
import re
import inspect
import shlex
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import kms_mosaic_web  # noqa: E402
from config_cases import random_configs, smallest_failure  # noqa: E402


REMOTE_VIDEO_URL = (
    "https://hydrus.example.invalid/get_files/file"
    "?file_id=123456"
    "&Hydrus-Client-API-Access-Key=example-hydrus-access-key"
    "&download=false"
)


class KmsMosaicWebConfigTests(unittest.TestCase):
    def test_connector_option_round_trips_through_config_state(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["connector"] = "HDMI-A-2"

        text = kms_mosaic_web.serialize_config(state)
        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertIn("--connector HDMI-A-2", text)
        self.assertEqual(parsed["connector"], "HDMI-A-2")

    def test_terminal_font_round_trips_through_config_state(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["font"] = "/usr/local/share/kms_mosaic/fonts/Tiny5Mono.bdf"

        text = kms_mosaic_web.serialize_config(state)
        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertIn("--font /usr/local/share/kms_mosaic/fonts/Tiny5Mono.bdf", text)
        self.assertEqual(parsed["font"], "/usr/local/share/kms_mosaic/fonts/Tiny5Mono.bdf")
        self.assertNotIn("--font ", kms_mosaic_web.serialize_config(kms_mosaic_web.empty_state()))

    def test_parse_connector_listing_extracts_connected_outputs(self) -> None:
        listing = textwrap.dedent(
            """
            Using DRM atomic modesetting (plane 58).
            Connectors:
              93: HDMI-A-1 (connected) modes:11 monitor="ingnok" [use --mode WxH@Hz]
                  1920x1080@60
              102: HDMI-A-2 (connected) modes:32 [use --mode WxH@Hz]
                  1920x1080@60 (preferred)
              108: DP-1 (disconnected) modes:0
            """
        ).strip()

        parsed = kms_mosaic_web.parse_connector_listing(listing)

        self.assertEqual(
            parsed,
            [
                {"id": "93", "name": "HDMI-A-1", "connected": True, "monitor": "ingnok"},
                {"id": "102", "name": "HDMI-A-2", "connected": True, "monitor": ""},
            ],
        )

    def test_parse_connector_listing_keeps_spaces_in_monitor_names(self) -> None:
        parsed = kms_mosaic_web.parse_connector_listing(
            '  110: DP-1 (connected) modes:20 monitor="DELL U2720Q" [use --mode WxH@Hz]'
        )

        self.assertEqual(parsed, [{"id": "110", "name": "DP-1", "connected": True, "monitor": "DELL U2720Q"}])

    def test_monitor_selector_round_trips_through_config_state(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["connector"] = "monitor:DELL U2720Q"

        text = kms_mosaic_web.serialize_config(state)
        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertIn("--connector 'monitor:DELL U2720Q'", text)
        self.assertEqual(parsed["connector"], "monitor:DELL U2720Q")

    def test_saving_any_settings_in_the_editor_changes_nothing(self) -> None:
        left_out = {"--loop", "--loop-file", "--loop-playlist", "--no-video", "--no-panes", "--video-frac", "--pane-count"}

        def load(text: str) -> dict:
            state = kms_mosaic_web.parse_config_text(text)
            for index, kind in enumerate(state["pane_types"]):
                if kind == "mpv":
                    state["pane_commands"][index] = ""
            return state

        def changed(config) -> bool:
            state = load("\n".join(shlex.join(option) for option in config) + "\n")
            return load(kms_mosaic_web.build_config_text(state)) != state

        configs = [
            [("--pane-count", "5")] + [
                option for option in config
                if option[0] not in left_out and all(value and value == value.strip() for value in option)
            ]
            for config in random_configs(seed=20261230, count=1500)
        ]
        failures = [config for config in configs if changed(config)]
        if failures:
            self.fail(f"{len(failures)} configs changed when saved, for example: {smallest_failure(failures[0], changed)}")

    def test_unified_config_with_legacy_comment_keys_does_not_reenter_legacy_mode(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 2
            --pane-media 1
            --pane-video 1 /media/main.mp4
            --pane 2 htop
            --split-tree 'col:50(0,1)'
            --roles 10
            # kms_mosaic_web_state {"selected_role":1,"focused_role":0,"fullscreen_role":1}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_types"][:2], ["mpv", "terminal"])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["pane_commands"][1], "htop")
        self.assertEqual(parsed["split_tree"], "col:50(0,1)")
        self.assertEqual(parsed["roles"], "10")
        self.assertEqual(parsed["focus_pane"], 0)
        self.assertEqual(parsed["fullscreen_pane"], 1)
        self.assertEqual(parsed["selected_pane"], 1)

    def test_role_zero_ui_paths_use_unified_pane_zero_fields(self) -> None:
        html = kms_mosaic_web.HTML

        queue_ctx = re.search(
            r"function queueEditorContext\(\) \{.*?\n    function isRemoteMediaUrl",
            html,
            re.S,
        )
        self.assertIsNotNone(queue_ctx)
        queue_ctx_text = queue_ctx.group(0)
        self.assertIn("const paneIndex = selectedRole;", queue_ctx_text)
        self.assertIn("state.pane_mpv_opts?.[paneIndex]", queue_ctx_text)
        self.assertIn("state.pane_video_paths?.[paneIndex]", queue_ctx_text)
        self.assertNotIn("const paneIndex = selectedRole - 1;", queue_ctx_text)
        self.assertNotIn("if (selectedRole === 0)", queue_ctx_text)
        self.assertNotIn("state.video_paths = paths.slice()", queue_ctx_text)

        sync_pane = re.search(
            r"function syncInspectorPaneMpvOpts\(paneIndex\) \{.*?\n    function roleType",
            html,
            re.S,
        )
        self.assertIsNotNone(sync_pane)
        sync_pane_text = sync_pane.group(0)
        self.assertIn("state.pane_mpv_opts[paneIndex] = buildMpvOptsFromParts", sync_pane_text)
        self.assertIn("state.pane_panscan[paneIndex] = panscanEl.value", sync_pane_text)
        self.assertNotIn("state.mpv_opts =", sync_pane_text)
        self.assertNotIn("state.panscan =", sync_pane_text)

        inspector = re.search(
            r"function renderStudioInspector\(\) \{.*?\n    function renderPlaylistEditor",
            html,
            re.S,
        )
        self.assertIsNotNone(inspector)
        inspector_text = inspector.group(0)
        self.assertIn("const paneIndex = selectedRole;", inspector_text)
        self.assertIn("const paneType = state.pane_types?.[paneIndex] || \"terminal\";", inspector_text)
        self.assertIn("parseMpvOptionGroups(state.pane_mpv_opts?.[paneIndex] || [])", inspector_text)
        self.assertIn("String(state.pane_panscan?.[paneIndex] || \"\")", inspector_text)
        self.assertIn("const paneIndex = selectedRole;", inspector_text)
        self.assertNotIn("if (selectedRole === 0)", inspector_text)
        self.assertNotIn("parseMpvOptionGroups(state.mpv_opts || [])", inspector_text)
        self.assertNotIn("String(state.panscan || \"\")", inspector_text)
        self.assertIn("<label>Pane Type", inspector_text)

        fill_form = re.search(
            r"function fillForm\(nextState, configPath, nextRawConfig\) \{.*?\n    async function loadState",
            html,
            re.S,
        )
        self.assertIsNotNone(fill_form)
        fill_form_text = fill_form.group(0)
        self.assertIn("const queueCtx = queueEditorContext();", fill_form_text)
        self.assertIn("queueField.value = (queueCtx?.paths || []).join(\"\\n\");", fill_form_text)
        self.assertNotIn("queueField.value = (state.video_paths || []).join(\"\\n\")", fill_form_text)

        role_name = re.search(
            r"function roleName\(role\) \{.*?\n    function visibilityModeForState",
            html,
            re.S,
        )
        self.assertIsNotNone(role_name)
        role_name_text = role_name.group(0)
        self.assertNotIn('return "Pane C";', role_name_text)
        self.assertIn('return `Pane ${String.fromCharCode(65 + role)}`;', role_name_text)

    def test_browser_role_helpers_use_unified_pane_indexing(self) -> None:
        html = kms_mosaic_web.HTML

        visibility = re.search(
            r"function visibilityModeHidesRole\(nextState, role\) \{.*?\n    function buildStudioSlots",
            html,
            re.S,
        )
        self.assertIsNotNone(visibility)
        visibility_text = visibility.group(0)
        self.assertIn("const paneType = nextState?.pane_types?.[role] || \"terminal\";", visibility_text)
        self.assertIn("for (let role = 0; role < paneCount; role += 1)", visibility_text)
        self.assertNotIn("const roleCount = 1 + paneCount;", visibility_text)
        self.assertNotIn("role === 0 ? \"mpv\" : (nextState?.pane_types?.[role - 1] || \"terminal\")", visibility_text)

        role_helpers = re.search(
            r"function roleType\(role\) \{.*?\n    function selectedPaneQueueField",
            html,
            re.S,
        )
        self.assertIsNotNone(role_helpers)
        role_helpers_text = role_helpers.group(0)
        self.assertIn("return state?.pane_types?.[role] === \"mpv\" ? \"video\" : \"terminal\";", role_helpers_text)
        self.assertNotIn("state?.pane_types?.[role - 1]", role_helpers_text)

        selected_pane = re.search(
            r"function selectedPaneType\(\) \{.*?\n    function selectRole",
            html,
            re.S,
        )
        self.assertIsNotNone(selected_pane)
        selected_pane_text = selected_pane.group(0)
        self.assertIn("return state.pane_types?.[selectedRole] || \"terminal\";", selected_pane_text)
        self.assertNotIn("selectedRole === 0", selected_pane_text)
        self.assertNotIn("selectedRole - 1", selected_pane_text)

        roles_layout = re.search(
            r"function parseRolesString\(nextState\) \{.*?\n    function tileRects",
            html,
            re.S,
        )
        self.assertIsNotNone(roles_layout)
        roles_layout_text = roles_layout.group(0)
        self.assertIn("const roleCount = Math.max(1, Number(nextState.pane_count || 2));", roles_layout_text)
        self.assertNotIn("const roleCount = 1 + Math.max(1, Number(nextState.pane_count || 2));", roles_layout_text)

        layout_state = re.search(
            r"function visibilityLayoutForState\(nextState = state\) \{.*?\n    function parseMpvOptionGroups",
            html,
            re.S,
        )
        self.assertIsNotNone(layout_state)
        layout_state_text = layout_state.group(0)
        self.assertIn("const roleCount = Math.max(1, Number(nextState?.pane_count || 2));", layout_state_text)
        self.assertNotIn("const roleCount = 1 + Math.max(1, Number(nextState?.pane_count || 2));", layout_state_text)

        preset_tree = re.search(
            r"function presetTreeFromState\(nextState\) \{.*?\n    function ensureSplitTreeModel",
            html,
            re.S,
        )
        self.assertIsNotNone(preset_tree)
        preset_tree_text = preset_tree.group(0)
        self.assertIn("const roles = orderedRolesFromState(nextState);", preset_tree_text)
        self.assertIn("const [primaryRole, ...secondaryRoles] = roles;", preset_tree_text)
        self.assertNotIn("const roles = Array.from({ length: paneCount + 1 }, (_, i) => i);", preset_tree_text)

        board = re.search(
            r"function renderStudioBoard\(\) \{.*?\n    function playlistHoverOverlayBounds",
            html,
            re.S,
        )
        self.assertIsNotNone(board)
        board_text = board.group(0)
        self.assertIn("const paneType = state.pane_types?.[role] || \"terminal\";", board_text)
        self.assertNotIn("role === 0 ? \"mpv\" : (state.pane_types?.[role - 1] || \"terminal\")", board_text)

    def test_split_and_restore_helpers_use_zero_based_role_bounds(self) -> None:
        html = kms_mosaic_web.HTML

        restore_selected = re.search(
            r"function restoreSelectedRole\(nextState, snapshot\) \{.*?\n    function ensureSelectedRole",
            html,
            re.S,
        )
        self.assertIsNotNone(restore_selected)
        restore_text = restore_selected.group(0)
        self.assertIn("for (let role = 0; role < Number(nextState.pane_count || 0); role += 1)", restore_text)
        self.assertIn("snapshot.role >= 0", restore_text)
        self.assertNotIn("for (let role = 1; role <= Number(nextState.pane_count || 0); role += 1)", restore_text)
        self.assertNotIn("snapshot.role > 0", restore_text)

        ensure_selected = re.search(
            r"function ensureSelectedRole\(\) \{.*?\n    function selectedPaneType",
            html,
            re.S,
        )
        self.assertIsNotNone(ensure_selected)
        ensure_text = ensure_selected.group(0)
        self.assertIn("const maxRole = Math.max(-1, Number(state?.pane_count || 0) - 1);", ensure_text)
        self.assertNotIn("const maxRole = Math.max(0, Number(state?.pane_count || 0));", ensure_text)

        split_remove = re.search(
            r"function splitSelectedRole\(kind\) \{.*?\n    function waitForIceGatheringComplete",
            html,
            re.S,
        )
        self.assertIsNotNone(split_remove)
        split_remove_text = split_remove.group(0)
        self.assertIn("const newRole = Number(state.pane_count || 0);", split_remove_text)
        self.assertIn("state.pane_count = newRole + 1;", split_remove_text)
        self.assertIn("if (!state || selectedRole < 0 || Number(state.pane_count || 0) === 1) return false;", split_remove_text)
        self.assertIn("const paneIndex = selectedRole;", split_remove_text)
        self.assertIn("for (let i = role + 1; i < state.pane_count; i += 1)", split_remove_text)
        self.assertNotIn("const newRole = Number(state.pane_count || 0) + 1;", split_remove_text)
        self.assertNotIn("Number(state.pane_count || 0) <= 1", split_remove_text)
        self.assertNotIn("if (!state || selectedRole <= 0) return false;", split_remove_text)
        self.assertNotIn("const paneIndex = selectedRole - 1;", split_remove_text)
        self.assertNotIn("for (let i = role + 1; i <= state.pane_count; i += 1)", split_remove_text)
        self.assertNotIn("pendingNewPaneIndexes", split_remove_text)

        layout_actions = re.search(
            r"function selectedPaneLayoutActionsMarkup\(role\) \{.*?\n    function bindSelectedPaneLayoutActions",
            html,
            re.S,
        )
        self.assertIsNotNone(layout_actions)
        layout_actions_text = layout_actions.group(0)
        self.assertIn("const canRemove = Number(state?.pane_count || 0) > 1;", layout_actions_text)
        self.assertIn('${canRemove ? \'<button type=\"button\" class=\"secondary studio-remove-btn\" data-selected-pane-remove=\"true\">Remove Pane</button>\' : ""}', layout_actions_text)
        self.assertNotIn("role > 0", layout_actions_text)

    def test_unified_browser_helpers_use_pane_scoped_identity_rotation_and_tree_validation(self) -> None:
        html = kms_mosaic_web.HTML

        ensure_panes = re.search(
            r"function ensurePaneCommands\(nextState\) \{.*?\n    function skipTreeWs",
            html,
            re.S,
        )
        self.assertIsNotNone(ensure_panes)
        ensure_panes_text = ensure_panes.group(0)
        self.assertIn("nextState.pane_type_raw = Array.isArray(nextState.pane_type_raw) ? nextState.pane_type_raw.slice(0, count) : [];", ensure_panes_text)
        self.assertIn("nextState.pane_type_settings = Array.isArray(nextState.pane_type_settings)", ensure_panes_text)
        self.assertIn("nextState.pane_mpv_outs = Array.isArray(nextState.pane_mpv_outs) ? nextState.pane_mpv_outs.slice(0, count) : [];", ensure_panes_text)
        self.assertIn("nextState.pane_video_rotate = Array.isArray(nextState.pane_video_rotate) ? nextState.pane_video_rotate.slice(0, count) : [];", ensure_panes_text)
        self.assertIn("nextState.pane_panscan = Array.isArray(nextState.pane_panscan) ? nextState.pane_panscan.slice(0, count) : [];", ensure_panes_text)
        self.assertIn("while (nextState.pane_type_raw.length < count) nextState.pane_type_raw.push(\"\");", ensure_panes_text)
        self.assertIn("while (nextState.pane_type_settings.length < count) nextState.pane_type_settings.push({});", ensure_panes_text)
        self.assertIn("while (nextState.pane_mpv_outs.length < count) nextState.pane_mpv_outs.push(\"\");", ensure_panes_text)
        self.assertIn("while (nextState.pane_video_rotate.length < count) nextState.pane_video_rotate.push(\"\");", ensure_panes_text)
        self.assertIn("while (nextState.pane_panscan.length < count) nextState.pane_panscan.push(\"\");", ensure_panes_text)

        split_remove = re.search(
            r"function splitSelectedRole\(kind\) \{.*?\n    function waitForIceGatheringComplete",
            html,
            re.S,
        )
        self.assertIsNotNone(split_remove)
        split_remove_text = split_remove.group(0)
        self.assertIn("state.pane_type_raw.splice(paneIndex, 1);", split_remove_text)
        self.assertIn("state.pane_type_settings.splice(paneIndex, 1);", split_remove_text)
        self.assertIn("state.pane_mpv_outs.splice(paneIndex, 1);", split_remove_text)
        self.assertIn("state.pane_video_rotate.splice(paneIndex, 1);", split_remove_text)
        self.assertIn("state.pane_panscan.splice(paneIndex, 1);", split_remove_text)

        identity = re.search(
            r"function paneIdentityForRole\(nextState, role\) \{.*?\n    function paneIdentityEquals",
            html,
            re.S,
        )
        self.assertIsNotNone(identity)
        identity_text = identity.group(0)
        self.assertIn("const paneIndex = role;", identity_text)
        self.assertNotIn("if (role === 0)", identity_text)
        self.assertNotIn("const paneIndex = role - 1;", identity_text)
        self.assertNotIn("kind: \"main\"", identity_text)

        rotation = re.search(
            r"function configuredVideoRotationDegrees\(role = .*?\) \{.*?\n    function effectivePlaylistThumbRotationDegrees",
            html,
            re.S,
        )
        self.assertIsNotNone(rotation)
        rotation_text = rotation.group(0)
        self.assertIn("defaultMediaPaneRole()", rotation_text)
        self.assertIn("const resolvedRole = Number.isFinite(Number(role))", rotation_text)
        self.assertIn("const rawValue = state?.pane_video_rotate?.[Number(resolvedRole)] || \"0\";", rotation_text)
        self.assertIn("if (resolvedRole < 0) return 0;", rotation_text)
        self.assertNotIn("state?.video_rotate || \"0\"", rotation_text)
        self.assertNotIn("Number(role) > 0", rotation_text)
        self.assertNotIn("const paneIndex = Number(role) - 1;", rotation_text)

        sync_form = re.search(
            r"function syncFormToState\(\) \{.*?\n    function fillForm",
            html,
            re.S,
        )
        self.assertIsNotNone(sync_form)
        sync_form_text = sync_form.group(0)
        self.assertIn("const normalizedTreeRoles = Array.from(new Set(treeRoles.map((role) => Number(role)).filter(Number.isFinite))).sort((a, b) => a - b);", sync_form_text)
        self.assertIn("normalizedTreeRoles.length !== state.pane_count || normalizedTreeRoles.some((role, index) => role !== index)", sync_form_text)
        self.assertNotIn("treeRoles.length !== state.pane_count + 1 || Math.max(...treeRoles) !== state.pane_count", sync_form_text)

    def test_parse_legacy_config_converts_global_media_slot_into_pane_zero(self) -> None:
        text = textwrap.dedent(
            """
            --layout 2x1
            --pane-count 3
            --split-tree 'col:60(0,row:50(1,col:50(2,3)))'
            --roles CDBA
            --video /media/main.mp4
            --mpv-opt audio=no
            --panscan 1.25
            --pane-a htop
            --pane-b 'tail -f /tmp/app.log'
            --pane-media 3
            --pane-video 3 /media/pane3.mp4
            --pane-mpv-opt 3 mute=yes
            # kms_mosaic_web_state {"selected_role":3,"focused_role":0,"fullscreen_role":2}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 4)
        self.assertEqual(parsed["pane_types"][:4], ["mpv", "terminal", "terminal", "mpv"])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["pane_mpv_opts"][0], ["audio=no"])
        self.assertEqual(parsed["pane_panscan"][0], "1.25")
        self.assertEqual(parsed["pane_commands"][1], "htop")
        self.assertEqual(parsed["pane_commands"][2], "tail -f /tmp/app.log")
        self.assertEqual(parsed["pane_video_paths"][3], ["/media/pane3.mp4"])
        self.assertEqual(parsed["pane_mpv_opts"][3], ["mute=yes"])
        self.assertEqual(parsed["split_tree"], "col:60(0,row:50(1,col:50(2,3)))")
        self.assertEqual(parsed["roles"], "0321")
        self.assertEqual(parsed["focus_pane"], 0)
        self.assertEqual(parsed["fullscreen_pane"], 2)
        self.assertEqual(parsed["selected_pane"], 3)
        self.assertEqual(parsed["video_paths"], [])
        self.assertEqual(parsed["mpv_opts"], [])
        self.assertEqual(parsed["panscan"], "")

    def test_remote_pane_video_url_survives_config_round_trip(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["pane_count"] = 1
        state["pane_types"] = ["mpv"]
        state["pane_commands"] = [""]
        state["pane_video_paths"] = [[REMOTE_VIDEO_URL]]

        text = kms_mosaic_web.serialize_config(state)
        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_video_paths"][0], [REMOTE_VIDEO_URL])

    def test_legacy_config_round_trips_through_unified_save_path(self) -> None:
        legacy_text = textwrap.dedent(
            """
            --layout 2x1
            --pane-count 3
            --split-tree 'col:60(0,row:50(1,col:50(2,3)))'
            --roles CDBA
            --video /media/main.mp4
            --playlist /playlists/main.m3u
            --mpv-out drm
            --video-rotate 90
            --mpv-opt audio=no
            --panscan 1.25
            --pane-a htop
            --pane-b 'tail -f /tmp/app.log'
            --pane-media 3
            --pane-video 3 /media/pane3.mp4
            --pane-mpv-opt 3 mute=yes
            # kms_mosaic_web_state {"selected_role":3,"focused_role":0,"fullscreen_role":2}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(legacy_text)
        saved_text = kms_mosaic_web.build_config_text(parsed)
        reparsed = kms_mosaic_web.parse_config_text(saved_text)

        self.assertNotIn("--pane-model unified", saved_text)
        self.assertIn("--pane-media 1", saved_text)
        self.assertIn("--pane-video 1 /media/main.mp4", saved_text)
        self.assertIn("--pane-playlist 1 /playlists/main.m3u", saved_text)
        self.assertIn("--pane-mpv-opt 1 audio=no", saved_text)
        self.assertIn("--pane-panscan 1 1.25", saved_text)
        self.assertNotIn("\n--video /media/main.mp4", saved_text)
        self.assertNotIn("\n--playlist /playlists/main.m3u", saved_text)
        self.assertNotIn("\n--mpv-opt audio=no", saved_text)
        self.assertNotIn("\n--panscan 1.25", saved_text)
        self.assertEqual(reparsed["pane_count"], 4)
        self.assertEqual(reparsed["split_tree"], "col:60(0,row:50(1,col:50(2,3)))")
        self.assertEqual(reparsed["roles"], "0321")
        self.assertEqual(reparsed["focus_pane"], 0)
        self.assertEqual(reparsed["fullscreen_pane"], 2)
        self.assertEqual(reparsed["selected_pane"], 3)
        self.assertEqual(reparsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(reparsed["pane_playlists"][0], "/playlists/main.m3u")
        self.assertEqual(reparsed["pane_mpv_outs"][0], "drm")
        self.assertEqual(reparsed["pane_video_rotate"][0], "90")
        self.assertEqual(reparsed["pane_mpv_opts"][0], ["audio=no"])
        self.assertEqual(reparsed["pane_video_paths"][3], ["/media/pane3.mp4"])
        self.assertEqual(reparsed["pane_mpv_opts"][3], ["mute=yes"])

    def test_invalid_legacy_split_tree_falls_back_without_dropping_panes(self) -> None:
        legacy_text = textwrap.dedent(
            """
            --pane-count 2
            --video /media/main.mp4
            --pane-a htop
            --pane-b 'tail -f /tmp/app.log'
            --split-tree 'col:50(0,9)'
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(legacy_text)

        self.assertEqual(parsed["pane_count"], 3)
        self.assertEqual(parsed["pane_types"][:3], ["mpv", "terminal", "terminal"])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["pane_commands"][1], "htop")
        self.assertEqual(parsed["pane_commands"][2], "tail -f /tmp/app.log")
        self.assertEqual(parsed["split_tree"], "col:50(0,col:50(1,2))")

    def test_unknown_pane_type_preserves_raw_settings_and_media_on_round_trip(self) -> None:
        legacy_text = textwrap.dedent(
            """
            --pane-count 1
            --video /media/main.mp4
            --mpv-opt audio=no
            # kms_mosaic_web_state {"pane_types":["jukebox","terminal"],"pane_type_settings":{"0":{"station":"lofi","volume":"11"}}}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(legacy_text)
        saved_text = kms_mosaic_web.build_config_text(parsed)
        reparsed = kms_mosaic_web.parse_config_text(saved_text)

        self.assertEqual(parsed["pane_types"][:2], ["terminal", "terminal"])
        self.assertEqual(parsed["pane_type_raw"][:2], ["jukebox", ""])
        self.assertEqual(parsed["pane_type_settings"][0], {"station": "lofi", "volume": "11"})
        self.assertEqual(reparsed["pane_type_raw"][:2], ["jukebox", ""])
        self.assertEqual(reparsed["pane_type_settings"][0], {"station": "lofi", "volume": "11"})
        self.assertEqual(reparsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(reparsed["pane_mpv_opts"][0], ["audio=no"])

    def test_malformed_pane_type_settings_metadata_is_ignored_safely(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 1
            --video /media/main.mp4
            # kms_mosaic_web_state {"pane_types":["jukebox","terminal"],"pane_type_settings":{"0":"bad","1":["still","bad"]}}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_type_raw"][:2], ["jukebox", ""])
        self.assertEqual(parsed["pane_type_settings"][:2], [{}, {}])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])

    def test_stale_extra_split_tree_leaves_do_not_force_legacy_mode(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 2
            --pane-media 1
            --pane-video 1 /media/main.mp4
            --pane 2 htop
            --split-tree 'col:50(0,row:50(1,2))'
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_types"][:2], ["mpv", "terminal"])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["pane_commands"][1], "htop")
        self.assertEqual(parsed["split_tree"], "col:50(0,1)")

    def test_empty_pane_zero_mpv_state_does_not_reenter_legacy_mode_from_stale_split_tree(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["pane_count"] = 2
        state["pane_types"][:2] = ["mpv", "terminal"]
        state["split_tree"] = "col:50(0,row:50(1,2))"

        parsed = kms_mosaic_web._normalize_loaded_state(state, {})

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_types"][:2], ["mpv", "terminal"])
        self.assertEqual(parsed["split_tree"], "col:50(0,1)")

    def test_stale_saved_selection_metadata_does_not_allocate_phantom_panes(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 1
            --pane-media 1
            --pane-video 1 /media/main.mp4
            # kms_mosaic_web_state {"selected_pane":9,"focus_pane":8,"fullscreen_pane":7,"selected_role":6,"focused_role":5,"fullscreen_role":4}
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 1)
        self.assertEqual(parsed["pane_types"][:1], ["mpv"])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["selected_pane"], -1)
        self.assertEqual(parsed["focus_pane"], -1)
        self.assertEqual(parsed["fullscreen_pane"], -1)

    def test_legacy_split_tree_only_config_still_converts_to_unified_pane_zero(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 2
            --pane-a htop
            --pane-b 'tail -f /tmp/app.log'
            --split-tree 'col:50(0,row:50(1,2))'
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 3)
        self.assertEqual(parsed["pane_types"][:3], ["mpv", "terminal", "terminal"])
        self.assertEqual(parsed["pane_commands"][:3], ["", "htop", "tail -f /tmp/app.log"])
        self.assertEqual(parsed["split_tree"], "col:50(0,row:50(1,2))")

    def test_preset_tree_handles_one_pane_layouts_with_single_leaf(self) -> None:
        html = kms_mosaic_web.HTML

        preset_tree = re.search(
            r"function presetTreeFromState\(nextState\) \{.*?\n    function ensureSplitTreeModel",
            html,
            re.S,
        )
        self.assertIsNotNone(preset_tree)
        preset_tree_text = preset_tree.group(0)
        self.assertIn("if (paneCount <= 1) return { leaf: true, role: 0 };", preset_tree_text)
        self.assertNotIn("first: balancedTreeForRoles(paneRoles, true), second: { leaf: true, role: 0 }", preset_tree_text.split("if (paneCount <= 1) return { leaf: true, role: 0 };", 1)[0])

    def test_selection_metadata_round_trips_and_browser_reload_prefers_saved_selected_pane(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["pane_count"] = 2
        state["pane_types"] = ["mpv", "terminal"]
        state["pane_commands"] = ["", "htop"]
        state["pane_video_paths"] = [["/media/main.mp4"], []]
        state["selected_pane"] = 1
        state["focus_pane"] = 0
        state["fullscreen_pane"] = 1

        text = kms_mosaic_web.build_config_text(state)
        reparsed = kms_mosaic_web.parse_config_text(text)

        self.assertNotIn("--pane-model unified", text)
        self.assertIn('"selected_pane":1', text)
        self.assertIn('"focus_pane":0', text)
        self.assertIn('"fullscreen_pane":1', text)
        self.assertEqual(reparsed["selected_pane"], 1)
        self.assertEqual(reparsed["focus_pane"], 0)
        self.assertEqual(reparsed["fullscreen_pane"], 1)

    def test_display_controls_round_trip_as_runtime_options(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["pane_count"] = 2
        state["show_osd"] = True
        state["osd_pane"] = 0
        state["fullscreen_pane"] = 1
        state["fullscreen_cycle"] = True

        text = kms_mosaic_web.build_config_text(state)
        reparsed = kms_mosaic_web.parse_config_text(text)

        self.assertIn("--show-osd 1", text)
        self.assertIn("--osd-pane 1", text)
        self.assertIn("--fullscreen-pane 2", text)
        self.assertIn("--fullscreen-cycle 1", text)
        self.assertTrue(reparsed["show_osd"])
        self.assertEqual(reparsed["osd_pane"], 0)
        self.assertEqual(reparsed["fullscreen_pane"], 1)
        self.assertTrue(reparsed["fullscreen_cycle"])

    def test_codec_preference_key_prefers_h264_before_vp8_and_vp9(self) -> None:
        codecs = [
            SimpleNamespace(mimeType="video/VP9"),
            SimpleNamespace(mimeType="video/H264"),
            SimpleNamespace(mimeType="video/VP8"),
        ]

        ordered = sorted(codecs, key=kms_mosaic_web.codec_preference_key)

        self.assertEqual([codec.mimeType for codec in ordered], ["video/H264", "video/VP8", "video/VP9"])

    def test_visibility_mode_round_trips_in_web_state_without_legacy_runtime_flags(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["pane_count"] = 3
        state["pane_types"][:3] = ["terminal", "mpv", "terminal"]
        state["visibility_mode"] = "no-video"

        text = kms_mosaic_web.build_config_text(state)
        reparsed = kms_mosaic_web.parse_config_text(text)

        self.assertIn("--visibility-mode no-video", text)
        self.assertNotIn("--no-video", text)
        self.assertNotIn("--no-panes", text)
        self.assertIn('"visibility_mode":"no-video"', text)
        self.assertEqual(reparsed["visibility_mode"], "no-video")
        self.assertFalse(reparsed["flags"]["no_video"])
        self.assertFalse(reparsed["flags"]["no_panes"])
        self.assertEqual(reparsed["pane_types"][:3], ["terminal", "mpv", "terminal"])

    def test_loop_flags_do_not_serialize_from_editor_state(self) -> None:
        state = kms_mosaic_web.empty_state()
        state["flags"]["loop_file"] = True
        state["flags"]["loop_playlist"] = True

        text = kms_mosaic_web.build_config_text(state)

        self.assertNotIn("--loop-file", text)
        self.assertNotIn("--loop-playlist", text)

        html = kms_mosaic_web.HTML
        select_role = re.search(
            r"function selectRole\(role\) \{.*?\n    function parseRolesString",
            html,
            re.S,
        )
        self.assertIsNotNone(select_role)
        select_role_text = select_role.group(0)
        self.assertIn("if (state) state.selected_pane = selectedRole;", select_role_text)

        fill_form = re.search(
            r"function fillForm\(nextState, configPath, nextRawConfig\) \{.*?\n    async function loadState",
            html,
            re.S,
        )
        self.assertIsNotNone(fill_form)
        fill_form_text = fill_form.group(0)
        self.assertIn("const parsedSelection = Number(state?.selected_pane);", fill_form_text)
        self.assertIn("selectedRole = Number.isFinite(parsedSelection) ? parsedSelection : restoreSelectedRole(state, previousSelection);", fill_form_text)

    def test_preview_track_uses_full_cadence_preview_defaults(self) -> None:
        init_source = inspect.getsource(kms_mosaic_web.RawPreviewVideoTrack.__init__)
        self.assertIn("self.interval_ms = 16", init_source)
        self.assertIn("self.max_edge = 720", init_source)

        reader_source = inspect.getsource(kms_mosaic_web.read_latest_raw_preview_frame)
        self.assertIn("next_lease_refresh = now", reader_source)
        self.assertIn("if now >= next_lease_refresh:", reader_source)
        self.assertIn("next_lease_refresh = now + 0.25", reader_source)

    def test_quality_preview_enforces_encoder_bitrate(self) -> None:
        original = kms_mosaic_web.aiortc_h264
        fake_h264 = SimpleNamespace()
        try:
            kms_mosaic_web.aiortc_h264 = fake_h264
            self.assertEqual(
                kms_mosaic_web.configure_h264_encoder_bitrate("quality"),
                (8000, 12000, 2000),
            )
            self.assertEqual(fake_h264.DEFAULT_BITRATE, 8_000_000)
            self.assertEqual(fake_h264.MAX_BITRATE, 12_000_000)
            self.assertEqual(fake_h264.MIN_BITRATE, 2_000_000)
        finally:
            kms_mosaic_web.aiortc_h264 = original

    def test_pane_media_parser_clears_seeded_terminal_commands(self) -> None:
        text = textwrap.dedent(
            """
            --pane-count 2
            --pane-media 1
            --pane-video 1 /media/main.mp4
            --pane-playlist 2 /media/playlist.m3u
            --pane-mpv-opt 2 mute=yes
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_types"][:2], ["mpv", "mpv"])
        self.assertEqual(parsed["pane_commands"][:2], ["", ""])
        self.assertEqual(parsed["pane_video_paths"][0], ["/media/main.mp4"])
        self.assertEqual(parsed["pane_playlists"][1], "/media/playlist.m3u")
        self.assertEqual(parsed["pane_mpv_opts"][1], ["mute=yes"])

    def test_config_line_quoting_escapes_and_comments_parse_to_exact_paths(self) -> None:
        cases = [
            ("--pane-video 1 /media/plain.mp4", ["/media/plain.mp4"]),
            ("--pane-video 1 '/media/two words.mp4'", ["/media/two words.mp4"]),
            ('--pane-video 1 "/media/two words.mp4"', ["/media/two words.mp4"]),
            ("--pane-video 1 '/media/it'\"'\"'s here.mp4'", ["/media/it's here.mp4"]),
            ("--pane-video 1 /media/'mixed quo'\"ting \"here.mp4", ["/media/mixed quoting here.mp4"]),
            ("--pane-video 1 /media/two\\ words.mp4", ["/media/two words.mp4"]),
            ("--pane-video 1 /media/it\\'s.mp4", ["/media/it's.mp4"]),
            ('--pane-video 1 "/media/\\"best\\" of.mp4"', ['/media/"best" of.mp4']),
            ('--pane-video 1 "/media/back\\\\slash.mp4"', ["/media/back\\slash.mp4"]),
            ('--pane-video 1 "C:\\new\\clip.mp4"', ["C:\\new\\clip.mp4"]),
            ("--pane-video 1 'C:\\new\\clip.mp4'", ["C:\\new\\clip.mp4"]),
            ("--pane-video 1 '/media/$HOME `x` & [1].mp4'", ["/media/$HOME `x` & [1].mp4"]),
            ("--pane-video 1 /media/a.mp4 # favourite", ["/media/a.mp4"]),
            ("--pane-video 1 /media/a.mp4 # don't stop", ["/media/a.mp4"]),
            ("--pane-video 1 '/media/clip #7.mkv' # seven", ["/media/clip #7.mkv"]),
            ("\t--pane-video\t1 \t '/media/tab\there.mp4'\t", ["/media/tab\there.mp4"]),
            ("--pane-video 1 '/media/Se\u00f1or [\u65e5\u672c\u8a9e].mkv'", ["/media/Se\u00f1or [\u65e5\u672c\u8a9e].mkv"]),
            ("--pane-video 1 /media/\u65e5\u672c\u8a9e.mkv", ["/media/\u65e5\u672c\u8a9e.mkv"]),
            ("--pane-video 1 /media/hard\u00a0space.mp4", ["/media/hard\u00a0space.mp4"]),
            ("--pane-video 1 ''", [""]),
            ("--pane-video 1 a.mp4 --pane-video 1 'b c.mp4'", ["a.mp4", "b c.mp4"]),
            ("'--pane-video' \"1\" a.mp4", ["a.mp4"]),
        ]
        for line, expected in cases:
            with self.subTest(line=line):
                parsed = kms_mosaic_web.parse_config_text(line)
                self.assertEqual(parsed["pane_video_paths"], [expected, []])
                self.assertEqual(parsed["extra_lines"], "")

    def test_unreadable_config_lines_are_kept_without_losing_their_neighbours(self) -> None:
        text = (
            "# my notes\r\n"
            "--pane-count 2\r\n"
            "--pane-video 1 /media/a.mp4\r\n"
            "--pane-video 1 '/media/never closed.mp4\r\n"
            '--pane-video 1 "/media/also open.mp4\r\n'
            "--pane-video 1 /media/dangling\\\r\n"
            "\r\n"
            "  \t \r\n"
            "--future-option 'keep me' # why\r\n"
            "--pane-video 1\r\n"
            "--pane-video 1 '/media/b c.mp4'\r\n"
            "--pane 2 'tail -F /var/log/syslog'\r\n"
        )

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 2)
        self.assertEqual(parsed["pane_types"], ["mpv", "terminal"])
        self.assertEqual(parsed["pane_video_paths"], [["/media/a.mp4", "/media/b c.mp4"], []])
        self.assertEqual(parsed["pane_commands"], ["", "tail -F /var/log/syslog"])
        self.assertEqual(
            parsed["extra_lines"],
            "# my notes\n"
            "--pane-video 1 '/media/never closed.mp4\n"
            '--pane-video 1 "/media/also open.mp4\n'
            "--pane-video 1 /media/dangling\\\n"
            "--future-option 'keep me' # why\n"
            "--pane-video 1",
        )

    def test_panes_declared_out_of_order_keep_every_setting(self) -> None:
        text = textwrap.dedent(
            """
            --pane-video 4 /media/four-a.mp4
            --pane-video 1 /media/one.mp4
            --pane-sync-group 3 wall
            --pane-video 4 /media/four-b.mp4
            --pane-count 2
            --pane-count 5
            --pane-mpv-opt 1 mute=yes
            --pane 5 htop
            --pane-watchdog 4 -3
            --pane-watchdog 1 9
            --pane-video 4 /media/four-c.mp4
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 5)
        self.assertEqual(parsed["pane_types"], ["mpv", "terminal", "mpv", "mpv", "terminal"])
        self.assertEqual(parsed["pane_commands"], ["", "tail -F /var/log/syslog -n 500", "", "", "htop"])
        self.assertEqual(
            parsed["pane_video_paths"],
            [["/media/one.mp4"], [], [], ["/media/four-a.mp4", "/media/four-b.mp4", "/media/four-c.mp4"], []],
        )
        self.assertEqual(parsed["pane_mpv_opts"], [["mute=yes"], [], [], [], []])
        self.assertEqual(parsed["pane_sync_groups"], ["", "", "wall", "", ""])
        self.assertEqual(parsed["pane_watchdogs"], [9, 0, 0, 0, 0])

    def test_lowering_pane_count_drops_removed_pane_media(self) -> None:
        text = textwrap.dedent(
            """
            --pane-video 1 /media/one.mp4
            --pane-video 3 /media/dropped.mp4
            --pane-count 2
            --pane-video 1 /media/two.mp4
            --pane-count 3
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 3)
        self.assertEqual(parsed["pane_types"], ["mpv", "terminal", "terminal"])
        self.assertEqual(parsed["pane_video_paths"], [["/media/one.mp4", "/media/two.mp4"], [], []])

    def test_legacy_options_mix_with_pane_media_and_web_state_comment(self) -> None:
        text = textwrap.dedent(
            """
            --video '/media/main one.mp4' --video /media/main-two.mp4
            --mpv-opt 'sub-font="Noto Sans"'
            --pane-a 'btop --utf-force'
            --pane-b "sh -c 'date; uptime'"
            --pane-video 2 /media/side.mp4
            --loop --shuffle # both
            # kms_mosaic_web_state {"selected_role":1,"pane_type_settings":{"2":{"note":"a # b"}}}
            # kms_mosaic_web_state {broken
            """
        ).strip()

        parsed = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(parsed["pane_count"], 3)
        self.assertEqual(parsed["pane_types"], ["mpv", "terminal", "mpv"])
        self.assertEqual(
            parsed["pane_video_paths"],
            [["/media/main one.mp4", "/media/main-two.mp4"], [], ["/media/side.mp4"]],
        )
        self.assertEqual(parsed["pane_mpv_opts"], [['sub-font="Noto Sans"'], [], []])
        self.assertEqual(parsed["pane_commands"], ["", "btop --utf-force", ""])
        self.assertEqual(parsed["pane_type_settings"], [{}, {}, {"note": "a # b"}])
        self.assertEqual(parsed["selected_pane"], 1)
        self.assertTrue(parsed["flags"]["loop_file"])
        self.assertTrue(parsed["flags"]["shuffle"])
        self.assertEqual(parsed["extra_lines"], "# kms_mosaic_web_state {broken")

    def test_inline_playlist_length_does_not_repeat_pane_list_copies(self) -> None:
        for videos in (30, 3000):
            text = "--pane-count 3\n" + "".join(
                f"--pane-video {index % 3 + 1} '/media/clip {index}.mp4'\n" for index in range(videos)
            )
            with self.subTest(videos=videos), mock.patch.object(
                kms_mosaic_web, "ensure_panes", wraps=kms_mosaic_web.ensure_panes
            ) as ensure_panes:
                parsed = kms_mosaic_web.parse_config_text(text)
            self.assertEqual([len(paths) for paths in parsed["pane_video_paths"]], [videos // 3] * 3)
            self.assertEqual(ensure_panes.call_count, 3)

    def test_parsed_states_do_not_share_lists(self) -> None:
        text = "--pane-video 1 /media/a.mp4\n--pane-video 1 /media/b.mp4\n--pane-mpv-opt 1 mute=yes"
        first = kms_mosaic_web.parse_config_text(text)
        first["pane_video_paths"][0].append("/media/changed.mp4")
        first["pane_video_paths"][1].append("/media/other-pane.mp4")
        first["pane_mpv_opts"][0].clear()
        first["pane_commands"][1] = "changed"

        second = kms_mosaic_web.parse_config_text(text)

        self.assertEqual(second["pane_video_paths"], [["/media/a.mp4", "/media/b.mp4"], []])
        self.assertEqual(second["pane_mpv_opts"], [["mute=yes"], []])
        self.assertEqual(second["pane_commands"], ["", "tail -F /var/log/syslog -n 500"])

    def test_cli_defaults_host_to_loopback(self) -> None:
        with mock.patch.object(sys, "argv", ["kms_mosaic_web.py"]):
            args = kms_mosaic_web.parse_cli_args()
        self.assertEqual(args.host, "127.0.0.1")

        with mock.patch.object(sys, "argv", ["kms_mosaic_web.py", "--host", "0.0.0.0"]):
            explicit = kms_mosaic_web.parse_cli_args()
        self.assertEqual(explicit.host, "0.0.0.0")

    def test_visibility_mode_without_web_state_comment_is_preserved(self) -> None:
        text = "--pane-count 2\n--pane-media 1\n--pane-video 1 /media/a.mp4\n--visibility-mode no-video\n"
        parsed = kms_mosaic_web.parse_config_text(text)
        self.assertEqual(parsed["visibility_mode"], "no-video")
        rebuilt = kms_mosaic_web.build_config_text(parsed)
        self.assertIn("--visibility-mode no-video", rebuilt)

    def test_mixed_video_opt_line_does_not_duplicate_panes_across_saves(self) -> None:
        text = "--video /m/x.mp4 --video-opt start=5\n--pane-a htop\n"
        state = kms_mosaic_web.parse_config_text(text)
        first_count = state["pane_count"]
        for _ in range(3):
            saved = kms_mosaic_web.build_config_text(state)
            state = kms_mosaic_web.parse_config_text(saved)
        self.assertEqual(state["pane_count"], first_count)
        self.assertIn("start=5", state["pane_mpv_opts"][0])

    def test_malformed_numeric_option_does_not_crash_config_parsing_or_raw_save(self) -> None:
        parsed = kms_mosaic_web.parse_config_text("--rotate 90deg\n--pane-count 2\n")
        self.assertEqual(parsed["pane_count"], 2)
        self.assertIn("--rotate 90deg", parsed["extra_lines"])

    def test_damaged_scenes_and_templates_files_are_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            cfg = kms_mosaic_web.WebConfig(
                config_path=tmp / "kms.conf",
                host="127.0.0.1",
                port=0,
                snapshot_request_path=tmp / "req",
                preview_lease_path=tmp / "lease",
                snapshot_output_path=tmp / "out",
                thumb_cache_dir=tmp / "thumbs",
                scenes_path=tmp / "scenes.json",
            )
            scenes = kms_mosaic_web.SceneManager(cfg)
            scenes.save_scene("One", kms_mosaic_web.empty_state())
            damaged_scenes = cfg.scenes_path.read_text(encoding="utf-8")[:-5]
            cfg.scenes_path.write_text(damaged_scenes, encoding="utf-8")
            with self.assertRaises(ValueError):
                scenes.save_scene("Two", kms_mosaic_web.empty_state())
            self.assertEqual(cfg.scenes_path.read_text(encoding="utf-8"), damaged_scenes)

            templates = kms_mosaic_web.PaneTemplateManager(cfg, path=tmp / "templates.json")
            templates.save("T1", {"type": "terminal", "command": "htop"})
            damaged_templates = templates.path.read_text(encoding="utf-8")[:-5]
            templates.path.write_text(damaged_templates, encoding="utf-8")
            with self.assertRaises(ValueError):
                templates.save("T2", {"type": "terminal", "command": "top"})
            self.assertEqual(templates.path.read_text(encoding="utf-8"), damaged_templates)

    def test_write_text_atomic_cleans_up_temp_file_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            target = tmp / "out.conf"
            with mock.patch.object(kms_mosaic_web.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    kms_mosaic_web.write_text_atomic(target, "hello\n")
            self.assertEqual(list(tmp.iterdir()), [])

    def test_boost_h264_bitrate_sdp_does_not_duplicate_existing_fmtp(self) -> None:
        sdp = (
            "v=0\r\n"
            "m=video 9 UDP/TLS/RTP/SAVPF 99\r\n"
            "a=rtpmap:99 H264/90000\r\n"
            "a=fmtp:99 level-asymmetry-allowed=1;packetization-mode=1\r\n"
        )
        boosted = kms_mosaic_web.boost_h264_bitrate_sdp(sdp, 8000, 12000, 2000)
        fmtp_lines = [line for line in boosted.splitlines() if line.startswith("a=fmtp:99 ")]
        self.assertEqual(len(fmtp_lines), 1)
        self.assertIn("packetization-mode=1", fmtp_lines[0])
        self.assertIn("x-google-max-bitrate=12000", fmtp_lines[0])

    def test_webrtc_bridge_close_completes_without_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            cfg = kms_mosaic_web.WebConfig(
                config_path=tmp / "kms.conf",
                host="127.0.0.1",
                port=0,
                snapshot_request_path=tmp / "req",
                preview_lease_path=tmp / "lease",
                snapshot_output_path=tmp / "out",
                thumb_cache_dir=tmp / "thumbs",
            )
            bridge = kms_mosaic_web.WebRTCBridge(cfg)
            bridge.loop = asyncio.new_event_loop()
            worker = threading.Thread(target=bridge._run_loop, daemon=True)
            bridge.thread = worker
            worker.start()
            started = time.monotonic()
            bridge.close()
            self.assertLess(time.monotonic() - started, 3.0)
            self.assertFalse(worker.is_alive())

    def test_serve_media_handles_malformed_and_multi_range_headers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            media = tmp / "sample.bin"
            media.write_bytes(b"0123456789")
            cfg = kms_mosaic_web.WebConfig(
                config_path=tmp / "kms.conf",
                host="127.0.0.1",
                port=0,
                snapshot_request_path=tmp / "req",
                preview_lease_path=tmp / "lease",
                snapshot_output_path=tmp / "out",
                thumb_cache_dir=tmp / "thumbs",
            )
            server = kms_mosaic_web.ReusableThreadingHTTPServer(("127.0.0.1", 0), kms_mosaic_web.Handler)
            server.app_config = cfg
            server.one_shot_key = "test"
            server.webrtc = kms_mosaic_web.WebRTCBridge(cfg)
            server.history = kms_mosaic_web.ConfigHistory(cfg.config_path)
            server.templates = kms_mosaic_web.PaneTemplateManager(cfg)
            server.scenes = kms_mosaic_web.SceneManager(cfg, server.history)
            server.health = kms_mosaic_web.HealthMonitor()
            server.thumbnails = kms_mosaic_web.ThumbnailRenderer()
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for range_value in ("bytes=0-1,5-6", "bytes=abc-def", "bytes=-"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", f"/api/media?path={media}", headers={"Range": range_value})
                    resp = conn.getresponse()
                    body = resp.read()
                    conn.close()
                    self.assertEqual(resp.status, 200, range_value)
                    self.assertEqual(body, b"0123456789")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
