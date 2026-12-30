import pathlib
import subprocess
import tempfile
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = r"""
#include "display.c"

struct gbm_bo { uint32_t handle; void *data; void (*destroy)(struct gbm_bo *, void *); };

static struct gbm_bo bos[2] = {{.handle = 1}, {.handle = 2}};
static int locked, atomic_result;
static void *flip_data;

static void event(const char *text) { printf("%s ", text); }

struct gbm_bo *gbm_surface_lock_front_buffer(struct gbm_surface *surface) { (void)surface; return &bos[locked++ % 2]; }
void gbm_surface_release_buffer(struct gbm_surface *surface, struct gbm_bo *bo) { (void)surface; printf("release%u ", bo->handle); }
union gbm_bo_handle gbm_bo_get_handle(struct gbm_bo *bo) { return (union gbm_bo_handle){.u32 = bo->handle}; }
uint64_t gbm_bo_get_modifier(struct gbm_bo *bo) { (void)bo; return DRM_FORMAT_MOD_INVALID; }
uint32_t gbm_bo_get_width(struct gbm_bo *bo) { (void)bo; return 1920; }
uint32_t gbm_bo_get_height(struct gbm_bo *bo) { (void)bo; return 1080; }
uint32_t gbm_bo_get_stride(struct gbm_bo *bo) { (void)bo; return 7680; }
uint32_t gbm_bo_get_format(struct gbm_bo *bo) { (void)bo; return GBM_FORMAT_XRGB8888; }
void *gbm_bo_get_user_data(struct gbm_bo *bo) { return bo->data; }
void gbm_bo_set_user_data(struct gbm_bo *bo, void *data, void (*destroy)(struct gbm_bo *, void *)) { bo->data = data; bo->destroy = destroy; }

int drmModeAddFB2(int fd, uint32_t w, uint32_t h, uint32_t format, const uint32_t handles[4], const uint32_t pitches[4],
                  const uint32_t offsets[4], uint32_t *id, uint32_t flags) {
    (void)fd, (void)w, (void)h, (void)format, (void)pitches, (void)offsets, (void)flags;
    printf("addfb%u ", handles[0]);
    *id = 100 + handles[0];
    return 0;
}
int drmModeRmFB(int fd, uint32_t id) { (void)fd; printf("rmfb%u ", id); return 0; }
int drmModeSetCrtc(int fd, uint32_t crtc, uint32_t buffer, uint32_t x, uint32_t y, uint32_t *connectors, int count, drmModeModeInfoPtr mode) {
    (void)fd, (void)crtc, (void)buffer, (void)x, (void)y, (void)connectors, (void)count, (void)mode;
    event("modeset");
    return 0;
}
int drmModePageFlip(int fd, uint32_t crtc, uint32_t fb, uint32_t flags, void *data) {
    (void)fd, (void)crtc;
    printf("flip%u%s ", fb, flags & DRM_MODE_PAGE_FLIP_EVENT ? "+event" : "");
    flip_data = data;
    return 0;
}
drmModeAtomicReqPtr drmModeAtomicAlloc(void) { return (drmModeAtomicReqPtr)&locked; }
void drmModeAtomicFree(drmModeAtomicReqPtr req) { (void)req; }
int drmModeAtomicAddProperty(drmModeAtomicReqPtr req, uint32_t object, uint32_t property, uint64_t value) {
    (void)req, (void)object, (void)property, (void)value;
    return 1;
}
int drmModeAtomicCommit(int fd, drmModeAtomicReqPtr req, uint32_t flags, void *data) {
    (void)fd, (void)req;
    printf("commit%s%s ", flags & DRM_MODE_ATOMIC_NONBLOCK ? "+nonblock" : "", flags & DRM_MODE_PAGE_FLIP_EVENT ? "+event" : "");
    flip_data = data;
    return atomic_result;
}
int poll(struct pollfd *fds, nfds_t count, int timeout) { (void)count, (void)timeout; fds[0].revents = POLLIN; return 1; }
int drmHandleEvent(int fd, drmEventContextPtr context) { context->page_flip_handler(fd, 0, 0, 0, flip_data); return 0; }

int main(int argc, char **argv) {
    (void)argc;
    drm_ctx d = {.fd = 3, .crtc_id = 10};
    gbm_ctx g = {.surface = (struct gbm_surface *)&bos};
    d.atomic.enabled = argv[1][0] != 'l';
    d.atomic.nonblock = argv[1][0] == 'n';
    if (argv[1][0] == 'f') atomic_result = -1;
    for (int frame = 0; frame < 3; ++frame) {
        display_page_flip(&d, &g);
        display_page_flip(&d, &g);
        event(g.in_flight ? "waiting" : "shown");
        if (g.in_flight) display_wait_for_page_flip(&d, &g, 1000);
        event(g.in_flight ? "stuck |" : "|");
    }
    return 0;
}
"""
EGL_PROBE = r"""
#include "display.c"
EGLDisplay eglGetPlatformDisplay(EGLenum platform, void *native, const EGLAttrib *attributes) {
    (void)attributes;
    printf("platform=%s device=%p\n", platform == EGL_PLATFORM_GBM_KHR ? "gbm" : "other", native);
    exit(0);
}
EGLDisplay eglGetDisplay(EGLNativeDisplayType native) { (void)native; puts("guessed"); exit(0); }
int main(void) {
    egl_ctx e = {0};
    gbm_ctx g = {.dev = (struct gbm_device *)0x1234};
    display_egl_init(&e, &g, false);
    return 1;
}
"""


class DrmPageFlipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2"], check=True, capture_output=True, text=True,
        ).stdout.split()

    def build(self, name: str, source: str) -> str:
        binary = pathlib.Path(self._tmp.name) / name
        if not binary.exists():
            probe = binary.with_suffix(".c")
            probe.write_text(source, encoding="utf-8")
            subprocess.run(
                ["cc", "-std=c11", "-O1", "-ffunction-sections", "-Wl,--gc-sections",
                 f"-I{REPO_ROOT / 'src'}", *self.flags, str(probe), "-o", str(binary)],
                check=True,
            )
        return str(binary)

    def frames(self, mode: str) -> list[str]:
        output = subprocess.run(
            [self.build("flip", PROBE), mode], check=True, capture_output=True, text=True, timeout=10,
        ).stdout
        return [frame.strip() for frame in output.split("|")[:3]]

    def test_legacy_frames_flip_once_each_and_reuse_their_framebuffers(self) -> None:
        self.assertEqual(self.frames("legacy"), [
            "addfb1 flip101+event waiting",
            "addfb2 flip102+event waiting release1",
            "flip101+event waiting release2",
        ])

    def test_nonblocking_atomic_frames_wait_for_the_flip_event(self) -> None:
        self.assertEqual(self.frames("nonblock"), [
            "addfb1 commit+nonblock+event waiting",
            "addfb2 commit+nonblock+event waiting release1",
            "commit+nonblock+event waiting release2",
        ])

    def test_refused_atomic_commit_falls_back_to_legacy_flips(self) -> None:
        self.assertEqual(self.frames("fallback"), [
            "addfb1 commit flip101+event waiting",
            "addfb2 flip102+event waiting release1",
            "flip101+event waiting release2",
        ])

    def test_egl_display_is_requested_for_the_gbm_device(self) -> None:
        output = subprocess.run(
            [self.build("egl", EGL_PROBE)], check=True, capture_output=True, text=True, timeout=10,
        ).stdout
        self.assertEqual(output.strip(), "platform=gbm device=0x1234")


if __name__ == "__main__":
    unittest.main()
