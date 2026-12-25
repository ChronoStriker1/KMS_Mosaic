import pathlib
import subprocess
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class DisplayMasterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        probe = tmp / "probe.c"
        probe.write_text(
            textwrap.dedent(
                """
                #include "display.c"
                static int attempts, slept_ms, free_after_ms, stop_after_ms, busy_errno;
                static volatile sig_atomic_t stop;
                int drmSetMaster(int fd) {
                    (void)fd;
                    ++attempts;
                    if (slept_ms >= free_after_ms) return 0;
                    errno = busy_errno;
                    return -1;
                }
                int usleep(useconds_t us) {
                    slept_ms += us / 1000;
                    if (slept_ms >= stop_after_ms) stop = 1;
                    return 0;
                }
                static void report(void) { printf("attempts=%d slept_ms=%d\\n", attempts, slept_ms); }
                int main(int argc, char **argv) {
                    (void)argc;
                    free_after_ms = atoi(argv[1]);
                    stop_after_ms = atoi(argv[2]);
                    busy_errno = atoi(argv[3]);
                    atexit(report);
                    display_wait_for_master(7, &stop);
                    printf("continued ");
                    return 0;
                }
                """
            ),
            encoding="utf-8",
        )
        flags = subprocess.run(
            ["pkg-config", "--cflags", "libdrm", "gbm", "egl", "glesv2"], check=True, capture_output=True, text=True,
        ).stdout.split()
        cls.binary = tmp / "probe"
        subprocess.run(
            ["cc", "-std=c11", "-ffunction-sections", "-Wl,--gc-sections",
             f"-I{REPO_ROOT / 'src'}", *flags, str(probe), "-o", str(cls.binary)],
            check=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_probe(self, free_after_ms: int, stop_after_ms: int = 99999, busy_errno: int = 16) -> str:
        result = subprocess.run(
            [str(self.binary), str(free_after_ms), str(stop_after_ms), str(busy_errno)],
            check=True, capture_output=True, text=True, timeout=10,
        )
        return result.stdout.strip()

    def test_free_display_needs_no_wait(self) -> None:
        self.assertEqual(self.run_probe(0), "continued attempts=1 slept_ms=0")

    def test_waits_for_another_program_to_release_the_display(self) -> None:
        self.assertEqual(self.run_probe(1500), "continued attempts=16 slept_ms=1500")
        self.assertEqual(self.run_probe(5000), "continued attempts=51 slept_ms=5000")

    def test_gives_up_after_ten_seconds(self) -> None:
        self.assertEqual(self.run_probe(60000), "continued attempts=100 slept_ms=10000")

    def test_stop_ends_the_wait(self) -> None:
        self.assertEqual(self.run_probe(60000, stop_after_ms=300), "attempts=3 slept_ms=300")

    def test_missing_permission_is_not_retried(self) -> None:
        self.assertEqual(self.run_probe(60000, busy_errno=13), "continued attempts=1 slept_ms=0")


if __name__ == "__main__":
    unittest.main()
