import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class RuntimeAndOsdTests(unittest.TestCase):
    def _compile_and_run(self, source: str, extra_c: list[str], pkg_deps: list[str], *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            probe = tmp / "probe.c"
            probe.write_text(textwrap.dedent(source), encoding="utf-8")
            binary = tmp / "probe"
            flags: list[str] = []
            if pkg_deps:
                flags = subprocess.run(
                    ["pkg-config", "--cflags", "--libs", *pkg_deps],
                    check=True, capture_output=True, text=True,
                ).stdout.split()
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", f"-I{REPO_ROOT / 'src'}",
                 str(probe), *[str(REPO_ROOT / "src" / name) for name in extra_c],
                 *flags, "-o", str(binary)],
                check=True, capture_output=True, text=True,
            )
            return subprocess.run(
                [str(binary), *args],
                capture_output=True, text=True, timeout=15,
                env={**os.environ, **(env or {})},
            )

    def test_fullscreen_cycle_skips_hidden_panes(self) -> None:
        source = """
        #include <stdio.h>
        #include "options.h"
        #include "ui.h"

        int main(void) {
            options_t opt = {0};
            opt.pane_count = 3;
            pane_media_config pm[3] = {{.enabled = true}, {.enabled = false}, {.enabled = false}};
            opt.pane_media = pm;
            opt.visibility_mode = VISIBILITY_MODE_NO_VIDEO;
            opt.fullscreen_cycle = true;
            opt.fs_cycle_sec = 1;
            ui_state ui = {0};
            if (!ui_state_init(&ui, &opt, false)) return 2;
            printf("%d", ui.fs_pane);
            for (int t = 1; t <= 4; ++t) {
                ui_update_fs_cycle(&ui, &opt, (double)t * 2.0);
                printf(" %d", ui.fs_pane);
            }
            printf("\\n");
            ui_state_destroy(&ui);
            return 0;
        }
        """
        result = self._compile_and_run(source, ["ui.c", "options.c"], ["mpv"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "1 1 2 1 2")

    def test_osd_decodes_utf8_resizes_font_and_checks_link_status(self) -> None:
        source = """
        #define _GNU_SOURCE
        #include <stdio.h>
        #include <stdlib.h>
        #include <string.h>
        #include <GLES2/gl2.h>
        #include "osd.h"

        static int last_w, last_h;
        static int fail_link;
        static int checked_link;

        void glGenTextures(GLsizei n, GLuint *t) { (void)n; *t = 1; }
        void glDeleteTextures(GLsizei n, const GLuint *t) { (void)n; (void)t; }
        void glGenBuffers(GLsizei n, GLuint *b) { (void)n; *b = 1; }
        GLuint glCreateShader(GLenum t) { (void)t; return 1; }
        GLuint glCreateProgram(void) { return 1; }
        void glShaderSource(GLuint s, GLsizei n, const GLchar *const *p, const GLint *l) { (void)s;(void)n;(void)p;(void)l; }
        void glCompileShader(GLuint s) { (void)s; }
        void glGetShaderiv(GLuint s, GLenum n, GLint *v) { (void)s;(void)n; *v = 1; }
        void glGetShaderInfoLog(GLuint s, GLsizei n, GLsizei *l, GLchar *b) { (void)s;(void)n;(void)l;(void)b; }
        void glAttachShader(GLuint p, GLuint s) { (void)p;(void)s; }
        void glBindAttribLocation(GLuint p, GLuint i, const GLchar *n) { (void)p;(void)i;(void)n; }
        void glLinkProgram(GLuint p) { (void)p; }
        void glGetProgramiv(GLuint p, GLenum n, GLint *v) {
            (void)p;
            if (n == GL_LINK_STATUS) { checked_link = 1; *v = fail_link ? 0 : 1; }
            else *v = 1;
        }
        void glGetProgramInfoLog(GLuint p, GLsizei n, GLsizei *l, GLchar *b) {
            (void)p;
            const char *msg = "link boom";
            size_t len = strlen(msg);
            if ((size_t)n <= len) len = (size_t)n - 1;
            memcpy(b, msg, len);
            b[len] = '\\0';
            if (l) *l = (GLsizei)len;
        }
        GLint glGetUniformLocation(GLuint p, const GLchar *n) { (void)p;(void)n; return 0; }
        void glBindTexture(GLenum t, GLuint x) { (void)t;(void)x; }
        void glTexParameteri(GLenum t, GLenum n, GLint v) { (void)t;(void)n;(void)v; }
        void glPixelStorei(GLenum n, GLint v) { (void)n;(void)v; }
        void glTexImage2D(GLenum t, GLint l, GLint i, GLsizei w, GLsizei h, GLint b, GLenum f, GLenum ty, const void *p) {
            (void)t;(void)l;(void)i;(void)b;(void)f;(void)ty;(void)p;
            last_w = w; last_h = h;
        }
        void glUseProgram(GLuint p) { (void)p; }
        void glActiveTexture(GLenum t) { (void)t; }
        void glUniform1i(GLint l, GLint v) { (void)l;(void)v; }
        void glBindBuffer(GLenum t, GLuint b) { (void)t;(void)b; }
        void glBufferData(GLenum t, GLsizeiptr n, const void *p, GLenum u) { (void)t;(void)n;(void)p;(void)u; }
        void glEnableVertexAttribArray(GLuint i) { (void)i; }
        void glVertexAttribPointer(GLuint i, GLint n, GLenum t, GLboolean o, GLsizei s, const void *p) { (void)i;(void)n;(void)t;(void)o;(void)s;(void)p; }
        void glEnable(GLenum c) { (void)c; }
        void glDisable(GLenum c) { (void)c; }
        void glBlendFunc(GLenum s, GLenum d) { (void)s;(void)d; }
        void glDrawArrays(GLenum m, GLint f, GLsizei n) { (void)m;(void)f;(void)n; }

        int main(int argc, char **argv) {
            if (argc > 1 && strcmp(argv[1], "link-fail") == 0) fail_link = 1;
            osd_ctx *o = osd_create(18);
            osd_set_text(o, "Cafe");
            osd_draw(o, 0, 0, 800, 600);
            int w_ascii = last_w;
            int h_18 = last_h;
            osd_set_text(o, "Caf\\xc3\\xa9");
            osd_draw(o, 0, 0, 800, 600);
            int w_utf8 = last_w;
            osd_set_font_px(o, 36);
            osd_draw(o, 0, 0, 800, 600);
            int h_36 = last_h;
            printf("w_ascii=%d w_utf8=%d h_18=%d h_36=%d checked_link=%d\\n",
                   w_ascii, w_utf8, h_18, h_36, checked_link);
            osd_destroy(o);
            return 0;
        }
        """
        ok_res = self._compile_and_run(source, ["osd.c", "font_util.c"], ["freetype2", "fontconfig", "glesv2", "egl"])
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
        fields = dict(tok.split("=") for tok in ok_res.stdout.strip().split())
        self.assertEqual(int(fields["w_utf8"]), int(fields["w_ascii"]))
        self.assertEqual(int(fields["h_18"]), 24)
        self.assertEqual(int(fields["h_36"]), 42)
        self.assertEqual(int(fields["checked_link"]), 1)

        fail_res = self._compile_and_run(source, ["osd.c", "font_util.c"], ["freetype2", "fontconfig", "glesv2", "egl"], "link-fail")
        self.assertNotEqual(fail_res.returncode, 0)
        self.assertIn("link boom", fail_res.stderr)

    def test_runtime_init_does_not_set_nonblock_on_stdin(self) -> None:
        source = """
        #include <fcntl.h>
        #include <stdio.h>
        #include <unistd.h>
        #include "runtime.h"

        int term_pane_get_fd(const term_pane *tp) { (void)tp; return -1; }
        term_pane *panes_get_term(const pane_runtime *panes, int pane_index) { (void)panes;(void)pane_index; return NULL; }

        int main(void) {
            int p[2];
            if (pipe(p) != 0) return 2;
            if (dup2(p[0], 0) < 0) return 3;
            close(p[0]);
            int before = fcntl(0, F_GETFL);
            options_t opt = {.pane_count = 2};
            media_ctx m = {.wakeup_fd = {-1, -1}, .playlist_fifo_fd = -1};
            runtime_state rt = {0};
            if (!runtime_init(&rt, &opt, false, &m, -1, -1)) return 4;
            int after = fcntl(0, F_GETFL);
            runtime_destroy(&rt);
            close(p[1]);
            printf("before=%d after=%d\\n", (before & O_NONBLOCK) ? 1 : 0, (after & O_NONBLOCK) ? 1 : 0);
            return 0;
        }
        """
        result = self._compile_and_run(source, ["runtime.c"], ["mpv"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "before=0 after=0")

    def test_display_preflight_does_not_force_swrast_for_unknown_vendor(self) -> None:
        source = """
        #define _GNU_SOURCE
        #include <stdio.h>
        #include <stdlib.h>
        #include "display.h"

        bool edid_monitor_name(const uint8_t *edid, size_t len, char out[EDID_MONITOR_NAME_MAX]) {
            (void)edid;(void)len; out[0] = '\\0'; return false;
        }

        int main(void) {
            unsetenv("MESA_LOADER_DRIVER_OVERRIDE");
            unsetenv("LIBGL_ALWAYS_SOFTWARE");
            display_preflight_expect_dri_driver();
            const char *ov = getenv("MESA_LOADER_DRIVER_OVERRIDE");
            const char *sw = getenv("LIBGL_ALWAYS_SOFTWARE");
            printf("ov=%s sw=%s\\n", ov ? ov : "(null)", sw ? sw : "(null)");
            return 0;
        }
        """
        result = self._compile_and_run(source, ["display.c"], ["libdrm", "gbm", "egl", "glesv2", "mpv"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "ov=(null) sw=(null)")

    def test_sigint_is_registered_for_clean_shutdown(self) -> None:
        src = (REPO_ROOT / "src" / "kms_mosaic.c").read_text(encoding="utf-8")
        self.assertIn("sigaction(SIGINT, &stop, NULL);", src)

    def test_config_watch_does_not_fire_forever_when_file_is_missing(self) -> None:
        source = """
        #define _GNU_SOURCE
        #include <stdio.h>
        #include <unistd.h>
        #include "app.c"

        int main(void) {
            options_t opt = {0};
            opt.config_file = "/tmp/kms_mosaic_definitely_missing_file_for_test.conf";
            unlink(opt.config_file);
            config_watch w;
            app_config_watch_init(&w, &opt);
            int changes = 0;
            for (int i = 0; i < 6; ++i) {
                w.next_check_sec = 0.0;
                if (app_config_watch_poll(&w)) changes++;
            }
            printf("changes=%d\\n", changes);
            return 0;
        }
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            (tmp / "vterm.h").write_text("", encoding="utf-8")
            noops = tmp / "noops.c"
            syms = """
                compute_mosaic_layout default_config_path display_conn_type_str display_connector_monitor_name
                display_drm_set_mode display_egl_init display_gbm_init display_on_page_flip
                display_open_drm_card display_page_flip display_pick_connector_mode
                display_preflight_expect_dri_driver display_preflight_expect_dri_driver_diag
                display_wait_for_master display_wait_for_page_flip display_warn_if_missing_dri
                drmGetRenderDeviceNameFromFd drmHandleEvent drmModeFreeConnector drmModeFreeCrtc
                drmModeFreeResources drmModeGetConnector drmModeGetResources drmModeSetCrtc
                eglDestroyContext eglDestroySurface eglMakeCurrent eglSwapBuffers eglTerminate
                frame_render gbm_device_destroy gbm_surface_destroy gbm_surface_release_buffer
                glBindFramebuffer glFinish glGetString glViewport
                media_handle_playlist_fifo media_handle_wakeup media_init media_init_pane
                media_restart media_set_paused media_shutdown media_watchdog_poll
                mosaic_layout_destroy mosaic_layout_init options_destroy options_parse_cli
                panes_apply_layout_mode_alpha panes_compute_font_sizes panes_create panes_destroy
                panes_get_term panes_init_runtime render_gl_blit_rt_to_screen render_gl_clear_color
                render_gl_destroy render_gl_ensure_rt runtime_destroy runtime_init
                runtime_pane_media_ready runtime_pane_playlist_ready runtime_pane_ready
                runtime_refresh_pane_playlist_fd runtime_refresh_playlist_fd runtime_update_pane_fds
                save_config term_pane_poll term_pane_respawn term_pane_set_font_path
                tokenize_file ui_state_destroy ui_state_init ui_update_fs_cycle
            """.split()
            noops.write_text("".join(f"long {s}(void) {{ return 0; }}\n" for s in syms), encoding="utf-8")
            probe = tmp / "probe.c"
            probe.write_text(textwrap.dedent(source), encoding="utf-8")
            binary = tmp / "probe"
            flags = subprocess.run(
                ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2", "mpv"],
                check=True, capture_output=True, text=True,
            ).stdout.split()
            subprocess.run(
                ["cc", "-std=c11", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}", *flags,
                 str(probe), str(noops), "-o", str(binary)],
                check=True, capture_output=True, text=True,
            )
            res = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), "changes=0")

    def test_turning_transition_ms_to_zero_during_fade_in_restores_full_brightness(self) -> None:
        src = (REPO_ROOT / "src" / "app.c").read_text(encoding="utf-8")
        self.assertIn("else if (transition_fading_in) {", src)
        self.assertIn("rt.transition_brightness = 1.0f;", src)


if __name__ == "__main__":
    unittest.main()
