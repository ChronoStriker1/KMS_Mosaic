import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
NOOP_FUNCTIONS = """
    default_config_path drmHandleEvent drmIoctl drmModeAddFB drmModeAtomicAddProperty
    drmModeAtomicAlloc drmModeAtomicCommit drmModeAtomicFree drmModeCreatePropertyBlob
    drmModeDestroyPropertyBlob drmModeFreeConnector drmModeFreeCrtc drmModeFreeResources
    drmModeSetCrtc eglDestroyContext eglDestroySurface eglMakeCurrent eglTerminate
    gbm_bo_get_format gbm_bo_get_height gbm_bo_get_stride gbm_bo_get_width
    gbm_device_destroy media_shutdown opendir panes_destroy render_gl_destroy save_config
""".split()


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class DisconnectPendingBoCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "vterm.h").write_text("", encoding="utf-8")
        probe = tmp / "probe.c"
        probe.write_text(
            textwrap.dedent(
                """
                #define _GNU_SOURCE
                #include <drm_fourcc.h>
                #include <gbm.h>
                #include <stdarg.h>
                #include <sys/eventfd.h>
                #include <sys/mman.h>
                #include "app.c"

                struct gbm_bo {
                    int locked;
                    void *user_data;
                    void (*destroy_user_data)(struct gbm_bo *, void *);
                };

                static struct gbm_bo bos[2];
                static int next_bo;
                static int added_fbs;
                static int removed_fbs;
                static int released_buffers;
                static int wait_timeout_ms;
                static int card_fd;

                struct gbm_bo *gbm_surface_lock_front_buffer(struct gbm_surface *surface) {
                    (void)surface;
                    struct gbm_bo *bo = &bos[next_bo++];
                    bo->locked = 1;
                    return bo;
                }

                void gbm_surface_release_buffer(struct gbm_surface *surface, struct gbm_bo *bo) {
                    (void)surface;
                    if (!bo || !bo->locked) __builtin_trap();
                    bo->locked = 0;
                    released_buffers++;
                }

                void gbm_surface_destroy(struct gbm_surface *surface) {
                    (void)surface;
                    for (int i = 0; i < 2; ++i) {
                        if (!bos[i].locked && bos[i].destroy_user_data) {
                            bos[i].destroy_user_data(&bos[i], bos[i].user_data);
                            bos[i].destroy_user_data = NULL;
                            bos[i].user_data = NULL;
                        }
                    }
                }

                union gbm_bo_handle gbm_bo_get_handle(struct gbm_bo *bo) {
                    (void)bo;
                    return (union gbm_bo_handle){.u32 = 1};
                }

                uint64_t gbm_bo_get_modifier(struct gbm_bo *bo) {
                    (void)bo;
                    return DRM_FORMAT_MOD_INVALID;
                }

                void *gbm_bo_get_user_data(struct gbm_bo *bo) {
                    return bo->user_data;
                }

                void gbm_bo_set_user_data(struct gbm_bo *bo, void *data,
                                          void (*destroy_fb)(struct gbm_bo *, void *)) {
                    bo->user_data = data;
                    bo->destroy_user_data = destroy_fb;
                }

                int drmModeAddFB2(int fd, uint32_t width, uint32_t height, uint32_t pixel_format,
                                  const uint32_t bo_handles[4], const uint32_t pitches[4],
                                  const uint32_t offsets[4], uint32_t *buf_id, uint32_t flags) {
                    (void)fd, (void)width, (void)height, (void)pixel_format;
                    (void)bo_handles, (void)pitches, (void)offsets, (void)flags;
                    *buf_id = (uint32_t)(100 + ++added_fbs);
                    return 0;
                }

                int drmModeRmFB(int drm_fd, uint32_t buffer_id) {
                    (void)drm_fd, (void)buffer_id;
                    removed_fbs++;
                    return 0;
                }

                int drmModePageFlip(int fd, uint32_t crtc_id, uint32_t fb_id,
                                    uint32_t flags, void *user_data) {
                    (void)fd, (void)crtc_id, (void)fb_id, (void)flags, (void)user_data;
                    return 0;
                }

                int poll(struct pollfd *fds, nfds_t nfds, int timeout_ms) {
                    (void)fds, (void)nfds;
                    wait_timeout_ms = timeout_ms;
                    return 0;
                }

                int open(const char *path, int flags, ...) {
                    (void)flags;
                    if (strncmp(path, "/dev/tty", 8) != 0) return -1;
                    fprintf(stderr, "%s card_open=%d\\n", path, fcntl(card_fd, F_GETFD) >= 0);
                    return memfd_create("tty", MFD_CLOEXEC);
                }

                int ioctl(int fd, unsigned long request, ...) {
                    va_list args;
                    va_start(args, request);
                    int value = va_arg(args, int);
                    va_end(args);
                    (void)fd;
                    const char *name = request == VT_ACTIVATE ? "activate" : request == VT_WAITACTIVE ? "wait"
                                     : request == KDSETMODE && value == KD_TEXT ? "text" : "other";
                    fprintf(stderr, "%s %d\\n", name, value);
                    return 0;
                }

                int main(int argc, char **argv) {
                    options_t opt = {0};
                    media_ctx m = {.wakeup_fd = {-1, -1}, .playlist_fifo_fd = -1};
                    render_gl_ctx rg = {0};
                    drm_ctx d = {.fd = eventfd(0, EFD_CLOEXEC), .crtc_id = 10, .conn_id = 20};
                    gbm_ctx g = {.surface = (struct gbm_surface *)&bos};
                    egl_ctx e = {.dpy = EGL_NO_DISPLAY};
                    pane_runtime panes = {0};

                    card_fd = d.fd;
                    display_drm_set_mode(&d, &g);
                    display_page_flip(&d, &g);
                    if (argc > 1) display_on_page_flip(d.fd, 1, 0, 0, &g);
                    app_cleanup(&opt, &m, NULL, &rg, &d, &g, &e, &panes);

                    printf("wait_timeout_ms=%d added_fbs=%d released_buffers=%d removed_fbs=%d bo0_locked=%d bo1_locked=%d\\n",
                           wait_timeout_ms, added_fbs, released_buffers, removed_fbs, bos[0].locked, bos[1].locked);
                    return 0;
                }
                """
            ),
            encoding="utf-8",
        )
        noops = tmp / "noops.c"
        noops.write_text("".join(f"long {name}(void) {{ return 0; }}\n" for name in NOOP_FUNCTIONS), encoding="utf-8")
        flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2", "mpv"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        cls.binary = tmp / "probe"
        subprocess.run(
            [
                "cc", "-std=c11", "-ffunction-sections", "-Wl,--gc-sections",
                f"-I{tmp}", f"-I{REPO_ROOT / 'src'}", *flags,
                str(probe), str(REPO_ROOT / "src" / "display.c"), str(noops), "-o", str(cls.binary),
            ],
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_completed_flip_releases_each_buffer_once(self) -> None:
        result = subprocess.run([str(self.binary), "complete"], check=True, capture_output=True, text=True, timeout=5)
        self.assertEqual(
            result.stdout.strip(),
            "wait_timeout_ms=0 added_fbs=2 released_buffers=2 removed_fbs=2 bo0_locked=0 bo1_locked=0",
        )

    def test_console_comes_back_after_the_display_is_released(self) -> None:
        result = subprocess.run([str(self.binary), "complete"], check=True, capture_output=True, text=True, timeout=5)
        self.assertEqual(
            result.stderr.splitlines(),
            ["/dev/tty0 card_open=0", "activate 1", "wait 1", "/dev/tty1 card_open=0", "text 0"],
        )

    def test_disconnect_flip_timeout_releases_both_current_and_pending_gbm_buffers(self) -> None:
        result = subprocess.run([str(self.binary)], check=True, capture_output=True, text=True, timeout=5)
        self.assertEqual(
            result.stdout.strip(),
            "wait_timeout_ms=1000 added_fbs=2 released_buffers=2 removed_fbs=2 bo0_locked=0 bo1_locked=0",
        )


if __name__ == "__main__":
    unittest.main()
