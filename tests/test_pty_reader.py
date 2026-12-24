import pathlib
import subprocess
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PATTERN = b"abcdefghijklmnopqrstuvwxyz"


class PtyReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = pathlib.Path(cls._tmp.name)
        probe = tmp / "pty_reader_probe.c"
        probe.write_text(
            textwrap.dedent(
                """
                #define _GNU_SOURCE
                #include <fcntl.h>
                #include <poll.h>
                #include <stdio.h>
                #include <stdlib.h>
                #include <string.h>
                #include <sys/wait.h>
                #include <unistd.h>
                #include "pty_reader.h"

                static int wait_readable(int fd, int timeout_ms) {
                    struct pollfd p = {.fd = fd, .events = POLLIN};
                    return poll(&p, 1, timeout_ms) == 1;
                }

                int main(int argc, char **argv) {
                    size_t total = strtoul(argv[1], NULL, 10);
                    int stop_early = argc > 2 && strcmp(argv[2], "stop") == 0;
                    int done[2];
                    if (pipe(done) < 0) return 2;
                    int master = posix_openpt(O_RDWR | O_NOCTTY);
                    if (master < 0 || grantpt(master) < 0 || unlockpt(master) < 0) return 2;
                    pid_t pid = fork();
                    if (pid == 0) {
                        int tty = open(ptsname(master), O_RDWR | O_NOCTTY);
                        close(master);
                        for (size_t sent = 0; sent < total; ++sent) {
                            static char out[4096];
                            size_t n = total - sent < sizeof(out) ? total - sent : sizeof(out);
                            for (size_t i = 0; i < n; ++i) out[i] = 'a' + (char)((sent + i) % 26);
                            ssize_t w = write(tty, out, n);
                            if (w <= 0) _exit(1);
                            sent += (size_t)w - 1;
                        }
                        if (write(done[1], "x", 1) != 1) _exit(1);
                        _exit(0);
                    }
                    fcntl(master, F_SETFL, O_NONBLOCK);
                    pty_reader *r = pty_reader_start(master);
                    if (!r) return 3;
                    fprintf(stderr, "finished_unread=%d\\n", wait_readable(done[0], 3000));
                    if (!stop_early) {
                        for (size_t got = 0; got < total;) {
                            if (!wait_readable(pty_reader_wake_fd(r), 3000)) return 4;
                            const char *data;
                            size_t n = pty_reader_take(r, &data);
                            fwrite(data, 1, n, stdout);
                            got += n;
                        }
                        waitpid(pid, NULL, 0);
                        const char *data;
                        for (int i = 0; i < 3; ++i) {
                            if (!wait_readable(pty_reader_wake_fd(r), 3000)) return 5;
                            if (pty_reader_take(r, &data) != 0) return 6;
                        }
                        fprintf(stderr, "stays_ready_after_exit=1\\n");
                    }
                    alarm(5);
                    pty_reader_stop(r);
                    close(master);
                    fprintf(stderr, "stopped=1\\n");
                    return 0;
                }
                """
            ),
            encoding="utf-8",
        )
        cls.binary = tmp / "pty_reader_probe"
        subprocess.run(
            ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{REPO_ROOT / 'src'}",
             str(REPO_ROOT / "src" / "pty_reader.c"), str(probe), "-pthread", "-o", str(cls.binary)],
            check=True,
            capture_output=True,
            text=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_probe(self, *args: str) -> tuple[bytes, str]:
        result = subprocess.run([str(self.binary), *args], capture_output=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout, result.stderr.decode()

    def test_program_finishes_writing_while_the_main_thread_is_stalled(self) -> None:
        out, log = self.run_probe("300000")
        self.assertIn("finished_unread=1", log)
        self.assertEqual(len(out), 300000)
        self.assertEqual(out, (PATTERN * 11539)[:300000])
        self.assertIn("stays_ready_after_exit=1", log)

    def test_flooding_program_is_held_back_without_losing_output(self) -> None:
        out, log = self.run_probe("3000000")
        self.assertIn("finished_unread=0", log)
        self.assertEqual(out, (PATTERN * 115385)[:3000000])

    def test_stopping_with_a_full_buffer_does_not_hang(self) -> None:
        _, log = self.run_probe("3000000", "stop")
        self.assertIn("finished_unread=0", log)
        self.assertIn("stopped=1", log)


if __name__ == "__main__":
    unittest.main()
