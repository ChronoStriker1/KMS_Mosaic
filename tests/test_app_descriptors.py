import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
STDIN_TEXT = "not for the compositor\n"
SOURCES = ("app.c", "media.c", "runtime.c", "options.c", "layout.c", "ui.c")
NOOP_FUNCTIONS = """
    display_connector_monitor_name display_conn_type_str display_drm_set_mode display_egl_init
    display_gbm_init display_on_page_flip display_preflight_expect_dri_driver
    display_preflight_expect_dri_driver_diag display_wait_for_master display_wait_for_page_flip
    display_warn_if_missing_dri
    drmHandleEvent drmModeFreeConnector drmModeFreeCrtc drmModeFreeResources
    drmModeGetConnector drmModeSetCrtc display_page_flip
    eglDestroyContext eglDestroySurface eglGetProcAddress eglSwapBuffers eglTerminate
    gbm_device_destroy gbm_surface_destroy gbm_surface_release_buffer
    glBindFramebuffer glFinish glGetString glViewport
    mpv_command_async mpv_error_string mpv_initialize mpv_observe_property
    mpv_render_context_free
    mpv_request_log_messages mpv_terminate_destroy mpv_wait_event
    panes_apply_layout_mode_alpha panes_compute_font_sizes panes_create panes_destroy panes_get_term
    render_gl_blit_rt_to_screen render_gl_clear_color render_gl_destroy render_gl_ensure_rt
    term_pane_poll term_pane_respawn term_pane_set_font_path opendir
""".split()


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class AppDescriptorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "vterm.h").write_text("", encoding="utf-8")
        probe = tmp / "app_probe.c"
        probe.write_text(
            textwrap.dedent(
                """
                #define _GNU_SOURCE
                #include <fcntl.h>
                #include <poll.h>
                #include <signal.h>
                #include <stdio.h>
                #include <stdlib.h>
                #include <string.h>
                #include <sys/eventfd.h>
                #include <sys/stat.h>
                #include <sys/syscall.h>
                #include <unistd.h>
                #include "app.h"
                #include "edid.h"
                #include "frame.h"
                #include "options.h"
                #include "display.h"

                static volatile sig_atomic_t stop_flag;
                static int polls;
                static int polled_fd0;
                static int renders;
                static int mpv_updates;
                static int pane0_enabled;
                static int picked_connector;
                static int tty_opens;
                static int card_fd;
                static int display_card_fd = -1;
                static drmModeRes no_connectors;
                static void (*saved_wakeup_cb)(void *);
                static void *saved_wakeup_ctx;
                static mpv_render_update_fn saved_update_cb;
                static void *saved_update_ctx;

                int display_open_drm_card(void) { return card_fd = eventfd(0, 0); }
                bool panes_init_runtime(pane_runtime *panes, int pane_count) { (void)panes, (void)pane_count; return true; }
                int term_pane_get_fd(const term_pane *tp) { (void)tp; return -1; }
                char *drmGetRenderDeviceNameFromFd(int fd) {
                    display_card_fd = fd;
                    return strdup("/dev/null");
                }

                int mpv_set_option_string(mpv_handle *mpv, const char *name, const char *value) {
                    (void)mpv;
                    if (strcmp(name, "vaapi-device") == 0) printf("decode_device=%s\\n", value);
                    return 0;
                }

                mpv_handle *mpv_create(void) { return (mpv_handle *)&polls; }

                int mpv_render_context_create(mpv_render_context **res, mpv_handle *mpv, mpv_render_param *params) {
                    (void)mpv;
                    for (; params->type != MPV_RENDER_PARAM_INVALID; ++params) {
                        if (params->type != MPV_RENDER_PARAM_DRM_DISPLAY_V2) continue;
                        struct stat device, expected;
                        fstat(((mpv_opengl_drm_params_v2 *)params->data)->render_fd, &device);
                        stat("/dev/null", &expected);
                        printf("render_node_opened=%d\\n", device.st_rdev == expected.st_rdev);
                    }
                    *res = (mpv_render_context *)&polls;
                    return 0;
                }

                void mpv_set_wakeup_callback(mpv_handle *mpv, void (*cb)(void *), void *d) {
                    (void)mpv;
                    saved_wakeup_cb = cb;
                    saved_wakeup_ctx = d;
                }

                void mpv_render_context_set_update_callback(mpv_render_context *ctx, mpv_render_update_fn cb, void *d) {
                    (void)ctx;
                    saved_update_cb = cb;
                    saved_update_ctx = d;
                }

                uint64_t mpv_render_context_update(mpv_render_context *ctx) {
                    (void)ctx;
                    mpv_updates++;
                    return getenv("PROBE_MPV_WAKEUPS") ? MPV_RENDER_UPDATE_FRAME : 0;
                }

                void frame_render(const options_t *opt, runtime_state *rt, render_gl_ctx *rg, media_ctx *m,
                                  media_ctx *pane_media, drm_ctx *d, gbm_ctx *g, egl_ctx *e, pane_runtime *panes,
                                  ui_state *ui, const pane_layout *slot_layouts, const pane_layout *pane_layouts,
                                  int pane_count, int logical_w, int logical_h, int fb_w, int fb_h, int screen_w,
                                  int screen_h, const int *pane_font_px, bool use_mpv, bool debug,
                                  const char *snapshot_path, int snapshot_max_edge, bool *snapshot_written) {
                    (void)rt, (void)rg, (void)m, (void)pane_media, (void)d, (void)g, (void)e, (void)panes;
                    (void)slot_layouts, (void)pane_layouts, (void)pane_count, (void)logical_w;
                    (void)logical_h, (void)fb_w, (void)fb_h, (void)screen_w, (void)screen_h, (void)pane_font_px;
                    (void)use_mpv, (void)debug, (void)snapshot_path, (void)snapshot_max_edge, (void)snapshot_written;
                    if (ui && ui->layout_reinit_countdown > 0) ui->layout_reinit_countdown--;
                    renders++;
                    if (opt && opt->pane_media && opt->pane_count > 0) pane0_enabled = opt->pane_media[0].enabled ? 1 : 0;
                }

                EGLBoolean eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read_surface, EGLContext ctx) {
                    (void)dpy, (void)draw, (void)read_surface, (void)ctx;
                    return EGL_TRUE;
                }

                drmModeRes *drmModeGetResources(int fd) {
                    (void)fd;
                    return &no_connectors;
                }

                void display_pick_connector_mode(drm_ctx *d, const options_t *opt, bool debug,
                                                 const volatile sig_atomic_t *stop) {
                    (void)opt, (void)debug, (void)stop;
                    picked_connector++;
                    d->res = &no_connectors;
                }

                int mpv_command_node_async(mpv_handle *mpv, uint64_t id, mpv_node *node) {
                    (void)id;
                    mpv_node *values = node->u.list->values;
                    if (mpv && strcmp(values[0].u.string, "loadfile") == 0) printf("loadfile=%s\\n", values[1].u.string);
                    return 0;
                }

                int open(const char *path, int flags, ...) {
                    if (strncmp(path, "/dev/tty", 8) == 0) {
                        tty_opens++;
                        return -1;
                    }
                    return (int)syscall(SYS_openat, AT_FDCWD, path, flags, 0600);
                }

                static void write_fifo(const char *line) {
                    const char *path = getenv("PROBE_FIFO");
                    int fd = path ? open(path, O_WRONLY | O_NONBLOCK) : -1;
                    if (fd < 0) return;
                    if (write(fd, line, strlen(line)) < 0) perror("fifo write");
                    close(fd);
                }

                int poll(struct pollfd *fds, nfds_t count, int timeout_ms) {
                    struct timespec timeout = {.tv_nsec = timeout_ms > 0 ? 1000000 : 0};
                    for (nfds_t i = 0; i < count; ++i) polled_fd0 |= fds[i].fd == 0;
                    ++polls;
                    if (getenv("PROBE_MPV_WAKEUPS") && (polls == 5 || polls == 7 || polls == 9)) {
                        if (saved_update_cb) saved_update_cb(saved_update_ctx);
                        if (saved_wakeup_cb) saved_wakeup_cb(saved_wakeup_ctx);
                    }
                    if (polls == 2) write_fifo("first.mp4\\n");
                    if (polls == 6) write_fifo("second.mp4\\n");
                    if (polls == 10) stop_flag = 1;
                    return ppoll(fds, count, &timeout, NULL);
                }

                int main(int argc, char **argv) {
                    int debug = 0;
                    char left[256];
                    int rc = app_run(argc, argv, &debug, &stop_flag);
                    ssize_t n = read(0, left, sizeof(left) - 1);
                    printf("polls=%d\\npolled_fd0=%d\\nrenders=%d\\nmpv_updates=%d\\npane0_enabled=%d\\npicked_connector=%d\\ntty_opens=%d\\n",
                           polls, polled_fd0, renders, mpv_updates, pane0_enabled, picked_connector, tty_opens);
                    printf("decodes_on_display_card=%d\\n", card_fd == display_card_fd);
                    printf("stdin=%.*s", n > 0 ? (int)n : 0, left);
                    return rc;
                }
                """
            ),
            encoding="utf-8",
        )
        noops = tmp / "noops.c"
        noops.write_text("".join(f"long {name}(void) {{ return 0; }}\n" for name in NOOP_FUNCTIONS), encoding="utf-8")
        cls.binary = tmp / "app_probe"
        flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2", "mpv"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        subprocess.run(
            ["cc", "-std=c11", "-Wall", "-Wextra", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}", *flags,
             *(str(REPO_ROOT / "src" / name) for name in SOURCES), str(probe), str(noops), "-o", str(cls.binary)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_app(self, *args: str, fifo: pathlib.Path | None = None, extra_env: dict[str, str] | None = None) -> list[str]:
        env = {**os.environ, "KMS_MOSAIC_CONTROL_REQUEST": f"{self._tmp.name}/control.request"}
        if fifo:
            env["PROBE_FIFO"] = str(fifo)
        if extra_env:
            env.update(extra_env)
        read_end, write_end = os.pipe()
        with open(write_end, "w", encoding="utf-8") as writer:
            writer.write(STDIN_TEXT)
        with open(read_end, encoding="utf-8") as stdin:
            result = subprocess.run(
                [str(self.binary), "--no-config", *args],
                stdin=stdin, capture_output=True, text=True, timeout=20, env=env,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.splitlines()

    def assert_stdin_untouched(self, output: list[str]) -> None:
        self.assertIn("polled_fd0=0", output)
        self.assertEqual(output[-1], "stdin=not for the compositor")

    def test_terminal_panes_leave_stdin_alone(self) -> None:
        output = self.run_app("--no-video", "--pane-count", "3")
        self.assertIn("polls=10", output)
        self.assert_stdin_untouched(output)

    def test_pane_playlist_fifo_accepts_entries_from_each_new_writer(self) -> None:
        fifo = pathlib.Path(self._tmp.name) / "pane.fifo"
        output = self.run_app(
            "--pane-count", "2", "--pane-video", "2", "start.mp4", "--pane-playlist-fifo", "2", str(fifo), fifo=fifo,
        )
        loaded = [line for line in output if line.startswith("loadfile=")]
        self.assertEqual(loaded, ["loadfile=start.mp4", "loadfile=first.mp4", "loadfile=second.mp4"])
        self.assert_stdin_untouched(output)

    def test_legacy_root_video_leaves_stdin_alone(self) -> None:
        output = self.run_app("--pane-count", "1", "--video", "start.mp4")
        self.assertIn("loadfile=start.mp4", output)
        self.assert_stdin_untouched(output)

    def test_legacy_root_video_receives_mpv_wakeups_and_marks_pane_zero_media(self) -> None:
        output = self.run_app("--video", "start.mp4", extra_env={"PROBE_MPV_WAKEUPS": "1"})
        self.assertIn("loadfile=start.mp4", output)
        self.assertIn("pane0_enabled=1", output)
        self.assertIn("mpv_updates=3", output)
        self.assertIn("renders=6", output)
        self.assert_stdin_untouched(output)

    def test_every_video_is_decoded_by_the_card_that_drives_the_display(self) -> None:
        for args in (("--pane-count", "2", "--pane-video", "2", "start.mp4"), ("--video", "start.mp4")):
            with self.subTest(args=args):
                output = self.run_app(*args)
                self.assertIn("decode_device=/dev/null", output)
                self.assertIn("render_node_opened=1", output)
                self.assertIn("decodes_on_display_card=1", output)

    def test_listing_connectors_leaves_stdin_alone(self) -> None:
        output = self.run_app("--connector", "monitor:MISSING", "--list-connectors")
        self.assertIn("picked_connector=0", output)
        self.assertIn("tty_opens=0", output)
        self.assert_stdin_untouched(output)

    def test_invalid_options_exit_nonzero_while_help_exits_zero(self) -> None:
        env = {**os.environ, "KMS_MOSAIC_CONTROL_REQUEST": f"{self._tmp.name}/control.request"}
        bad = subprocess.run([str(self.binary), "--no-config", "--pane-count", "100"], capture_output=True, text=True, timeout=10, env=env)
        self.assertNotEqual(bad.returncode, 0)
        help_res = subprocess.run([str(self.binary), "--no-config", "--help"], capture_output=True, text=True, timeout=10, env=env)
        self.assertEqual(help_res.returncode, 0)


if __name__ == "__main__":
    unittest.main()
