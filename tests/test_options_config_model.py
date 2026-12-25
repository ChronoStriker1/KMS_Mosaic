import pathlib
import subprocess
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
OPTIONS_C = REPO_ROOT / "src" / "options.c"
PANE_MODEL_REPORT = r'''
printf("pane_count=%d\n", opt.pane_count);
printf("pane0_cmd=%s\n", opt.pane_cmds[0] ? opt.pane_cmds[0] : "(null)");
printf("pane1_cmd=%s\n", opt.pane_cmds[1] ? opt.pane_cmds[1] : "(null)");
printf("pane2_cmd=%s\n", opt.pane_cmds[2] ? opt.pane_cmds[2] : "(null)");
printf("pane0_media=%d\n", opt.pane_media[0].enabled ? 1 : 0);
printf("pane1_media=%d\n", opt.pane_media[1].enabled ? 1 : 0);
printf("pane2_media=%d\n", opt.pane_media[2].enabled ? 1 : 0);
printf("split_tree=%s\n", opt.split_tree_spec ? opt.split_tree_spec : "(null)");
printf("visibility=%s\n", visibility_mode_name(opt.visibility_mode));
'''
SAVED_CONFIG_REPORT = r'''
char saved_path[512];
snprintf(saved_path, sizeof(saved_path), "%s.saved", argv[2]);
save_config(&opt, saved_path);
options_t saved = {0};
char *saved_argv[] = {"options_probe", "--config", saved_path, NULL};
if (options_parse_cli(&saved, 3, saved_argv, &debug) != 0) return 9;
printf("font=%s\n", saved.font_path ? saved.font_path : "(null)");
printf("connector=%s\n", saved.connector_opt ? saved.connector_opt : "(null)");
printf("pane1_video=%s\n", saved.pane_media[1].video_count ? saved.pane_media[1].videos[0].path : "(null)");
printf("pane1_mpv_opt=%s\n", saved.pane_media[1].n_mpv_opts ? saved.pane_media[1].mpv_opts[0] : "(null)");
printf("pane_count=%d\n", saved.pane_count);
options_destroy(&saved);
'''


