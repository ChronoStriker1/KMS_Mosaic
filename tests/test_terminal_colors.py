import pathlib
import subprocess
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class TerminalColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        probe = tmp / "color_probe.c"
        probe.write_text(
            textwrap.dedent(
                """
                #include <stdio.h>
                #include <stdlib.h>
                #include "color.h"

                static int full_search(int r, int g, int b) {
                    int best = 15, best_d = 1 << 30;
                    for (int i = 0; i < 256; ++i) {
                        rgb8 c = color_from_index(i);
                        int d = (c.r - r) * (c.r - r) + (c.g - g) * (c.g - g) + (c.b - b) * (c.b - b);
                        if (d < best_d) { best_d = d; best = i; }
                    }
                    return best;
                }

                int main(int argc, char **argv) {
                    if (argc == 4) {
                        printf("%d\\n", color_nearest_index(atoi(argv[1]), atoi(argv[2]), atoi(argv[3])));
                        return 0;
                    }
                    int checked = 0, wrong = 0;
                    for (int r = 0; r < 256; r += 5)
                        for (int g = 0; g < 256; g += 5)
                            for (int b = 0; b < 256; b += 5) {
                                ++checked;
                                wrong += color_nearest_index(r, g, b) != full_search(r, g, b);
                            }
                    printf("%d %d\\n", checked, wrong);
                    return 0;
                }
                """
            ),
            encoding="utf-8",
        )
        cls.binary = tmp / "color_probe"
        subprocess.run(
            ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(REPO_ROOT / "src"),
             str(probe), "-o", str(cls.binary)],
            check=True, capture_output=True, text=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def probe(self, *args: int) -> str:
        return subprocess.run(
            [str(self.binary), *map(str, args)], check=True, capture_output=True, text=True, timeout=30,
        ).stdout.strip()

    def assert_indexes(self, expected: dict[tuple[int, int, int], int]) -> None:
        for rgb, index in expected.items():
            with self.subTest(rgb=rgb):
                self.assertEqual(self.probe(*rgb), str(index))

    def test_exact_cube_colours(self) -> None:
        self.assert_indexes({
            (0, 0, 95): 17,
            (95, 95, 95): 59,
            (95, 135, 175): 67,
            (215, 95, 0): 166,
            (255, 255, 215): 230,
        })

    def test_exact_greys(self) -> None:
        self.assert_indexes({(8, 8, 8): 232, (18, 18, 18): 233, (118, 118, 118): 243, (238, 238, 238): 255})

    def test_ansi_colours_win_over_equal_cube_and_grey_entries(self) -> None:
        self.assert_indexes({
            (0, 0, 0): 0,
            (128, 0, 0): 1,
            (192, 192, 192): 7,
            (128, 128, 128): 8,
            (255, 0, 0): 9,
            (0, 0, 255): 12,
            (255, 255, 255): 15,
        })

    def test_midpoints_between_cube_levels(self) -> None:
        self.assert_indexes({
            (47, 0, 215): 20,
            (48, 0, 215): 56,
            (115, 0, 215): 56,
            (116, 0, 215): 92,
        })

    def test_equal_distances_take_the_lowest_index(self) -> None:
        self.assert_indexes({
            (4, 4, 4): 0,
            (13, 13, 13): 232,
            (0, 0, 235): 12,
            (1, 53, 68): 23,
        })

    def test_colours_next_to_a_tie(self) -> None:
        self.assert_indexes({
            (5, 5, 5): 232,
            (14, 14, 14): 233,
            (0, 0, 234): 20,
            (246, 246, 246): 255,
            (247, 247, 247): 15,
        })

    def test_sampled_colours_match_a_full_palette_search(self) -> None:
        self.assertEqual(self.probe(), "140608 0")


if __name__ == "__main__":
    unittest.main()
