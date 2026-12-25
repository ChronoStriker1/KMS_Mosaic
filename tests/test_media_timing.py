import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
PROBE = """
    #include "media.c"

    int mpv_set_option_string(mpv_handle *mpv, const char *name, const char *value) {
        (void)mpv;
        if (strcmp(name, "video-timing-offset") == 0) printf("%s\\n", value);
        return 0;
    }

    int main(int argc, char **argv) {
        media_ctx media = {0};
        options_t opt = {0};
        pane_media_config pane = {.enabled = true, .video_rotate = -1};
        media_decode_device decode = {.fd = -1};
        if (argc > 1) push_pane_mpv_opt(&pane, argv[1]);
        media_apply_options(&media, &opt, &pane, &decode);
        return 0;
    }
"""


@unittest.skipUnless(sys.platform == "linux", "the compositor only builds on Linux")
class MediaTimingTests(unittest.TestCase):
    def offsets(self, *mpv_opts: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            probe = pathlib.Path(tmp) / "timing_probe.c"
            probe.write_text(textwrap.dedent(PROBE), encoding="utf-8")
            flags = subprocess.run(
                ["pkg-config", "--cflags", "--libs", "libdrm", "gbm", "egl", "glesv2", "mpv"],
                check=True, capture_output=True, text=True,
            ).stdout.split()
            subprocess.run(
                ["cc", "-std=c11", "-D_GNU_SOURCE", f"-I{REPO_ROOT / 'src'}", str(probe),
                 str(REPO_ROOT / "src" / "options.c"), str(REPO_ROOT / "src" / "layout.c"), *flags,
                 "-o", f"{tmp}/timing_probe"],
                check=True, capture_output=True, text=True,
            )
            result = subprocess.run([f"{tmp}/timing_probe", *mpv_opts], check=True, capture_output=True, text=True)
        return result.stdout.split()

    def test_frames_are_handed_out_when_they_are_due(self) -> None:
        self.assertEqual(self.offsets(), ["0"])

    def test_pane_option_still_overrides_the_offset(self) -> None:
        self.assertEqual(self.offsets("video-timing-offset=0.02"), ["0", "0.02"])


if __name__ == "__main__":
    unittest.main()
