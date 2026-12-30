import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCES = ("app.c", "media.c", "runtime.c", "options.c", "layout.c", "ui.c", "panes.c")
NOOP_FUNCTIONS = """
    display_connector_monitor_name display_conn_type_str display_drm_set_mode display_egl_init
    display_gbm_init display_on_page_flip display_preflight_expect_dri_driver
    display_preflight_expect_dri_driver_diag display_wait_for_master display_wait_for_page_flip
    display_warn_if_missing_dri
    drmGetRenderDeviceNameFromFd drmHandleEvent drmModeFreeConnector drmModeFreeCrtc drmModeFreeResources
    drmModeGetConnector drmModeGetResources drmModeSetCrtc display_page_flip
    eglDestroyContext eglDestroySurface eglGetProcAddress eglSwapBuffers eglTerminate
    gbm_device_destroy gbm_surface_destroy gbm_surface_release_buffer
    glBindFramebuffer glFinish glGetString glViewport
    mpv_command_async mpv_command_node_async mpv_create mpv_error_string mpv_initialize mpv_observe_property
    mpv_render_context_create mpv_render_context_free mpv_render_context_set_update_callback
    mpv_render_context_update mpv_request_log_messages mpv_set_option_string mpv_set_wakeup_callback
    mpv_terminate_destroy mpv_wait_event
    render_gl_blit_rt_to_screen render_gl_clear_color render_gl_destroy render_gl_ensure_rt
    term_measure_cell term_pane_create term_pane_destroy term_pane_resize term_pane_respawn
    term_pane_set_alpha term_pane_set_font_path term_pane_set_font_px opendir
""".split()
PROBE = """
    #define _GNU_SOURCE
    #include <fcntl.h>
    #include <poll.h>
    #include <signal.h>
    #include <stdio.h>
    #include <stdlib.h>
    #include <string.h>
    #include <sys/eventfd.h>
    #include <sys/syscall.h>
    #include <time.h>
    #include <unistd.h>
    #include "app.h"
    #include "display.h"
    #include "edid.h"
    #include "frame.h"

    static volatile sig_atomic_t stop_flag;
    static int flood, unchanged, created, frames, full_redraws, polls, parses[2];
    static const char *edit_config;
    static double pass_budget, longest_pass_budget;
    static int wake[2];

    int display_open_drm_card(void) { return eventfd(0, 0); }

    EGLBoolean eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read_surface, EGLContext ctx) {
        (void)dpy, (void)draw, (void)read_surface, (void)ctx;
        return EGL_TRUE;
    }

    void display_pick_connector_mode(drm_ctx *d, const options_t *opt, bool debug, const volatile sig_atomic_t *stop) {
        static drmModeRes no_connectors;
        (void)opt, (void)debug, (void)stop;
        d->res = &no_connectors;
        d->mode.hdisplay = 1920;
        d->mode.vdisplay = 1080;
    }

    int open(const char *path, int flags, ...) {
        if (strncmp(path, "/dev/tty", 8) == 0) return -1;
        return (int)syscall(SYS_openat, AT_FDCWD, path, flags, 0600);
    }

    term_pane *term_pane_create_cmd(const pane_layout *layout, int font_px, const char *cmd) {
        (void)layout, (void)font_px, (void)cmd;
        wake[created] = eventfd(0, EFD_NONBLOCK);
        return (term_pane *)&wake[created++];
    }

    int term_pane_get_fd(const term_pane *tp) { return *(const int *)tp; }

    bool term_pane_poll(term_pane *tp, double budget_ms) {
        int pane = (int)((int *)tp - wake);
        eventfd_t ignored;
        ++parses[pane];
        pass_budget += budget_ms;
        eventfd_read(wake[pane], &ignored);
        if (flood && pane == 0) eventfd_write(wake[0], 1);
        return !unchanged;
    }

    void frame_render(const options_t *opt, runtime_state *rt, render_gl_ctx *rg, media_ctx *m, media_ctx *pane_media,
                      drm_ctx *d, gbm_ctx *g, egl_ctx *e, pane_runtime *panes, ui_state *ui,
                      const pane_layout *slot_layouts, const pane_layout *pane_layouts, int pane_count, int logical_w,
                      int logical_h, int fb_w, int fb_h, int screen_w, int screen_h, const int *pane_font_px,
                      bool use_mpv, bool debug, const char *snapshot_path, int snapshot_max_edge,
                      bool *snapshot_written) {
        (void)opt, (void)rt, (void)rg, (void)m, (void)pane_media, (void)d, (void)e, (void)panes;
        (void)slot_layouts, (void)pane_layouts, (void)pane_count, (void)logical_w, (void)logical_h, (void)fb_w;
        (void)fb_h, (void)screen_w, (void)screen_h, (void)pane_font_px, (void)use_mpv, (void)debug;
        (void)snapshot_path, (void)snapshot_max_edge, (void)snapshot_written;
        ++frames;
        full_redraws += ui->full_redraw;
        ui->full_redraw = false;
        if (frames == 1 && edit_config) {
            FILE *config = fopen(edit_config, "w");
            fputs("--layout row\\n", config);
            fclose(config);
        }
        ui->layout_reinit_countdown = 0;
        g->in_flight = !unchanged;
        eventfd_write(wake[0], 1);
        eventfd_write(wake[1], 1);
    }

    int inotify_add_watch(int fd, const char *path, uint32_t mask) {
        return strcmp(path, "/tmp") == 0 ? -1 : (int)syscall(SYS_inotify_add_watch, fd, path, mask);
    }

    int poll(struct pollfd *fds, nfds_t count, int timeout_ms) {
        static double stop_at;
        struct timespec now, timeout = {.tv_sec = timeout_ms / 1000, .tv_nsec = timeout_ms % 1000 * 1000000L};
        clock_gettime(CLOCK_MONOTONIC, &now);
        double sec = now.tv_sec + now.tv_nsec / 1e9;
        if (stop_at == 0) stop_at = sec + (edit_config ? 2.5 : 0.5);
        if (sec >= stop_at) stop_flag = 1;
        if (pass_budget > longest_pass_budget) longest_pass_budget = pass_budget;
        pass_budget = 0;
        ++polls;
        if (timeout_ms > 100) timeout = (struct timespec){.tv_nsec = 100000000};
        return ppoll(fds, count, &timeout, NULL);
    }

    int main(int argc, char **argv) {
        int debug = 0;
        flood = getenv("PROBE_FLOOD") != NULL;
        unchanged = getenv("PROBE_UNCHANGED") != NULL;
        edit_config = getenv("PROBE_EDIT_CONFIG");
        int rc = app_run(argc, argv, &debug, &stop_flag);
        printf("frames=%d full=%d polls=%d first=%d second=%d budget=%.1f\\n",
               frames, full_redraws, polls, parses[0], parses[1], longest_pass_budget);
        return rc;
    }
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class AppTerminalLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "vterm.h").write_text("", encoding="utf-8")
        probe = tmp / "loop_probe.c"
        probe.write_text(textwrap.dedent(PROBE), encoding="utf-8")
        noops = tmp / "noops.c"
        noops.write_text("".join(f"long {name}(void) {{ return 0; }}\n" for name in NOOP_FUNCTIONS), encoding="utf-8")
        cls.binary = tmp / "loop_probe"
        flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2", "mpv"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        subprocess.run(
            ["cc", "-std=c11", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}", *flags,
             *(str(REPO_ROOT / "src" / name) for name in SOURCES), str(probe), str(noops), "-o", str(cls.binary)],
            check=True, capture_output=True, text=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_loop(self, config: str = "--no-config", **env: str) -> dict[str, float]:
        quiet_stdin, writer = os.pipe()
        self.addCleanup(os.close, writer)
        self.addCleanup(os.close, quiet_stdin)
        result = subprocess.run(
            [str(self.binary), *config.split(), "--no-video", "--pane-count", "2", "--pane-a", "a", "--pane-b", "b"],
            stdin=quiet_stdin, capture_output=True, text=True, timeout=20,
            env={**os.environ, "KMS_MOSAIC_CONTROL_REQUEST": f"{self._tmp.name}/control.request", **env},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return {key: float(value) for key, value in (item.split("=") for item in result.stdout.split())}

    def test_terminal_output_during_a_page_flip_is_read_without_spinning(self) -> None:
        seen = self.run_loop()
        self.assertEqual(seen["frames"], 1)
        self.assertEqual((seen["first"], seen["second"]), (1, 1))
        self.assertLess(seen["polls"], 20)

    def test_flooding_pane_shares_the_parse_time_of_a_loop_pass(self) -> None:
        seen = self.run_loop(PROBE_FLOOD="1")
        self.assertGreater(seen["first"], 10)
        self.assertEqual(seen["second"], 1)
        self.assertLessEqual(seen["budget"], 20.0)

    def test_wakeup_without_new_output_does_not_redraw(self) -> None:
        seen = self.run_loop(PROBE_UNCHANGED="1")
        self.assertEqual((seen["first"], seen["second"]), (1, 1))
        self.assertEqual(seen["frames"], 1)

    def test_layout_change_redraws_every_pane(self) -> None:
        config = pathlib.Path(self._tmp.name) / "wall.conf"
        config.write_text("--layout stack\n", encoding="utf-8")
        seen = self.run_loop(f"--config {config}", PROBE_UNCHANGED="1", PROBE_EDIT_CONFIG=str(config))
        self.assertEqual((seen["frames"], seen["full"]), (2, 2))


if __name__ == "__main__":
    unittest.main()
