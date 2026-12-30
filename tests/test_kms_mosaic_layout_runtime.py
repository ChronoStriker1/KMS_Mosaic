import itertools
import pathlib
import subprocess
import tempfile
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = 1921, 1083
OVERLAY = 6
PROBE = r"""
#include <stdio.h>
#include <stdlib.h>
#include "layout.h"

int main(void) {
    int mode, visibility, count, media, fullscreen;
    char tree[256];
    while (scanf("%d %d %d %d %d %255s", &mode, &visibility, &count, &media, &fullscreen, tree) == 6) {
        pane_media_config *panes = calloc((size_t)count, sizeof(*panes));
        int *perm = calloc((size_t)count, sizeof(*perm));
        for (int i = 0; i < count; ++i) {
            panes[i].enabled = media >> i & 1;
            perm[i] = i;
        }
        mosaic_layout layout = {0};
        if (!mosaic_layout_init(&layout, count)) return 2;
        compute_mosaic_layout(1921, 1083, mode, 0, 0, count, tree[0] == '-' ? NULL : tree, ROT_0, perm,
                              (visibility_mode_t)visibility, panes, false, fullscreen >= 0, fullscreen, &layout);
        for (int i = 0; i < count; ++i) {
            pane_layout *p = &layout.role_layouts[i];
            printf("%d,%d,%d,%d ", p->x, p->y, p->w, p->h);
        }
        printf("\n");
        mosaic_layout_destroy(&layout);
        free(panes);
        free(perm);
    }
    return 0;
}
"""


class KmsMosaicLayoutRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "mpv").mkdir()
        (tmp / "mpv" / "client.h").write_text("typedef struct mpv_handle mpv_handle;\n", encoding="utf-8")
        (tmp / "vterm.h").write_text("#include <stddef.h>\n", encoding="utf-8")
        (tmp / "probe.c").write_text(PROBE, encoding="utf-8")
        cls.binary = tmp / "probe"
        subprocess.run(
            ["cc", "-std=c11", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
             f"-I{tmp}", f"-I{REPO_ROOT / 'src'}", str(REPO_ROOT / "src" / "layout.c"), str(tmp / "probe.c"),
             "-o", str(cls.binary)],
            check=True, capture_output=True, text=True,
        )

    def layouts(self, cases):
        lines = "".join(
            f"{mode} {visibility} {count} {media} {fullscreen} {tree}\n"
            for mode, visibility, count, media, fullscreen, tree in cases
        )
        result = subprocess.run([str(self.binary)], input=lines, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [
            [tuple(map(int, pane.split(","))) for pane in line.split()] for line in result.stdout.splitlines()
        ]

    def test_visible_panes_fill_the_screen_and_hidden_panes_get_no_space(self):
        cases = [
            (mode, visibility, count, media, -1, "-")
            for mode, visibility, count in itertools.product(range(OVERLAY), range(3), range(1, 7))
            for media in range(1 << count)
        ]
        for case, panes in zip(cases, self.layouts(cases), strict=True):
            _, visibility, count, media, _, _ = case
            shown = {
                0: range(count),
                1: [i for i in range(count) if not media >> i & 1],
                2: [i for i in range(count) if media >> i & 1],
            }[visibility]
            for i in set(range(count)) - set(shown):
                self.assertEqual(panes[i], (0, 0, 0, 0), case)
            if not shown:
                continue
            self.assertEqual(sum(panes[i][2] * panes[i][3] for i in shown), WIDTH * HEIGHT, case)
            for i in shown:
                x, y, w, h = panes[i]
                self.assertTrue(w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= WIDTH and y + h <= HEIGHT, case)
            for (ax, ay, aw, ah), (bx, by, bw, bh) in itertools.combinations([panes[i] for i in shown], 2):
                self.assertFalse(ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah, case)

    def test_split_tree_places_panes_and_reflows_when_one_is_hidden(self):
        tree = "col:25(2,row:50(0,1))"
        everything, without_media, fullscreen = self.layouts([
            (1, 0, 3, 0b100, -1, tree), (1, 1, 3, 0b100, -1, tree), (1, 0, 3, 0b100, 1, tree),
        ])
        self.assertEqual(everything[2], (0, 0, 480, 1083))
        self.assertEqual({everything[0][0], everything[1][0]}, {480})
        self.assertEqual({everything[0][2], everything[1][2]}, {1441})
        self.assertEqual(everything[0][3] + everything[1][3], 1083)
        self.assertEqual(without_media[2], (0, 0, 0, 0))
        self.assertEqual(without_media[0][2] + without_media[1][2], 1921)
        self.assertEqual(fullscreen[1], (0, 0, 1921, 1083))


if __name__ == "__main__":
    unittest.main()
