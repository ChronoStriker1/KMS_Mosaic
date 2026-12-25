import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

PROBE = r"""
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include "media.h"

static int outstanding;

static int accept_command(void) {
    if (outstanding >= 1000) return MPV_ERROR_EVENT_QUEUE_FULL;
    outstanding++;
    return 0;
}

int mpv_command_async(mpv_handle *mpv, uint64_t id, const char **args) {
    (void)mpv, (void)id;
    int rc = accept_command();
    if (rc < 0) return rc;
    for (int i = 0; args[i]; ++i) printf(i ? " %s" : "%s", args[i]);
    printf("\n");
    return 0;
}

int mpv_command_node_async(mpv_handle *mpv, uint64_t id, mpv_node *node) {
    (void)mpv, (void)id;
    mpv_node_list *list = node->u.list;
    if (node->format == MPV_FORMAT_NODE_ARRAY && list->num > 3 && list->values[3].format == MPV_FORMAT_NODE_MAP)
        return MPV_ERROR_INVALID_PARAMETER;
    for (int i = 0; i < list->num; ++i)
        if (list->values[i].format == MPV_FORMAT_STRING && strstr(list->values[i].u.string, "refuse-me"))
            return MPV_ERROR_INVALID_PARAMETER;
    int rc = accept_command();
    if (rc < 0) return rc;
    for (int i = 0; i < list->num; ++i) {
        mpv_node *value = &list->values[i];
        if (i) printf(" ");
        if (value->format == MPV_FORMAT_STRING) {
            if (node->format != MPV_FORMAT_NODE_MAP || strcmp(list->keys[i], "name") == 0 ||
                strcmp(list->keys[i], "url") == 0 || strcmp(list->keys[i], "flags") == 0)
                printf("%s", value->u.string);
            continue;
        }
        for (int j = 0; j < value->u.list->num; ++j)
            printf(j ? " %s=%s" : "%s=%s", value->u.list->keys[j], value->u.list->values[j].u.string);
    }
    printf("\n");
    return 0;
}

mpv_event *mpv_wait_event(mpv_handle *mpv, double timeout) {
    static mpv_event event;
    (void)mpv, (void)timeout;
    event.event_id = outstanding ? MPV_EVENT_COMMAND_REPLY : MPV_EVENT_NONE;
    if (outstanding) outstanding--;
    return &event;
}

const char *mpv_error_string(int error) { return error == MPV_ERROR_INVALID_PARAMETER ? "invalid parameter" : "error"; }
mpv_handle *mpv_create(void) { return (mpv_handle *)&outstanding; }
int mpv_initialize(mpv_handle *mpv) { (void)mpv; return 0; }
int mpv_set_option_string(mpv_handle *mpv, const char *name, const char *data) { (void)mpv, (void)name, (void)data; return 0; }
int mpv_observe_property(mpv_handle *mpv, uint64_t id, const char *name, mpv_format format) { (void)mpv, (void)id, (void)name, (void)format; return 0; }
int mpv_request_log_messages(mpv_handle *mpv, const char *level) { (void)mpv, (void)level; return 0; }
void mpv_set_wakeup_callback(mpv_handle *mpv, void (*cb)(void *), void *ctx) { (void)mpv, (void)cb, (void)ctx; }
void mpv_terminate_destroy(mpv_handle *mpv) { (void)mpv; }
int mpv_render_context_create(mpv_render_context **res, mpv_handle *mpv, mpv_render_param *params) { (void)mpv, (void)params; *res = NULL; return 0; }
void mpv_render_context_set_update_callback(mpv_render_context *ctx, mpv_render_update_fn cb, void *data) { (void)ctx, (void)cb, (void)data; }
uint64_t mpv_render_context_update(mpv_render_context *ctx) { (void)ctx; return 0; }
void mpv_render_context_free(mpv_render_context *ctx) { (void)ctx; }
const GLubyte *glGetString(GLenum name) { (void)name; return NULL; }
__eglMustCastToProperFunctionPointerType eglGetProcAddress(const char *name) { (void)name; return NULL; }

int main(int argc, char **argv) {
    int count = atoi(argv[1]);
    int wakeups = atoi(argv[2]);
    static video_item videos[20000];
    static const char *video_opts[] = {"start=5", "sub-font= Noto Sans"};
    static char paths[20000][32];
    for (int i = 0; i < count; ++i) {
        snprintf(paths[i], sizeof(paths[i]), "/v/%d", i);
        videos[i].path = paths[i];
    }
    pane_media_config pane = {.enabled = true, .videos = videos, .video_count = count,
                              .video_rotate = -1, .playlist_fifo = argc > 3 ? argv[3] : NULL};
    options_t opt = {.video_rotate = -1, .shuffle = getenv("PROBE_SHUFFLE") != NULL};
    if (getenv("PROBE_OPTS")) {
        videos[1].opts = video_opts;
        videos[1].nopts = 2;
    }
    if (getenv("PROBE_REFUSE")) strcpy(paths[1], "/v/refuse-me");
    if (getenv("PROBE_EXT")) {
        pane.videos = NULL;
        pane.video_count = 0;
        pane.playlist_ext = getenv("PROBE_EXT");
    }
    media_decode_device decode = {.path = NULL, .fd = -1};
    media_ctx m;
    if (!media_should_use_pane(&pane) && !pane.playlist_fifo) return 2;
    pane.enabled = true;
    if (!media_init_pane(&m, &opt, &pane, &decode, false)) return 3;
    if (argc > 3) {
        int writer = open(argv[3], O_WRONLY | O_NONBLOCK);
        const char *lines = getenv("PROBE_FIFO_TEXT");
        if (!lines) lines = "# note\n/fifo/a\n/fifo/b| start = 7 , volume=0\n";
        if (writer < 0 || write(writer, lines, strlen(lines)) < 0) return 4;
        char buffer[1024];
        int used = 0;
        for (int pass = 0; pass < 4; ++pass) media_handle_playlist_fifo(&m, buffer, &used);
        close(writer);
    }
    int needs_render = 0;
    for (int i = 0; i < wakeups; ++i) media_handle_wakeup(&m, false, &needs_render);
    media_shutdown(&m);
    return 0;
}
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class MediaPlaylistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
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

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_probe(self, count: int, wakeups: int = 40, fifo: bool = False, **env: str) -> subprocess.CompletedProcess:
        args = [str(self.binary), str(count), str(wakeups)]
        if fifo:
            path = pathlib.Path(self._tmp.name) / f"fifo-{count}-{len(env)}"
            args.append(str(path))
        result = subprocess.run(args, capture_output=True, text=True, timeout=60, env={**os.environ, **env})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_long_inline_playlists_load_completely_and_in_order(self) -> None:
        for count, last in ((999, "/v/998"), (1000, "/v/999"), (1001, "/v/1000"), (10000, "/v/9999")):
            with self.subTest(count=count):
                lines = self.run_probe(count).stdout.splitlines()
                self.assertEqual(len(lines), count)
                self.assertEqual(lines[0], "loadfile /v/0 replace")
                self.assertEqual(lines[-1], f"loadfile {last} append")
                self.assertEqual([int(line.split()[1][3:]) for line in lines], list(range(count)))

    def test_shuffle_is_sent_once_after_the_whole_list(self) -> None:
        lines = self.run_probe(10000, PROBE_SHUFFLE="1").stdout.splitlines()
        self.assertEqual(len(lines), 10001)
        self.assertEqual(lines.index("playlist-shuffle"), 10000)

    def test_entries_from_the_fifo_wait_behind_a_list_that_is_still_loading(self) -> None:
        lines = self.run_probe(2500, fifo=True, PROBE_SHUFFLE="1").stdout.splitlines()
        self.assertEqual(
            lines[2499:],
            ["loadfile /v/2499 append", "playlist-shuffle", "loadfile /fifo/a append-play",
             "loadfile /fifo/b append-play start=7 volume=0"],
        )

    def test_long_extended_playlist_file_loads_completely(self) -> None:
        playlist = pathlib.Path(self._tmp.name) / "list.txt"
        playlist.write_text("# header\n\n" + "".join(f"/e/{i}|start=1\n" for i in range(2500)), encoding="utf-8")
        lines = self.run_probe(0, PROBE_EXT=str(playlist)).stdout.splitlines()
        self.assertEqual(len(lines), 2500)
        self.assertEqual(lines[0], "loadfile /e/0 append-play start=1")
        self.assertEqual(lines[-1], "loadfile /e/2499 append-play start=1")

    def test_overlong_fifo_line_does_not_jam_subsequent_entries(self) -> None:
        overlong = ("a" * 1200) + "\n/fifo/after\n"
        lines = self.run_probe(1, fifo=True, PROBE_FIFO_TEXT=overlong).stdout.splitlines()
        self.assertIn("loadfile /fifo/after append-play", lines)

    def test_a_video_with_its_own_options_is_accepted(self) -> None:
        lines = self.run_probe(3, PROBE_OPTS="1").stdout.splitlines()
        self.assertEqual(
            lines,
            ["loadfile /v/0 replace", "loadfile /v/1 append start=5 sub-font= Noto Sans", "loadfile /v/2 append"],
        )

    def test_a_refused_entry_is_reported_and_does_not_stop_the_rest(self) -> None:
        result = self.run_probe(1500, PROBE_REFUSE="1")
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1499)
        self.assertEqual(lines[1], "loadfile /v/2 append")
        self.assertEqual(result.stderr.count("warning: mpv refused a playlist command: invalid parameter"), 1)

    def test_shutdown_while_still_loading_frees_what_was_not_sent(self) -> None:
        lines = self.run_probe(10000, wakeups=2, PROBE_OPTS="1").stdout.splitlines()
        self.assertEqual(len(lines), 3000)


if __name__ == "__main__":
    unittest.main()
