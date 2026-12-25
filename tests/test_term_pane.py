import pathlib
import subprocess
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
GL_STUBS = """
    #define _GNU_SOURCE
    #include <stdio.h>
    #include <stdlib.h>
    #include <string.h>
    #include <GLES2/gl2.h>

    unsigned char *uploaded;
    int uploaded_w, uploaded_h;

    void glTexImage2D(GLenum t, GLint l, GLint i, GLsizei w, GLsizei h, GLint b, GLenum f, GLenum y, const void *p) {
        (void)t; (void)l; (void)i; (void)b; (void)f; (void)y; (void)p;
        uploaded_w = w;
        uploaded_h = h;
        uploaded = realloc(uploaded, (size_t)w * (size_t)h * 4);
        memset(uploaded, 0x55, (size_t)w * (size_t)h * 4);
    }
    void glTexSubImage2D(GLenum t, GLint l, GLint x, GLint y, GLsizei w, GLsizei h, GLenum f, GLenum k, const void *p) {
        (void)t; (void)l; (void)x; (void)f; (void)k;
        memcpy(uploaded + (size_t)y * (size_t)w * 4, p, (size_t)w * (size_t)h * 4);
    }
    void glGenTextures(GLsizei n, GLuint *t) { (void)n; *t = 1; }
    void glGenBuffers(GLsizei n, GLuint *b) { (void)n; *b = 1; }
    GLuint glCreateShader(GLenum t) { (void)t; return 1; }
    GLuint glCreateProgram(void) { return 1; }
    void glGetShaderiv(GLuint s, GLenum n, GLint *v) { (void)s; (void)n; *v = 1; }
    void glGetProgramiv(GLuint p, GLenum n, GLint *v) { (void)p; (void)n; *v = 1; }
    GLint glGetUniformLocation(GLuint p, const GLchar *n) { (void)p; (void)n; return 0; }
    void glShaderSource(GLuint s, GLsizei n, const GLchar *const *p, const GLint *l) { (void)s; (void)n; (void)p; (void)l; }
    void glCompileShader(GLuint s) { (void)s; }
    void glGetShaderInfoLog(GLuint s, GLsizei n, GLsizei *l, GLchar *b) { (void)s; (void)n; (void)l; (void)b; }
    void glAttachShader(GLuint p, GLuint s) { (void)p; (void)s; }
    void glBindAttribLocation(GLuint p, GLuint i, const GLchar *n) { (void)p; (void)i; (void)n; }
    void glLinkProgram(GLuint p) { (void)p; }
    void glUseProgram(GLuint p) { (void)p; }
    void glActiveTexture(GLenum t) { (void)t; }
    void glUniform1i(GLint l, GLint v) { (void)l; (void)v; }
    void glBindBuffer(GLenum t, GLuint b) { (void)t; (void)b; }
    void glBufferData(GLenum t, GLsizeiptr n, const void *p, GLenum u) { (void)t; (void)n; (void)p; (void)u; }
    void glEnableVertexAttribArray(GLuint i) { (void)i; }
    void glVertexAttribPointer(GLuint i, GLint n, GLenum t, GLboolean o, GLsizei s, const void *p) {
        (void)i; (void)n; (void)t; (void)o; (void)s; (void)p;
    }
    void glEnable(GLenum c) { (void)c; }
    void glDisable(GLenum c) { (void)c; }
    void glBlendFunc(GLenum s, GLenum d) { (void)s; (void)d; }
    void glDrawArrays(GLenum m, GLint f, GLsizei n) { (void)m; (void)f; (void)n; }
    void glColorMask(GLboolean r, GLboolean g, GLboolean b, GLboolean a) { (void)r; (void)g; (void)b; (void)a; }
    void glViewport(GLint x, GLint y, GLsizei w, GLsizei h) { (void)x; (void)y; (void)w; (void)h; }
    void glBindTexture(GLenum t, GLuint x) { (void)t; (void)x; }
    void glTexParameteri(GLenum t, GLenum n, GLint v) { (void)t; (void)n; (void)v; }
    void glPixelStorei(GLenum n, GLint v) { (void)n; (void)v; }
    void glDeleteTextures(GLsizei n, const GLuint *t) { (void)n; (void)t; }
"""
PROBE = """
    #define _GNU_SOURCE
    #include <poll.h>
    #include <sys/stat.h>
    #include "../src/term_pane.c"

    extern unsigned char *uploaded;
    extern int uploaded_w, uploaded_h;

    static void touch(const char *path) {
        FILE *f = fopen(path, "w");
        fclose(f);
    }

    static int readable(term_pane *tp, int timeout_ms) {
        struct pollfd p = {.fd = term_pane_get_fd(tp), .events = POLLIN};
        return poll(&p, 1, timeout_ms) == 1;
    }

    static char at(term_pane *tp, int row, int col) {
        VTermScreenCell cell = {0};
        vterm_screen_get_cell(tp->vts, (VTermPos){.row = row, .col = col}, &cell);
        return (char)cell.chars[0];
    }

    static int poll_until(term_pane *tp, int row, char wanted, double budget_ms) {
        double deadline = term_pane_now_ms() + 20000;
        while (term_pane_now_ms() < deadline) {
            if (at(tp, row, 0) == wanted) return 1;
            if (readable(tp, 100)) term_pane_poll(tp, budget_ms);
        }
        return 0;
    }

    static int uploaded_matches_screen(term_pane *tp) {
        size_t size = (size_t)uploaded_w * (size_t)uploaded_h * 4;
        unsigned char *drawn = malloc(size);
        memcpy(drawn, uploaded, size);
        term_pane_force_rebuild(tp);
        term_pane_render(tp, 100, 100);
        int same = memcmp(drawn, uploaded, size) == 0;
        free(drawn);
        return same;
    }

    int main(int argc, char **argv) {
        (void)argc;
        int cols = atoi(argv[2]), rows = atoi(argv[3]);
        int cw, ch;
        if (!term_measure_cell(18, &cw, &ch)) return 2;
        pane_layout layout = {.w = cols * cw, .h = rows * ch};
        term_pane *tp = term_pane_create_cmd(&layout, 18, argv[4]);
        if (strcmp(argv[1], "quiet") == 0) {
            if (!poll_until(tp, 0, 'X', 4.0)) return 3;
            usleep(200000);
            while (readable(tp, 0)) term_pane_poll(tp, 4.0);
            printf("ready_after_parse=%d\\n", readable(tp, 300));
        } else if (strcmp(argv[1], "ranges") == 0) {
            term_pane_render(tp, 100, 100);
            if (!poll_until(tp, 2, 'A', 4.0)) return 3;
            touch(argv[5]);
            if (!poll_until(tp, 9, 'B', 4.0)) return 4;
            term_pane_render(tp, 100, 100);
            printf("drawn=%d\\n", uploaded_matches_screen(tp));
        } else if (strcmp(argv[1], "flood") == 0) {
            usleep(500000);
            double longest = 0, first = 0;
            for (int i = 0; i < 30 && readable(tp, 2000); ++i) {
                double start = term_pane_now_ms();
                term_pane_poll(tp, 4.0);
                double took = term_pane_now_ms() - start;
                if (i == 0) first = took;
                if (took > longest) longest = took;
            }
            printf("first=%.1f longest=%.1f\\n", first, longest);
        } else if (strcmp(argv[1], "restarts") == 0) {
            double start = term_pane_now_ms(), restart_at = atof(argv[6]) * 1000.0;
            int polls = 0;
            for (double now = 0; now < atof(argv[5]) * 1000.0; now = term_pane_now_ms() - start) {
                if (restart_at > 0 && now >= restart_at) {
                    term_pane_respawn(tp);
                    restart_at = 0;
                }
                if (!readable(tp, 10)) continue;
                term_pane_poll(tp, 4.0);
                ++polls;
            }
            printf("polls=%d\\n", polls);
        } else if (strcmp(argv[1], "pixels") == 0) {
            if (argc > 5 && argv[5][0]) term_pane_set_font_path(argv[5]);
            term_pane_destroy(tp);
            if (!term_measure_cell(18, &cw, &ch)) return 2;
            layout = (pane_layout){.w = cols * cw, .h = rows * ch};
            tp = term_pane_create_cmd(&layout, 18, argv[4]);
            if (!poll_until(tp, rows - 1, '$', 4.0)) return 4;
            term_pane_force_rebuild(tp);
            printf("cell=%d %d\\n", tp->font.tf.cell_w, tp->font.tf.cell_h);
            int max_cells = atoi(argv[6]);
            for (int c = 0; c < max_cells; ++c) {
                int x0 = c * tp->font.tf.cell_w;
                int x1 = x0 + tp->font.tf.cell_w;
                int y0 = 0;
                int y1 = tp->font.tf.cell_h;
                int cxm = (x0 + x1) / 2;
                int cym = (y0 + y1) / 2;
                int left = 0, right = 0, top = 0, bottom = 0, any_fg = 0;
                unsigned char *bg = tp->surface.pixels + (size_t)(y0 * tp->surface.tex_w + x0) * 4;
                for (int y = y0; y < y1; ++y) {
                    for (int x = x0; x < x1; ++x) {
                        unsigned char *p = tp->surface.pixels + (size_t)(y * tp->surface.tex_w + x) * 4;
                        if (p[0] == bg[0] && p[1] == bg[1] && p[2] == bg[2]) continue;
                        any_fg = 1;
                        if (x < cxm - 1 && y >= cym - 1 && y <= cym + 1) left = 1;
                        if (x > cxm + 1 && y >= cym - 1 && y <= cym + 1) right = 1;
                        if (y < cym - 1 && x >= cxm - 1 && x <= cxm + 1) top = 1;
                        if (y > cym + 1 && x >= cxm - 1 && x <= cxm + 1) bottom = 1;
                    }
                }
                printf("c%d bg=%d,%d,%d fg=%d arms=%d%d%d%d\\n",
                       c, bg[0], bg[1], bg[2], any_fg, left, right, top, bottom);
            }
        } else {
            if (strcmp(argv[1], "resize") == 0) {
                if (!readable(tp, 5000)) return 3;
                term_pane_poll(tp, 0.0);
                rows -= 4;
                cols -= 20;
                term_pane_resize(tp, &(pane_layout){.w = cols * cw, .h = rows * ch});
            }
            if (!poll_until(tp, rows - 1, '$', 1.0)) return 4;
            for (int row = 0; row < rows; ++row) {
                for (int col = 0; col < cols; ++col) {
                    VTermScreenCell cell = {0};
                    vterm_screen_get_cell(tp->vts, (VTermPos){.row = row, .col = col}, &cell);
                    printf("%x ", cell.chars[0]);
                }
                putchar('\\n');
            }
        }
        fflush(stdout);
        term_pane_destroy(tp);
        return 0;
    }
"""


class TermPaneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = pathlib.Path(cls._tmp.name)
        (cls.tmp / "src").symlink_to(REPO_ROOT / "src")
        (cls.tmp / "probe").mkdir()
        probe = cls.tmp / "probe" / "probe.c"
        stubs = cls.tmp / "probe" / "stubs.c"
        probe.write_text(textwrap.dedent(PROBE), encoding="utf-8")
        stubs.write_text(textwrap.dedent(GL_STUBS), encoding="utf-8")
        flags = subprocess.run(
            ["pkg-config", "--cflags", "--libs", "vterm", "freetype2", "fontconfig"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        cls.binary = cls.tmp / "term_pane_probe"
        sources = [str(REPO_ROOT / "src" / name) for name in ("pty_reader.c", "term_font.c", "font_util.c")]
        subprocess.run(
            ["cc", "-std=c11", "-O2", f"-I{REPO_ROOT / 'src'}", str(probe), str(stubs), *sources,
             *flags, "-pthread", "-lm", "-o", str(cls.binary)],
            check=True, capture_output=True, text=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_probe(self, mode: str, cols: int, rows: int, command: str, *args: str) -> str:
        result = subprocess.run(
            [str(self.binary), mode, str(cols), str(rows), command, *args],
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def shown_text(self, out: str) -> list[str]:
        return ["".join(chr(int(c, 16)) for c in line.split() if c != "0") for line in out.splitlines()]

    def run_restarts(self, command: str, seconds: float, restart_at: float = 0) -> tuple[list[float], int]:
        with tempfile.NamedTemporaryFile(dir=self.tmp) as log:
            out = self.run_probe("restarts", 80, 24, f"date +%s.%N >> {log.name}; {command}", str(seconds), str(restart_at))
            starts = [float(line) for line in pathlib.Path(log.name).read_text(encoding="utf-8").split()]
        return [later - first for first, later in zip(starts, starts[1:])], int(out.split("polls=")[1])

    def test_program_that_fails_at_once_restarts_once_per_second(self) -> None:
        gaps, polls = self.run_restarts("exit 1", 2.7)
        self.assertEqual(len(gaps), 2)
        self.assertGreater(min(gaps), 0.9)
        self.assertLess(polls, 60)

    def test_program_that_ran_longer_restarts_immediately(self) -> None:
        gaps, _ = self.run_restarts("sleep 1.2", 1.9)
        self.assertEqual(len(gaps), 1)
        self.assertLess(gaps[0], 1.4)

    def test_program_without_a_terminal_restarts_after_it_exits(self) -> None:
        gaps, polls = self.run_restarts("exec </dev/null >/dev/null 2>&1; sleep 1.5", 2.4)
        self.assertEqual(len(gaps), 1)
        self.assertGreater(gaps[0], 1.5)
        self.assertLess(polls, 40)

    def test_manual_restart_does_not_wait(self) -> None:
        gaps, _ = self.run_restarts("exit 1", 0.6, restart_at=0.2)
        self.assertEqual(len(gaps), 1)
        self.assertLess(gaps[0], 0.5)

    def test_parsed_output_does_not_keep_the_main_loop_awake(self) -> None:
        self.assertIn("ready_after_parse=0", self.run_probe("quiet", 80, 24, "printf X; sleep 30"))

    def test_rows_changed_by_separate_parses_are_all_drawn(self) -> None:
        go = self.tmp / "go"
        command = f"printf '\\033[3;1HA'; while [ ! -e {go} ]; do sleep 0.05; done; printf '\\033[10;1HB'; sleep 30"
        self.assertIn("drawn=1", self.run_probe("ranges", 80, 24, command, str(go)))

    def test_flooding_program_cannot_hold_the_main_loop(self) -> None:
        out = self.run_probe("flood", 350, 108, "yes")
        longest = float(out.split("longest=")[1])
        self.assertLess(longest, 60.0, out)

    def test_all_output_is_shown_in_order(self) -> None:
        out = self.run_probe("screen", 80, 24, "seq 1 200000; printf '$'; sleep 30")
        self.assertEqual(self.shown_text(out), [str(n) for n in range(199978, 200001)] + ["$"])

    def test_last_output_is_shown_when_the_program_exits(self) -> None:
        done = self.tmp / "done"
        command = f"[ -e {done} ] && exec sleep 30; touch {done}; seq 1 200000; printf '$'"
        out = self.run_probe("screen", 80, 24, command)
        self.assertEqual(self.shown_text(out), [str(n) for n in range(199978, 200001)] + ["$"])

    def test_output_waiting_during_a_resize_is_shown_at_the_new_size(self) -> None:
        out = self.run_probe("resize", 80, 24, "seq 1 200000; printf '$'; sleep 30")
        self.assertEqual(self.shown_text(out), [str(n) for n in range(199982, 200001)] + ["$"])

    def test_characters_split_between_writes_are_not_garbled(self) -> None:
        command = "stty -opost; printf 'a\\342\\224'; sleep 0.3; printf '\\200b\\033[24;1H$'; sleep 30"
        out = self.run_probe("screen", 80, 24, command)
        self.assertEqual(out.splitlines()[0].split()[:4], ["61", "2500", "62", "0"])

    def test_characters_split_by_parse_slices_are_not_garbled(self) -> None:
        source = self.tmp / "utf8.txt"
        source.write_text(("a" + "─" * 40 + "\r\n") * 2000 + "$", encoding="utf-8")
        out = self.run_probe("screen", 80, 24, f"stty -opost; cat {source}; sleep 30")
        rows = [[c for c in line.split() if c != "0"] for line in out.splitlines()]
        self.assertEqual(rows, [["61"] + ["2500"] * 40] * 23 + [["24"]])

    def test_scalable_box_drawing_corners_and_tees_point_inward(self) -> None:
        chars = "┌┐└┘┬┴├┤╭╮╰╯╔╗╚╝"
        expected_arms = [
            "0101", "1001", "0110", "1010",
            "1101", "1110", "0111", "1011",
            "0101", "1001", "0110", "1010",
            "0101", "1001", "0110", "1010",
        ]
        source = self.tmp / "box.txt"
        source.write_text(chars + "\033[5;1H$", encoding="utf-8")
        out = self.run_probe("pixels", 40, 5, f"cat {source}; sleep 30", "", str(len(chars)))
        arms = [line.split("arms=")[1] for line in out.splitlines()[1:]]
        self.assertEqual(arms, expected_arms)

    def test_truecolor_and_reverse_video_cells_keep_exact_rgb(self) -> None:
        cmd = "printf '\\033[48;2;12;34;56m \\033[38;2;10;20;30;48;2;200;210;220;7m \\033[0m\\033[5;1H$'; sleep 30"
        out = self.run_probe("pixels", 40, 5, cmd, "", "2")
        lines = out.splitlines()[1:]
        self.assertIn("bg=12,34,56", lines[0])
        self.assertIn("bg=10,20,30", lines[1])

    def test_wide_character_continuation_cell_draws_no_missing_glyph_box(self) -> None:
        tiny5 = REPO_ROOT / "fonts" / "Tiny5Mono.bdf"
        source = self.tmp / "wide.txt"
        source.write_text("\033[38;2;255;0;0;48;2;0;0;0m中\033[0m\033[5;1H$", encoding="utf-8")
        out = self.run_probe("pixels", 40, 5, f"cat {source}; sleep 30", str(tiny5), "2")
        lines = out.splitlines()[1:]
        self.assertIn("bg=0,0,0 fg=0", lines[1])


if __name__ == "__main__":
    unittest.main()
