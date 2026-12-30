import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from config_cases import random_configs, smallest_failure  # noqa: E402


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = r"""
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "options.h"

#define NUMBER(field) fprintf(out, #field "=%d\n", (int)o->field)
#define TEXT(field) text(out, #field, o->field)

static void text(FILE *out, const char *name, const char *value) {
    fprintf(out, value ? "%s=<%s>\n" : "%s unset\n", name, value);
}

static char *describe(const options_t *o) {
    char *result = NULL;
    size_t size = 0;
    FILE *out = open_memstream(&result, &size);
    NUMBER(mode_w); NUMBER(mode_h); NUMBER(mode_hz); NUMBER(rotation); NUMBER(font_px); NUMBER(right_frac_pct);
    NUMBER(pane_split_pct); NUMBER(video_frac_pct); NUMBER(pane_count); NUMBER(no_video); NUMBER(no_panes);
    NUMBER(visibility_mode); NUMBER(loop_playlist); NUMBER(shuffle); NUMBER(show_osd); NUMBER(osd_pane);
    NUMBER(video_rotate); NUMBER(smooth); NUMBER(atomic_nonblock); NUMBER(gl_finish); NUMBER(use_atomic);
    NUMBER(layout_mode); NUMBER(fs_cycle_sec); NUMBER(fullscreen_pane); NUMBER(fullscreen_cycle);
    NUMBER(transition_ms); NUMBER(roles_set);
    fprintf(out, "loop_one_file=%d\n", o->loop_file || o->loop_flag);
    TEXT(connector_opt); TEXT(font_path); TEXT(split_tree_spec); TEXT(panscan); TEXT(playlist_path);
    TEXT(playlist_ext); TEXT(playlist_fifo); TEXT(mpv_out_path);
    for (int i = 0; o->roles_set && i < o->pane_count; ++i) fprintf(out, "role%d=%d\n", i, o->roles[i]);
    for (int i = 0; i < o->n_mpv_opts; ++i) text(out, "mpv_opt", o->mpv_opts[i]);
    for (int i = 0; i < o->video_count; ++i) {
        text(out, "video", o->videos[i].path);
        for (int k = 0; k < o->videos[i].nopts; ++k) text(out, "video_opt", o->videos[i].opts[k]);
    }
    for (int i = 0; i < o->pane_count; ++i) {
        const pane_media_config *pane = &o->pane_media[i];
        fprintf(out, "pane %d media=%d rotate=%d watchdog=%d\n", i + 1, pane->enabled, pane->video_rotate, pane->watchdog_sec);
        text(out, "command", o->pane_cmds[i]);
        text(out, "playlist", pane->playlist_path);
        text(out, "playlist_ext", pane->playlist_ext);
        text(out, "playlist_fifo", pane->playlist_fifo);
        text(out, "mpv_out", pane->mpv_out_path);
        text(out, "panscan", pane->panscan);
        text(out, "sync_group", pane->sync_group && *pane->sync_group ? pane->sync_group : NULL);
        for (int k = 0; k < pane->video_count; ++k) text(out, "video", pane->videos[k].path);
        for (int k = 0; k < pane->n_mpv_opts; ++k) text(out, "mpv_opt", pane->mpv_opts[k]);
    }
    fclose(out);
    return result;
}

int main(int argc, char **argv) {
    (void)argc;
    int count = 0;
    while (scanf("%d", &count) == 1) {
        getchar();
        char **args = calloc((size_t)count + 3, sizeof(*args));
        args[0] = strdup("kms_mosaic");
        args[1] = strdup("--no-config");
        for (int i = 0; i < count; ++i) {
            size_t size = 0;
            args[i + 2] = NULL;
            if (getdelim(&args[i + 2], &size, '\0', stdin) < 0) return 2;
        }
        int debug = 0;
        options_t first = {0}, second = {0};
        if (options_parse_cli(&first, count + 2, args, &debug) != 0) return 3;
        save_config(&first, argv[1]);
        char *reload[] = {"kms_mosaic", "--config", argv[1], NULL};
        if (options_parse_cli(&second, 3, reload, &debug) != 0) return 4;
        char *before = describe(&first), *after = describe(&second);
        puts(strcmp(before, after) == 0 ? "same" : "changed");
        free(before);
        free(after);
        options_destroy(&first);
        options_destroy(&second);
        for (int i = 0; i < count + 2; ++i) free(args[i]);
        free(args);
    }
    return 0;
}
"""


class OptionsRoundTripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = pathlib.Path(cls._tmp.name)
        (cls.tmp / "mpv").mkdir()
        (cls.tmp / "mpv" / "client.h").write_text("typedef struct mpv_handle mpv_handle;\n", encoding="utf-8")
        (cls.tmp / "probe.c").write_text(PROBE, encoding="utf-8")
        subprocess.run(
            ["cc", "-std=c11", "-g", "-O1", "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
             f"-I{cls.tmp}", f"-I{REPO_ROOT / 'src'}", str(REPO_ROOT / "src" / "options.c"),
             str(cls.tmp / "probe.c"), "-o", str(cls.tmp / "probe")],
            check=True,
        )

    def changed(self, configs) -> list[bool]:
        stdin = b""
        for config in configs:
            args = [arg for option in config for arg in option]
            stdin += f"{len(args)}\n".encode() + b"".join(arg.encode() + b"\0" for arg in args)
        result = subprocess.run(
            [str(self.tmp / "probe"), str(self.tmp / "saved.conf")], input=stdin, capture_output=True, timeout=60,
            env={**os.environ, "ASAN_OPTIONS": "detect_leaks=0"},
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[-3000:])
        return [line == b"changed" for line in result.stdout.splitlines()]

    def test_saving_and_reloading_any_settings_changes_nothing(self) -> None:
        configs = random_configs(seed=20261230, count=5000)
        results = self.changed(configs)
        self.assertEqual(len(results), len(configs))
        failures = [config for config, changed in zip(configs, results) if changed]
        if failures:
            shortest = smallest_failure(failures[0], lambda config: self.changed([config])[0])
            self.fail(f"{len(failures)} of {len(configs)} configs changed when saved, for example: {shortest}")


if __name__ == "__main__":
    unittest.main()
