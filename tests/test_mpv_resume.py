import json
import pathlib
import random
import shutil
import socket
import subprocess
import tempfile
import time
import unittest


SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "tools" / "mpv" / "kms_mosaic_resume.lua"


def clip(number: int, seconds: float = 0.4) -> str:
    return f"av://lavfi:color=s={16 + 2 * number}x16:d={seconds}:r=10"


class Player:
    def __init__(self, folder: pathlib.Path, shuffle: bool = False):
        address = folder / "mpv.sock"
        address.unlink(missing_ok=True)
        self.process = subprocess.Popen(
            ["mpv", "--no-config", "--idle", "--vo=null", "--ao=null", "--load-scripts=no", "--loop-playlist=yes",
             "--prefetch-playlist=yes", f"--shuffle={'yes' if shuffle else 'no'}", f"--scripts={SCRIPT}",
             f"--script-opts=kms_resume={folder / 'place'}", f"--input-ipc-server={address}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(10)
        for _ in range(200):
            try:
                self.socket.connect(str(address))
                break
            except OSError:
                time.sleep(0.05)
        self.reader = self.socket.makefile("r")
        self.clips: list[str] = []

    def send(self, *command: object) -> None:
        self.socket.sendall((json.dumps({"command": command, "async": True}) + "\n").encode())

    def load(self, clips: list[str], pause: float = 0) -> None:
        self.clips = clips
        for index, path in enumerate(clips):
            self.send("loadfile", path, "append" if index else "replace")
            if pause:
                time.sleep(pause)

    def play(self, count: int) -> list[str]:
        loaded = []
        entry = 0
        while len(loaded) < count:
            message = json.loads(self.reader.readline())
            if message.get("event") == "start-file":
                entry = message["playlist_entry_id"]
            if message.get("event") == "file-loaded":
                loaded.append(self.clips[entry - 1])
        return loaded

    def unplug(self) -> None:
        self.process.kill()
        self.process.wait()
        self.reader.close()
        self.socket.close()


@unittest.skipUnless(shutil.which("mpv"), "needs mpv")
class ResumeTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def session(self, clips: list[str], count: int, pause: float = 0, shuffle: bool = False) -> list[str]:
        player = Player(self.folder, shuffle)
        try:
            player.load(clips, pause)
            played = player.play(count)
            for _ in range(20):
                if shuffle or self.place().startswith(played[-1] + "\n"):
                    break
                time.sleep(0.01)
            return played
        finally:
            player.unplug()

    def place(self) -> str:
        return (self.folder / "place").read_text(encoding="utf-8", errors="replace")

    def test_plays_in_order_and_continues_after_being_killed(self) -> None:
        clips = [clip(n) for n in range(5)]
        self.assertEqual(self.session(clips, 3), clips[:3])
        self.assertEqual(self.place(), f"{clips[2]}\n2\n")
        self.assertEqual(self.session(clips, 4), [clips[2], clips[3], clips[4], clips[0]])
        self.assertEqual(self.session(clips, 2, pause=0.1), [clips[0], clips[1]])
        self.assertEqual(self.session(clips, 2, pause=0.1), [clips[1], clips[2]])

    def test_an_edited_list_keeps_the_place(self) -> None:
        a, b, c, d, e = (clip(n) for n in range(5))
        (self.folder / "place").write_text(f"{c}\n2\n", encoding="utf-8")
        self.assertEqual(self.session([e, c, a], 2), [c, a])
        (self.folder / "place").write_text(f"{c}\n2\n", encoding="utf-8")
        self.assertEqual(self.session([a, b, d, e], 2), [d, e])
        (self.folder / "place").write_text(f"{c}\n2\n", encoding="utf-8")
        self.assertEqual(self.session([a, b], 2), [a, b])

    def test_a_damaged_place_starts_from_the_beginning(self) -> None:
        clips = [clip(n) for n in range(3)]
        noise = random.Random(20261230)
        for damage in (b"", b"\n", bytes(noise.randrange(256) for _ in range(300))):
            with self.subTest(damage=damage[:8]):
                (self.folder / "place").write_bytes(damage)
                self.assertEqual(self.session(clips, 2), clips[:2])

    def test_shuffle_is_left_alone(self) -> None:
        (self.folder / "place").write_text("untouched", encoding="utf-8")
        self.session([clip(n) for n in range(3)], 2, shuffle=True)
        self.assertEqual(self.place(), "untouched")

    def test_a_long_list_continues_near_its_end(self) -> None:
        clips = [clip(n) for n in range(400)]
        (self.folder / "place").write_text(f"{clips[398]}\n398\n", encoding="utf-8")
        self.assertEqual(self.session(clips, 3), [clips[398], clips[399], clips[0]])


if __name__ == "__main__":
    unittest.main()