class OptionsConfigModelTests(unittest.TestCase):
    def _probe_config(self, config_text: str, report: str = PANE_MODEL_REPORT) -> list[str]:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            (tmp / "mpv").mkdir()
            (tmp / "mpv" / "client.h").write_text(
                textwrap.dedent(
                    """
                    typedef struct mpv_handle mpv_handle;
                    typedef struct mpv_node_list {
                        int num;
                        struct mpv_node *values;
                        char **keys;
                    } mpv_node_list;
                    typedef union mpv_node_u {
                        char *string;
                        mpv_node_list *list;
                    } mpv_node_u;
                    typedef struct mpv_node {
                        int format;
                        mpv_node_u u;
                    } mpv_node;
                    #define MPV_FORMAT_STRING 1
                    #define MPV_FORMAT_NODE_ARRAY 7
                    #define MPV_FORMAT_NODE_MAP 8
                    int mpv_command_async(mpv_handle *ctx, unsigned long long reply_userdata, const char **args);
                    int mpv_command_node_async(mpv_handle *ctx, unsigned long long reply_userdata, mpv_node *args);
                    void mpv_free_node_contents(mpv_node *node);
                    """
                ),
                encoding="utf-8",
            )
            config = tmp / "kms_mosaic.conf"
            config.write_text(textwrap.dedent(config_text).strip(), encoding="utf-8")
            probe = tmp / "options_probe.c"
            probe.write_text(
                textwrap.dedent(
                    f"""
                    #include <stdio.h>
                    #include <string.h>
                    #include "options.h"

                    int mpv_command_async(mpv_handle *ctx, unsigned long long reply_userdata, const char **args) {{
                        (void)ctx;
                        (void)reply_userdata;
                        (void)args;
                        return 0;
                    }}

                    int mpv_command_node_async(mpv_handle *ctx, unsigned long long reply_userdata, mpv_node *args) {{
                        (void)ctx;
                        (void)reply_userdata;
                        (void)args;
                        return 0;
                    }}

                    void mpv_free_node_contents(mpv_node *node) {{
                        (void)node;
                    }}

                    int main(void) {{
                        options_t opt = {{0}};
                        int debug = 0;
                        char *argv[] = {{
                            "options_probe",
                            "--config",
                            "{config}",
                            NULL
                        }};
                        int rc = options_parse_cli(&opt, 3, argv, &debug);
                        if (rc != 0) {{
                            fprintf(stderr, "parse failed: %d\\n", rc);
                            return rc;
                        }}
{report}
                        options_destroy(&opt);
                        return 0;
                    }}
                    """
                ),
                encoding="utf-8",
            )

            binary = tmp / "options_probe"
            subprocess.run(
                [
                    "cc",
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-include",
                    "stddef.h",
                    f"-I{tmp}",
                    f"-I{REPO_ROOT / 'src'}",
                    str(OPTIONS_C),
                    str(probe),
                    "-o",
                    str(binary),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            result = subprocess.run(
                [str(binary)],
                check=True,
                capture_output=True,
                text=True,
            )
            return result.stdout.strip().splitlines()

    def test_unified_config_file_without_explicit_pane_model_does_not_reintroduce_hidden_video_slot(self):
        self.assertEqual(
            self._probe_config(
                """
                --rotate 270
                --split-tree 'row:50(0,col:50(1,2))'
                --layout 2over1
                --pane-count 3
                --pane-a 'btop --utf-force'
                --pane-b 'tail -F /var/log/syslog'
                --pane-media 3
                --pane-video 3 /mnt/user/demo.mp4
                --visibility-mode no-video
                """
            ),
            [
                "pane_count=3",
                "pane0_cmd=btop --utf-force",
                "pane1_cmd=tail -F /var/log/syslog",
                "pane2_cmd=(null)",
                "pane0_media=0",
                "pane1_media=0",
                "pane2_media=1",
                "split_tree=row:50(0,col:50(1,2))",
                "visibility=no-video",
            ],
        )

    def test_root_media_config_without_explicit_pane_model_still_infers_legacy_hidden_video_slot(self):
        self.assertEqual(
            self._probe_config(
                """
                --layout 2x1
                --pane-count 3
                --split-tree 'col:60(0,row:50(1,col:50(2,3)))'
                --roles CDBA
                --video /media/main.mp4
                --mpv-opt audio=no
                --pane-a htop
                --pane-b 'tail -f /tmp/app.log'
                --pane-media 3
                --pane-video 3 /media/pane3.mp4
                """
            ),
            [
                "pane_count=4",
                "pane0_cmd=(null)",
                "pane1_cmd=htop",
                "pane2_cmd=tail -f /tmp/app.log",
                "pane0_media=0",
                "pane1_media=0",
                "pane2_media=0",
                "split_tree=col:60(0,row:50(1,col:50(2,3)))",
                "visibility=neither",
            ],
        )

    def test_web_visibility_mode_cli_round_trips_without_legacy_flags(self):
        self.assertEqual(
            self._probe_config(
                """
                --pane-count 3
                --pane-a 'htop'
                --pane-media 2
                --pane-video 2 /media/main.mp4
                --pane-c 'tail -f /var/log/syslog'
                --visibility-mode no-terminal
                """
            ),
            [
                "pane_count=3",
                "pane0_cmd=htop",
                "pane1_cmd=(null)",
                "pane2_cmd=tail -f /var/log/syslog",
                "pane0_media=0",
                "pane1_media=1",
                "pane2_media=0",
                "split_tree=(null)",
                "visibility=no-terminal",
            ],
        )

    def test_saved_config_round_trips_values_containing_quotes(self):
        self.assertEqual(
            self._probe_config(
                """
                --connector 'monitor:Jeff'"'"'s TV'
                --font "/mnt/user/Jeff's Fonts/Tiny5Mono.bdf"
                --pane-count 2
                --pane-media 2
                --pane-video 2 "/media/it's here.mp4"
                --pane-mpv-opt 2 'title="quoted"'
                """,
                report=SAVED_CONFIG_REPORT,
            ),
            [
                "font=/mnt/user/Jeff's Fonts/Tiny5Mono.bdf",
                "connector=monitor:Jeff's TV",
                "pane1_video=/media/it's here.mp4",
                'pane1_mpv_opt=title="quoted"',
                "pane_count=2",
            ],
        )

    def test_pane_index_commands_are_not_overwritten_by_unset_letter_options(self):
        self.assertEqual(
            self._probe_config(
                """
                --pane-count 3
                --pane 1 'htop'
                --pane 2 'tail -f /var/log/syslog'
                --pane 3 'watch date'
                """
            ),
            [
                "pane_count=3",
                "pane0_cmd=htop",
                "pane1_cmd=tail -f /var/log/syslog",
                "pane2_cmd=watch date",
                "pane0_media=0",
                "pane1_media=0",
                "pane2_media=0",
                "split_tree=(null)",
                "visibility=neither",
            ],
        )

    def test_no_config_skips_default_config_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            (tmp / "mpv").mkdir()
            (tmp / "mpv" / "client.h").write_text("typedef struct mpv_handle mpv_handle;\n", encoding="utf-8")
            (tmp / "kms_mosaic.conf").write_text("--pane-count 5\n--font-size 30\n", encoding="utf-8")
            probe = tmp / "no_cfg_probe.c"
            probe.write_text(
                textwrap.dedent(
                    """
                    #include <stdio.h>
                    #include "options.h"

                    int main(int argc, char **argv) {
                        options_t opt = {0};
                        int debug = 0;
                        int rc = options_parse_cli(&opt, argc, argv, &debug);
                        if (rc != 0) return rc;
                        printf("no_config=%d pane_count=%d font_px=%d\\n", opt.no_config ? 1 : 0, opt.pane_count, opt.font_px);
                        options_destroy(&opt);
                        return 0;
                    }
                    """
                ),
                encoding="utf-8",
            )
            binary = tmp / "no_cfg_probe"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}",
                 str(OPTIONS_C), str(probe), "-o", str(binary)],
                check=True, capture_output=True, text=True,
            )
            env = {**subprocess.os.environ, "XDG_CONFIG_HOME": str(tmp)}
            res = subprocess.run([str(binary), "--no-config"], check=True, capture_output=True, text=True, env=env)
            self.assertEqual(res.stdout.strip(), "no_config=1 pane_count=2 font_px=0")

    def test_save_config_preserves_pane_count_roles_flags_and_extended_playlist(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = pathlib.Path(tmpdir)
            (tmp / "mpv").mkdir()
            (tmp / "mpv" / "client.h").write_text("typedef struct mpv_handle mpv_handle;\n", encoding="utf-8")
            ext_pl = tmp / "ext.txt"
            ext_pl.write_text("/media/a.mp4\n/media/b.mp4\n", encoding="utf-8")
            probe = tmp / "save_probe.c"
            probe.write_text(
                textwrap.dedent(
                    f"""
                    #include <stdio.h>
                    #include "options.h"

                    int main(void) {{
                        int debug = 0;
                        options_t a = {{0}};
                        char *argv_a[] = {{
                            "p", "--no-config", "--pane-count", "3", "--roles", "BCA",
                            "--video-frac", "70", "--right-frac", "25",
                            "--no-panes", "--smooth", "--loop-file", "--loop-playlist",
                            "--video-rotate", "90", "--panscan", "1.0",
                            "--atomic-nonblock", "--gl-finish",
                            "--playlist-extended", "{ext_pl}",
                            "--pane-a", "htop", "--pane-b", "top", NULL
                        }};
                        int argc_a = (int)(sizeof(argv_a) / sizeof(argv_a[0])) - 1;
                        if (options_parse_cli(&a, argc_a, argv_a, &debug) != 0) return 2;
                        save_config(&a, "{tmp / 's1.conf'}");
                        options_t b = {{0}};
                        char *argv_b[] = {{"p", "--config", "{tmp / 's1.conf'}", NULL}};
                        if (options_parse_cli(&b, 3, argv_b, &debug) != 0) return 3;
                        save_config(&b, "{tmp / 's2.conf'}");
                        options_t c = {{0}};
                        char *argv_c[] = {{"p", "--config", "{tmp / 's2.conf'}", NULL}};
                        if (options_parse_cli(&c, 3, argv_c, &debug) != 0) return 4;
                        printf("counts=%d,%d,%d\\n", a.pane_count, b.pane_count, c.pane_count);
                        printf("roles_a=%d,%d,%d\\n", a.roles[0], a.roles[1], a.roles[2]);
                        printf("roles_b=%d,%d,%d\\n", b.roles[0], b.roles[1], b.roles[2]);
                        printf("flags=%d,%d,%d,%d,%d,%s,%d,%d,%d\\n",
                               b.no_panes, b.smooth, b.loop_file, b.loop_playlist,
                               b.video_rotate, b.panscan ? b.panscan : "(null)",
                               b.use_atomic, b.atomic_nonblock, b.gl_finish);
                        printf("fracs=%d,%d\\n", b.video_frac_pct, b.right_frac_pct);
                        printf("videos=%d,%d\\n", a.video_count, b.video_count);
                        options_destroy(&a);
                        options_destroy(&b);
                        options_destroy(&c);
                        return 0;
                    }}
                    """
                ),
                encoding="utf-8",
            )
            binary = tmp / "save_probe"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}",
                 str(OPTIONS_C), str(probe), "-o", str(binary)],
                check=True, capture_output=True, text=True,
            )
            res = subprocess.run([str(binary)], check=True, capture_output=True, text=True)
            lines = res.stdout.strip().splitlines()
            self.assertEqual(lines[0], "counts=4,4,4")
            self.assertEqual(lines[3], "flags=1,1,1,1,90,1.0,1,1,1")
            self.assertEqual(lines[4], "fracs=70,25")
            self.assertEqual(lines[5], "videos=0,0")

            probe_roles = tmp / "roles_probe.c"
            probe_roles.write_text(
                textwrap.dedent(
                    f"""
                    #include <stdio.h>
                    #include "options.h"

                    int main(void) {{
                        int debug = 0;
                        options_t a = {{0}};
                        char *argv_a[] = {{"p", "--no-config", "--pane-count", "3", "--roles", "BCA", NULL}};
                        if (options_parse_cli(&a, 6, argv_a, &debug) != 0) return 2;
                        save_config(&a, "{tmp / 'r1.conf'}");
                        options_t b = {{0}};
                        char *argv_b[] = {{"p", "--config", "{tmp / 'r1.conf'}", NULL}};
                        if (options_parse_cli(&b, 3, argv_b, &debug) != 0) return 3;
                        printf("a=%d:%d,%d,%d b=%d:%d,%d,%d\\n",
                               a.pane_count, a.roles[0], a.roles[1], a.roles[2],
                               b.pane_count, b.roles[0], b.roles[1], b.roles[2]);
                        options_destroy(&a);
                        options_destroy(&b);
                        return 0;
                    }}
                    """
                ),
                encoding="utf-8",
            )
            bin_roles = tmp / "roles_probe"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", f"-I{tmp}", f"-I{REPO_ROOT / 'src'}",
                 str(OPTIONS_C), str(probe_roles), "-o", str(bin_roles)],
                check=True, capture_output=True, text=True,
            )
            res_roles = subprocess.run([str(bin_roles)], check=True, capture_output=True, text=True)
            self.assertEqual(res_roles.stdout.strip(), "a=3:2,0,1 b=3:2,0,1")

    def test_video_frac_controls_layout_column_width_and_help_text_is_accurate(self):
        app_src = (REPO_ROOT / "src" / "app.c").read_text(encoding="utf-8")
        self.assertIn("app_effective_right_frac", app_src)
        opt_src = OPTIONS_C.read_text(encoding="utf-8")
        self.assertIn("Right column width percentage (default 50).", opt_src)
        self.assertNotIn("for 'c' key", opt_src)


if __name__ == "__main__":
    unittest.main()
