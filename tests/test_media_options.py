import pathlib
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
BUILTIN_SCRIPTS = (
    "ytdl", "osc", "load-stats-overlay", "load-console", "load-select",
    "load-positioning", "load-commands", "load-auto-profiles",
)
PROBE = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include "media.h"

static const mpv_event_id *events;
static mpv_event_start_file started = {.playlist_entry_id = 42};
static mpv_event_end_file ended = {.reason = MPV_END_FILE_REASON_ERROR, .error = MPV_ERROR_LOADING_FAILED};

int mpv_set_option_string(mpv_handle *mpv, const char *name, const char *data) {
    (void)mpv;
    printf("%s=%s\n", name, data);
    return 0;
}

mpv_event *mpv_wait_event(mpv_handle *mpv, double timeout) {
    static mpv_event event;
    (void)mpv, (void)timeout;
    event = (mpv_event){.event_id = events ? *events : MPV_EVENT_NONE};
    if (event.event_id == MPV_EVENT_START_FILE) event.data = &started;
    if (event.event_id == MPV_EVENT_END_FILE) event.data = &ended;
    if (event.event_id != MPV_EVENT_NONE) events++;
    return &event;
}

int mpv_render_context_create(mpv_render_context **res, mpv_handle *mpv, mpv_render_param *params) {
    (void)mpv;
    *res = NULL;
    for (; params->type != MPV_RENDER_PARAM_INVALID; ++params) {
        if (params->type == MPV_RENDER_PARAM_DRM_DISPLAY_V2)
            printf("@render_fd=%d\n", ((mpv_opengl_drm_params_v2 *)params->data)->render_fd);
        if (params->type != MPV_RENDER_PARAM_OPENGL_INIT_PARAMS) continue;
        mpv_opengl_init_params *gl = params->data;
        void *(*fence)(GLenum, GLbitfield) = (void *(*)(GLenum, GLbitfield))gl->get_proc_address(NULL, "glFenceSync");
        printf("@fence=%s\n", fence ? fence(0, 0) ? "real" : "noop" : "missing");
        printf("@storage=%d\n", gl->get_proc_address(NULL, "glBufferStorage") || gl->get_proc_address(NULL, "glBufferStorageEXT"));
        printf("@other=%d\n", gl->get_proc_address(NULL, "glClear") != NULL);
    }
    return 0;
}

int mpv_get_property(mpv_handle *mpv, const char *name, mpv_format format, void *data) {
    (void)mpv, (void)name, (void)format, (void)data;
    abort();
}
char *mpv_get_property_string(mpv_handle *mpv, const char *name) { (void)mpv, (void)name; abort(); }
int mpv_command_async(mpv_handle *mpv, uint64_t id, const char **args) { (void)mpv, (void)id, (void)args; return 0; }
int mpv_command_node_async(mpv_handle *mpv, uint64_t id, mpv_node *node) { (void)mpv, (void)id, (void)node; return 0; }
const char *mpv_error_string(int error) { return error == MPV_ERROR_LOADING_FAILED ? "loading failed" : "error"; }
mpv_handle *mpv_create(void) { return (mpv_handle *)&started; }
int mpv_initialize(mpv_handle *mpv) { (void)mpv; return 0; }
int mpv_observe_property(mpv_handle *mpv, uint64_t id, const char *name, mpv_format format) { (void)mpv, (void)id, (void)name, (void)format; return 0; }
int mpv_request_log_messages(mpv_handle *mpv, const char *level) { (void)mpv, (void)level; return 0; }
void mpv_set_wakeup_callback(mpv_handle *mpv, void (*cb)(void *), void *ctx) { (void)mpv, (void)cb, (void)ctx; }
void mpv_terminate_destroy(mpv_handle *mpv) { (void)mpv; }
void mpv_render_context_set_update_callback(mpv_render_context *ctx, mpv_render_update_fn cb, void *data) { (void)ctx, (void)cb, (void)data; }
uint64_t mpv_render_context_update(mpv_render_context *ctx) { (void)ctx; return 0; }
void mpv_render_context_free(mpv_render_context *ctx) { (void)ctx; }
const GLubyte *glGetString(GLenum name) { (void)name; return NULL; }
static void *driver_function(GLenum condition, GLbitfield flags) { (void)condition, (void)flags; return &started; }
__eglMustCastToProperFunctionPointerType eglGetProcAddress(const char *name) {
    (void)name;
    return (__eglMustCastToProperFunctionPointerType)driver_function;
}

