import os
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
NOOP_FUNCTIONS = """
    display_page_flip glClear glClearColor glColorMask
    glFinish glGetIntegerv glViewport mpv_render_context_render mpv_render_context_report_swap
    osd_create osd_set_font_px osd_set_text panes_sync_layout render_gl_check render_gl_reset_state_2d
    render_gl_write_current_rgba_frame
""".split()
PROBE = """
    #include <stdio.h>
    #include <stdlib.h>
    #include <string.h>
    #include <EGL/egl.h>
    #include <EGL/eglext.h>
    #include "frame.h"
    #include "osd.h"

    #define W 8
    #define H 4

    struct term_pane { int pane; bool changed; };

    static struct term_pane terms[2] = {{.pane = 0}, {.pane = 1}};
    static char scene[W * H + 1], buffers[3][W * H + 1], screen[W * H + 1], drawn[16], copied[64];
    static int version[4];
    static GLuint bound;
    static int buffer_count = 2, back, swaps, swapped_at[3], has_age = 1, swap_fails;
    static bool clipped;
    static pane_layout clip;
    static pane_layout layouts[4] = {{.w = 4, .h = 2}, {.x = 4, .w = 4, .h = 2},
                                     {.y = 2, .w = 4, .h = 2}, {.x = 4, .y = 2, .w = 4, .h = 2}};

    static void paint(int pane) {
        const pane_layout *p = &layouts[pane];
        char shown = (char)("AEIM"[pane] + version[pane]);
        for (int y = p->y; y < p->y + p->h; ++y) memset(scene + y * W + p->x, shown, (size_t)p->w);
        strncat(drawn, &"0123"[pane], 1);
    }

    bool options_pane_hidden(const options_t *opt, int pane) {
        return opt->visibility_mode == VISIBILITY_MODE_NO_VIDEO && pane >= 2;
    }
    term_pane *panes_get_term(const pane_runtime *panes, int slot) { (void)panes; return slot < 2 ? &terms[slot] : NULL; }
    bool term_pane_needs_draw(term_pane *tp) { return tp->changed; }
    void term_pane_render(term_pane *tp, int w, int h) { (void)w, (void)h; tp->changed = false; paint(tp->pane); }
    bool render_gl_ensure_pane_video_rt(render_gl_ctx *rg, int pane, int w, int h) {
        (void)rg, (void)pane, (void)w, (void)h;
        return false;
    }
    GLuint render_gl_pane_video_fbo(const render_gl_ctx *rg, int pane) { (void)rg; return (GLuint)pane; }
    GLuint render_gl_pane_video_tex(const render_gl_ctx *rg, int pane) { (void)rg; return (GLuint)pane; }
    void render_gl_draw_tex_to_rt(render_gl_ctx *rg, GLuint tex, int x, int y, int w, int h, int rw, int rh) {
        (void)rg, (void)x, (void)y, (void)w, (void)h, (void)rw, (void)rh;
        paint((int)tex);
    }
    void render_gl_clear_color(float r, float g, float b, float a) {
        (void)r, (void)g, (void)b, (void)a;
        if (bound == 9) memset(scene, '.', W * H);
        if (bound == 0) memset(buffers[back], '.', W * H);
    }
    void glBindFramebuffer(GLenum target, GLuint fbo) { (void)target; bound = fbo; }
    void osd_draw(osd_ctx *osd, int x, int y, int w, int h) { (void)osd, (void)x, (void)y, (void)w, (void)h; scene[0]++; }
    void render_gl_blit_rt_to_screen_brightness(render_gl_ctx *rg, rotation_t rot, float brightness) {
        (void)rg, (void)brightness;
        if (!clipped) clip = (pane_layout){.w = W, .h = H};
        snprintf(copied + strlen(copied), sizeof(copied) - strlen(copied), " %d,%d,%d,%d", clip.x, clip.y, clip.w, clip.h);
        if (rot != ROT_0) return;
        for (int y = clip.y; y < clip.y + clip.h; ++y) {
            memcpy(buffers[back] + y * W + clip.x, scene + y * W + clip.x, (size_t)clip.w);
        }
    }
    void glEnable(GLenum what) { if (what == GL_SCISSOR_TEST) clipped = true; }
    void glDisable(GLenum what) { if (what == GL_SCISSOR_TEST) clipped = false; }
    void glScissor(GLint x, GLint y, GLsizei w, GLsizei h) { clip = (pane_layout){.x = x, .y = y, .w = w, .h = h}; }
    EGLBoolean eglQuerySurface(EGLDisplay dpy, EGLSurface surf, EGLint what, EGLint *value) {
        (void)dpy, (void)surf;
        if (what != EGL_BUFFER_AGE_EXT || !has_age) return EGL_FALSE;
        *value = swapped_at[back] ? swaps + 1 - swapped_at[back] : 0;
        return EGL_TRUE;
    }
    EGLBoolean eglSwapBuffers(EGLDisplay dpy, EGLSurface surf) {
        (void)dpy, (void)surf;
        if (swap_fails) return EGL_FALSE;
        memcpy(screen, buffers[back], sizeof(screen));
        swapped_at[back] = ++swaps;
        back = (back + 1) % buffer_count;
        return EGL_TRUE;
    }
    bool render_gl_write_preview_frame(render_gl_ctx *rg, const char *path, GLuint tex, int w, int h, int edge) {
        (void)rg, (void)path, (void)tex, (void)w, (void)h, (void)edge;
        printf("snapshot %s\\n", scene);
        return true;
    }

    int main(int argc, char **argv) {
        pane_media_config media_config[4] = {{0}};
        int needs_render[4] = {1, 1, 1, 1};
        mpv_handle *mpv = (mpv_handle *)&layouts;
        media_ctx root = {0}, media[4] = {{0}};
        for (int i = 2; i < 4; ++i) media[i] = (media_ctx){.mpv = mpv, .mpv_gl = (mpv_render_context *)&layouts};
        options_t opt = {.pane_count = 4, .pane_media = media_config};
        runtime_state rt = {.pane_mpv_needs_render = needs_render, .transition_brightness = 1.0f};
        long drawn_at[4] = {0};
        rt.pane_drawn_at = drawn_at;
        ui_state ui = {.full_redraw = true};
        render_gl_ctx rg = {.rt_fbo = 9};
        gbm_ctx gbm = {0};
        for (int i = 1; i < argc; ++i) {
            char *step = argv[i];
            int pane = atoi(step + 1);
            const char *snapshot = NULL;
            if (*step == 'c') {
                ++version[pane];
                if (pane < 2) terms[pane].changed = true;
                else needs_render[pane] = 1;
            } else if (*step == 'l') {
                layouts[0].w = pane;
                ui.full_redraw = true;
            } else if (*step == 'f') {
                ui.fullscreen = pane < 4;
                ui.fs_pane = pane;
                ui.full_redraw = true;
            } else if (*step == 'h') {
                opt.visibility_mode = pane ? VISIBILITY_MODE_NO_VIDEO : VISIBILITY_MODE_NEITHER;
                ui.full_redraw = true;
            } else if (*step == 'o') {
                opt.show_osd = pane;
                ui.full_redraw = true;
            } else if (*step == 'm') {
                opt.layout_mode = pane;
                ui.full_redraw = true;
            } else if (*step == 'n') {
                for (int j = 0; j < 4; ++j) drawn_at[j] += pane - rt.frame;
                rt.full_drawn_at += pane - rt.frame;
                rt.frame = pane;
            } else if (*step == 'b') {
                gbm.in_flight = pane;
            } else if (*step == 'a') {
                has_age = pane;
            } else if (*step == 'x') {
                swap_fails = pane;
            } else if (*step == 't') {
                rt.transition_brightness = pane / 10.0f;
            } else if (*step == 'r') {
                opt.rotation = (rotation_t[]){ROT_0, ROT_90, ROT_180, ROT_270}[pane / 90];
            } else if (*step == 'v') {
                buffer_count = 3;
            } else if (*step == 's') {
                snapshot = "preview";
            }
            if (step[strlen(step) - 1] == '+') continue;
            drawn[0] = copied[0] = 0;
            bool written = false;
            bool turned = opt.rotation == ROT_90 || opt.rotation == ROT_270;
            frame_render(&opt, &rt, &rg, &root, media, NULL, &gbm, &(egl_ctx){0}, NULL, &ui, NULL, layouts, 4,
                         W, H, turned ? H : W, turned ? W : H, W, H, NULL, false, false, snapshot, 720, &written);
            printf("%s %s%s\\n", *drawn ? drawn : "-", screen, getenv("PROBE_COPIED") ? copied : "");
        }
        return 0;
    }
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class FrameRedrawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        probe = tmp / "frame_probe.c"
        probe.write_text(textwrap.dedent(PROBE), encoding="utf-8")
        noops = tmp / "noops.c"
        noops.write_text("".join(f"long {name}(void) {{ return 0; }}\n" for name in NOOP_FUNCTIONS), encoding="utf-8")
        cls.binary = tmp / "frame_probe"
        flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2", "mpv"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        subprocess.run(
            ["cc", "-std=c11", f"-I{REPO_ROOT / 'src'}", *flags,
             str(REPO_ROOT / "src" / "frame.c"), str(probe), str(noops), "-o", str(cls.binary)],
            check=True, capture_output=True, text=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def frames(self, *steps: str, **env: str) -> list[str]:
        result = subprocess.run([str(self.binary), *"-----", *steps], check=True, capture_output=True,
                                text=True, timeout=20, env={**os.environ, **env})
        lines = result.stdout.splitlines()
        self.assertEqual([line.split()[:2] for line in lines[:5]],
                         [[drawn, "AAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM"] for drawn in ("0123", "0123", "0123", "0123", "-")])
        return lines[5:]

    def test_only_changed_panes_are_redrawn_and_the_rest_stays(self) -> None:
        self.assertEqual(self.frames("c1", "c2", "c0+", "c3", "idle"), [
            "1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "2 AAAAFFFFAAAAFFFFJJJJMMMMJJJJMMMM",
            "03 BBBBFFFFBBBBFFFFJJJJNNNNJJJJNNNN",
            "- BBBBFFFFBBBBFFFFJJJJNNNNJJJJNNNN",
        ])

    def test_each_buffer_receives_every_change_it_missed(self) -> None:
        self.assertEqual(self.frames("c1", "c2", "idle", "idle", PROBE_COPIED="1"), [
            "1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM 4,0,4,2",
            "2 AAAAFFFFAAAAFFFFJJJJMMMMJJJJMMMM 4,0,4,2 0,2,4,2",
            "- AAAAFFFFAAAAFFFFJJJJMMMMJJJJMMMM 0,2,4,2",
            "- AAAAFFFFAAAAFFFFJJJJMMMMJJJJMMMM",
        ])

    def test_new_buffer_and_missing_age_get_the_whole_screen(self) -> None:
        self.assertEqual(self.frames("v+", "idle", "c1", "c1", PROBE_COPIED="1"), [
            "- AAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM",
            "1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM 0,0,8,4",
            "1 AAAAGGGGAAAAGGGGIIIIMMMMIIIIMMMM 4,0,4,2",
        ])
        self.assertEqual(self.frames("a0+", "c1", PROBE_COPIED="1"),
                         ["1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM 0,0,8,4"])

    def test_full_redraw_reaches_every_buffer(self) -> None:
        self.assertEqual(self.frames("l2", "c3", "c3", PROBE_COPIED="1"), [
            "0123 AA..EEEEAA..EEEEIIIIMMMMIIIIMMMM 0,0,8,4",
            "3 AA..EEEEAA..EEEEIIIINNNNIIIINNNN 0,0,8,4",
            "3 AA..EEEEAA..EEEEIIIIOOOOIIIIOOOO 4,2,4,2",
        ])

    def test_brightness_change_copies_the_whole_screen(self) -> None:
        self.assertEqual([line.split()[2] for line in self.frames("t5", "t10", "c0", "c0", PROBE_COPIED="1")],
                         ["0,0,8,4", "0,0,8,4", "0,0,8,4", "0,0,4,2"])

    def test_failed_swap_is_followed_by_a_full_redraw(self) -> None:
        self.assertEqual(self.frames("x1+", "c1", "x0", "idle", "c0"), [
            "1 AAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM",
            "0123 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "- AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "0 BBBBFFFFBBBBFFFFIIIIMMMMIIIIMMMM",
        ])

    def test_changed_pane_is_copied_to_its_place_on_a_rotated_screen(self) -> None:
        copied = {}
        for rotation in ("0", "90", "180", "270"):
            last = self.frames(f"r{rotation}+", "c1+", "idle", PROBE_COPIED="1")[-1]
            copied[rotation] = last.split()[2]
        self.assertEqual(copied, {"0": "4,0,4,2", "90": "0,0,2,4", "180": "0,2,4,2", "270": "2,4,2,4"})

    def test_layout_change_clears_what_a_pane_no_longer_covers(self) -> None:
        self.assertEqual(self.frames("l2"), ["0123 AA..EEEEAA..EEEEIIIIMMMMIIIIMMMM"])

    def test_fullscreen_and_hidden_panes_leave_nothing_behind(self) -> None:
        self.assertEqual(self.frames("f1", "c0", "f9", "h1", "c2", "h0"), [
            "1 ....EEEE....EEEE................",
            "- ....EEEE....EEEE................",
            "0123 BBBBEEEEBBBBEEEEIIIIMMMMIIIIMMMM",
            "01 BBBBEEEEBBBBEEEE................",
            "- BBBBEEEEBBBBEEEE................",
            "0123 BBBBEEEEBBBBEEEEJJJJMMMMJJJJMMMM",
        ])

    def test_osd_is_not_drawn_over_itself_and_disappears(self) -> None:
        self.assertEqual(self.frames("o1", "c1", "c1", "o0"), [
            "0123 BAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM",
            "0123 BAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "0123 BAAAGGGGAAAAGGGGIIIIMMMMIIIIMMMM",
            "0123 AAAAGGGGAAAAGGGGIIIIMMMMIIIIMMMM",
        ])

    def test_translucent_and_overlapping_panes_are_always_redrawn_together(self) -> None:
        self.assertEqual(self.frames("m6", "c1", "m0", "c1"), [
            "0123 AAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM",
            "0123 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "0123 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "1 AAAAGGGGAAAAGGGGIIIIMMMMIIIIMMMM",
        ])
        self.assertEqual(self.frames("l6", "c0")[1], "0123 BBBBEEEEBBBBEEEEIIIIMMMMIIIIMMMM")

    def test_change_during_a_pending_flip_is_drawn_afterwards(self) -> None:
        self.assertEqual(self.frames("b1+", "c1", "b0"), [
            "- AAAAEEEEAAAAEEEEIIIIMMMMIIIIMMMM",
            "1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
        ])
        self.assertEqual(self.frames("b1+", "l2", "b0")[1], "0123 AA..EEEEAA..EEEEIIIIMMMMIIIIMMMM")

    def test_snapshot_shows_unchanged_panes_too(self) -> None:
        self.assertEqual(self.frames("c1+", "s"), [
            "snapshot AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
            "1 AAAAFFFFAAAAFFFFIIIIMMMMIIIIMMMM",
        ])

    def test_everything_is_redrawn_every_600_frames(self) -> None:
        self.assertEqual([line.split()[0] for line in self.frames("n599", "idle", "idle", "idle", "idle", "idle")],
                         ["-", "0123", "0123", "0123", "0123", "-"])


if __name__ == "__main__":
    unittest.main()
