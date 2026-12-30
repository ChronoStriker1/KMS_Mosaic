import os
import pathlib
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = r"""
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <malloc.h>
#include "app.h"

int mallopt(int param, int value) {
    fprintf(stderr, "arena_max=%d\n", param == M_ARENA_MAX ? value : -1);
    return 1;
}

int app_run(int argc, char **argv, int *debug, volatile sig_atomic_t *stop) {
    (void)argc, (void)argv, (void)debug;
    const char *signal_number = getenv("PROBE_SIGNAL");
    if (!signal_number) return APP_RUN_RELOAD;
    raise(atoi(signal_number));
    return *stop ? 20 : 21;
}
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class MainProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = pathlib.Path(cls._tmp.name)
        (tmp / "probe.c").write_text(PROBE, encoding="utf-8")
        cls.binary = tmp / "kms_mosaic"
        subprocess.run(
            ["cc", "-std=c11", f"-I{REPO_ROOT / 'src'}", str(REPO_ROOT / "src" / "kms_mosaic.c"), str(tmp / "probe.c"),
             "-o", str(cls.binary)],
            check=True,
        )
        cls.relaunched = tmp / "relaunched"
        cls.relaunched.write_text('#!/bin/sh\necho "relaunched $*"\n', encoding="utf-8")
        cls.relaunched.chmod(0o755)

    def run_main(self, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(self.binary), "--config", "x"], capture_output=True, text=True, timeout=10,
            env={"PATH": os.environ["PATH"], **env},
        )

    def test_config_reload_is_handed_to_the_supervisor(self) -> None:
        result = self.run_main(KMS_MOSAIC_SUPERVISED_RELOAD="1", KMS_MOSAIC_REEXEC=str(self.relaunched))
        self.assertEqual((result.returncode, result.stdout), (75, ""))

    def test_config_reload_without_a_supervisor_relaunches_the_wrapper(self) -> None:
        for env in ({}, {"KMS_MOSAIC_SUPERVISED_RELOAD": "0"}):
            result = self.run_main(KMS_MOSAIC_REEXEC=str(self.relaunched), **env)
            self.assertEqual((result.returncode, result.stdout), (0, "relaunched --config x\n"))

    def test_interrupt_and_terminate_request_a_clean_stop(self) -> None:
        for signal_number in ("2", "15"):
            self.assertEqual(self.run_main(PROBE_SIGNAL=signal_number).returncode, 20)

    def test_malloc_arenas_are_limited_unless_the_environment_sets_them(self) -> None:
        self.assertIn("arena_max=4\n", self.run_main(PROBE_SIGNAL="15").stderr)
        self.assertNotIn("arena_max", self.run_main(PROBE_SIGNAL="15", MALLOC_ARENA_MAX="2").stderr)


if __name__ == "__main__":
    unittest.main()
