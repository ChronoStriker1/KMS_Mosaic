import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
MEDIA_C = ROOT / "src" / "media.c"


class MediaDebuggingTests(unittest.TestCase):
    def test_smooth_preset_keeps_shader_cache_enabled(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertNotIn('mpv_set_option_string(m->mpv, "gpu-shader-cache", "no");', src)
        self.assertIn('mpv_set_option_string(m->mpv, "gpu-shader-cache", "yes");', src)

    def test_embedded_mpv_disables_builtin_scripts_by_default(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("bool user_set_load_scripts = false;", src)
        self.assertIn('else if (media_key_matches(kv, "load-scripts")) *user_set_load_scripts = true;', src)
        self.assertIn('if (!user_set_load_scripts) mpv_set_option_string(m->mpv, "load-scripts", "no");', src)

    def test_audio_disabled_configs_also_disable_audio_track_selection(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn('mpv_set_option_string(m->mpv, "audio", "no");', src)
        self.assertIn('mpv_set_option_string(m->mpv, "aid", "no");', src)

    def test_embedded_mpv_defaults_keep_open_off_unless_user_overrides(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("bool user_set_keep_open = false;", src)
        self.assertIn('else if (media_key_matches(kv, "keep-open")) *user_set_keep_open = true;', src)
        self.assertIn('if (!user_set_keep_open) mpv_set_option_string(m->mpv, "keep-open", "no");', src)
        self.assertNotIn('mpv_set_option_string(m->mpv, "keep-open", "yes");', src)

    def test_embedded_mpv_decodes_zero_copy_on_the_display_gpu_by_default(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("bool user_set_hwdec = false;", src)
        self.assertIn('if (!user_set_hwdec) mpv_set_option_string(m->mpv, "hwdec", "vaapi");', src)
        self.assertIn('mpv_set_option_string(m->mpv, "gpu-hwdec-interop", "vaapi");', src)
        self.assertIn('if (decode->path) mpv_set_option_string(m->mpv, "vaapi-device", decode->path);', src)
        self.assertIn(".render_fd = decode->fd", src)
        self.assertIn("decode->fd >= 0 ? MPV_RENDER_PARAM_DRM_DISPLAY_V2 : MPV_RENDER_PARAM_INVALID", src)
        self.assertNotIn('"auto-copy-safe"', src)
        self.assertNotIn("media_normalize_hwdec_value", src)
        self.assertLess(
            src.find('mpv_set_option_string(m->mpv, "gpu-hwdec-interop", "vaapi");'),
            src.find("media_apply_option_list(m, opt->mpv_opts"),
        )

    def test_embedded_mpv_defaults_shader_cache_on_unless_user_overrides(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("bool user_set_shader_cache = false;", src)
        self.assertIn('else if (media_key_matches(kv, "gpu-shader-cache")) *user_set_shader_cache = true;', src)
        self.assertIn('if (!user_set_shader_cache) mpv_set_option_string(m->mpv, "gpu-shader-cache", "yes");', src)
        self.assertLess(
            src.find('if (!user_set_shader_cache) mpv_set_option_string(m->mpv, "gpu-shader-cache", "yes");'),
            src.find("if (opt->smooth) {"),
        )

    def test_decode_device_is_the_display_cards_render_node(self) -> None:
        src = (ROOT / "src" / "app.c").read_text(encoding="utf-8")
        self.assertIn("decode.path = drmGetRenderDeviceNameFromFd(d.fd);", src)
        self.assertIn("decode.fd = open(decode.path, O_RDWR | O_CLOEXEC);", src)
        self.assertIn("media_init(&m, &opt, &decode, *debug)", src)
        self.assertIn("media_init_pane(&pane_media[i], &opt, &opt.pane_media[i], &decode, *debug)", src)

    def test_egl_display_is_created_for_the_gbm_platform(self) -> None:
        src = (ROOT / "src" / "display.c").read_text(encoding="utf-8")
        self.assertIn("eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, g->dev, NULL)", src)
        self.assertNotIn("eglGetDisplay(", src)

    def test_package_bundles_libva_new_enough_for_current_mesa(self) -> None:
        for name in ("macos_build_pkg.sh", "_container_build.sh"):
            src = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn("LIBVA_VERSION=2.24.1", src, name)
            self.assertIn('sha256sum -c -', src, name)
            self.assertIn('install -m0755 "$LIBVA_BUILD/build/va/$lib.so.2" "$LIBDIR/$lib.so.2"', src, name)
            self.assertIn("for needed in libmpv.so.2 libvterm.so.0; do", src, name)

    def test_package_builds_against_libmpv_with_dmabuf_modifier_support(self) -> None:
        src = (ROOT / "scripts" / "macos_build_pkg.sh").read_text(encoding="utf-8")
        self.assertIn('BASE_IMAGE="${BASE_IMAGE:-debian:trixie}"', src)

    def test_embedded_mpv_always_loops_playlist(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn('mpv_set_option_string(m->mpv, "loop-playlist", "yes");', src)
        self.assertNotIn('if (opt->loop_playlist) mpv_set_option_string(m->mpv, "loop-playlist", "yes");', src)

    def test_mpv_wakeup_logging_avoids_sync_property_reads(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        wakeup_start = src.index("void media_handle_wakeup(")
        wakeup_end = src.index("void media_handle_playlist_fifo(")
        wakeup_src = src[wakeup_start:wakeup_end]
        self.assertNotIn('mpv_get_property_string(m->mpv, "path")', wakeup_src)
        self.assertNotIn('mpv_get_property(m->mpv, "playlist-pos"', wakeup_src)
        self.assertIn("media_log_event(m, \"START_FILE\"", src)
        self.assertIn("media_log_event(m, \"FILE_LOADED\"", src)
        self.assertIn('playlist_entry_id=%lld', src)
        self.assertIn("MPV_EVENT_START_FILE", src)
        self.assertIn("MPV_EVENT_FILE_LOADED", src)
        self.assertIn("MPV_EVENT_END_FILE", src)

    def test_media_loadfile_command_nodes_are_freed_after_async_queue(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("static void media_free_owned_node(mpv_node *node)", src)
        self.assertIn('root.u.list->values[root.u.list->num].u.string = strdup(str);', src)
        self.assertIn('map.u.list->values[map.u.list->num].u.string = strdup(val);', src)
        queue_call = 'mpv_command_node_async(m->mpv, 0, &root);'
        cleanup_call = 'media_free_owned_node(&root);'
        self.assertIn(queue_call, src)
        self.assertIn(cleanup_call, src)
        self.assertLess(src.find(queue_call), src.find(cleanup_call))

    def test_libmpv_gl_proc_address_works_around_vsync_fence_leak(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        self.assertIn("static void *media_noop_fence_sync(GLenum condition, GLbitfield flags)", src)
        self.assertIn('if (strcmp(name, "glFenceSync") == 0) return (void *)media_noop_fence_sync;', src)
        self.assertIn('strcmp(name, "glBufferStorage") == 0', src)
        self.assertIn('strcmp(name, "glBufferStorageEXT") == 0', src)

    def test_embedded_mpv_disables_mpv40_builtin_lua_scripts_by_default(self) -> None:
        src = MEDIA_C.read_text(encoding="utf-8")
        for opt_name in (
            '"ytdl"',
            '"osc"',
            '"load-stats-overlay"',
            '"load-console"',
            '"load-select"',
            '"load-positioning"',
            '"load-commands"',
            '"load-auto-profiles"',
        ):
            self.assertIn(opt_name, src)
        self.assertIn("media_user_set_option(opt, pane_media, builtin_script_opts[i])", src)

    def test_malloc_arena_count_is_bounded_for_long_runs(self) -> None:
        main_src = (ROOT / "src" / "kms_mosaic.c").read_text(encoding="utf-8")
        self.assertIn("mallopt(M_ARENA_MAX, 4);", main_src)
        for name in ("macos_build_pkg.sh", "_container_build.sh"):
            script_src = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertIn('export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-4}"', script_src, name)

    def test_options_cleanup_frees_video_and_command_node_storage(self) -> None:
        opt_src = (ROOT / "src" / "options.c").read_text(encoding="utf-8")
        self.assertIn("static void options_free_owned_node(mpv_node *node)", opt_src)
        self.assertIn("options_free_owned_node(&root);", opt_src)
        self.assertNotIn("mpv_free_node_contents(&root);", opt_src)
        self.assertIn("free(opt->videos);", opt_src)
        self.assertIn("free(opt->mpv_opts);", opt_src)


if __name__ == "__main__":
    unittest.main()