int main(int argc, char **argv) {
    options_t opt = {0};
    int debug = 0;
    if (options_parse_cli(&opt, argc, argv, &debug) != 0) return 2;
    media_decode_device none = {.path = NULL, .fd = -1};
    media_decode_device card = {.path = "/dev/dri/renderD129", .fd = 7};
    media_ctx m;
    if (!media_init_pane(&m, &opt, &opt.pane_media[0], getenv("PROBE_DEVICE") ? &card : &none, false)) return 3;
    static const mpv_event_id sequence[] = {MPV_EVENT_START_FILE, MPV_EVENT_FILE_LOADED, MPV_EVENT_END_FILE, MPV_EVENT_NONE};
    events = sequence;
    int needs_render = 0;
    media_handle_wakeup(&m, false, &needs_render);
    printf("@needs_render=%d\n", needs_render);
    media_shutdown(&m);
    options_destroy(&opt);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class MediaOptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "probe.c").write_text(PROBE, encoding="utf-8")
        cls.binary = tmp / "probe"
        flags = subprocess.run(
            ["pkg-config", "--cflags", "egl", "glesv2", "mpv"], check=True, capture_output=True, text=True,
        ).stdout.split()
        subprocess.run(
            ["cc", "-std=c11", "-g", "-fsanitize=address", f"-I{REPO_ROOT / 'src'}", *flags,
             str(REPO_ROOT / "src" / "media.c"), str(REPO_ROOT / "src" / "options.c"), str(tmp / "probe.c"),
             "-o", str(cls.binary)],
            check=True,
        )

    def settings(self, *mpv_opts: str, args: tuple[str, ...] = (), **env: str) -> dict[str, str]:
        command = [str(self.binary), "--no-config", "--pane-video", "1", "/v.mp4", *args]
        for option in mpv_opts:
            command += ["--pane-mpv-opt", "1", option]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def assert_settings(self, actual: dict[str, str], expected: dict[str, str]) -> None:
        self.assertEqual({name: actual.get(name) for name in expected}, expected)

    def test_defaults(self) -> None:
        self.assert_settings(self.settings(), {
            "vo": "libmpv", "hwdec": "vaapi", "gpu-hwdec-interop": "vaapi", "audio": "no", "aid": "no",
            "gpu-shader-cache": "yes", "keep-open": "no", "loop-playlist": "yes", "load-scripts": "no",
            **dict.fromkeys(BUILTIN_SCRIPTS, "no"),
        })

    def test_smooth_keeps_the_shader_cache(self) -> None:
        self.assert_settings(
            self.settings(args=("--smooth",)),
            {"gpu-shader-cache": "yes", "tscale": "linear", "opengl-early-flush": "yes"},
        )

    def test_user_settings_replace_the_defaults(self) -> None:
        chosen = {
            "hwdec": "no", "gpu-hwdec-interop": "drmprime", "gpu-shader-cache": "no", "keep-open": "yes",
            "video-sync": "audio", "prefetch-playlist": "no",
        }
        self.assert_settings(self.settings(*(f"{name}={value}" for name, value in chosen.items())), chosen)

    def test_one_builtin_script_can_be_turned_on_alone(self) -> None:
        self.assert_settings(self.settings("osc=yes"), {"osc": "yes", "ytdl": "no", "load-scripts": "no"})

    def test_turning_scripts_on_leaves_the_builtin_ones_alone(self) -> None:
        settings = self.settings("load-scripts=yes")
        self.assertEqual(settings["load-scripts"], "yes")
        self.assertEqual([name for name in BUILTIN_SCRIPTS if name in settings], [])

    def test_audio_stays_off(self) -> None:
        self.assert_settings(self.settings("audio=yes", "aid=1"), {"audio": "no", "aid": "no"})

    def test_decoding_uses_the_display_cards_device(self) -> None:
        self.assert_settings(
            self.settings(PROBE_DEVICE="1"), {"vaapi-device": "/dev/dri/renderD129", "@render_fd": "7"},
        )
        without = self.settings()
        self.assertNotIn("vaapi-device", without)
        self.assertNotIn("@render_fd", without)

    def test_mpv_gets_no_real_fences_or_mapped_buffers(self) -> None:
        self.assert_settings(self.settings(), {"@fence": "noop", "@storage": "0", "@other": "1"})

    def test_file_events_are_logged_and_a_loaded_file_is_drawn(self) -> None:
        log = pathlib.Path(self._tmp.name) / "mpv.log"
        settings = self.settings(args=("--pane-mpv-out", "1", str(log)))
        self.assertEqual(settings["@needs_render"], "1")
        self.assertEqual(
            [line.split("\t")[1:] for line in log.read_text(encoding="utf-8").splitlines()],
            [["event=START_FILE", "playlist_entry_id=42"], ["event=FILE_LOADED"],
             ["event=END_FILE", "reason=error", "error=loading failed"]],
        )


if __name__ == "__main__":
    unittest.main()
