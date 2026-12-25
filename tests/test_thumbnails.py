import io
import pathlib
import shlex
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote

from tools import kms_mosaic_web


ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic"


def write_clip(path: pathlib.Path, width: int, height: int, seconds: int) -> None:
    av = kms_mosaic_web.av
    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        for _ in range(seconds * 10):
            frame = av.VideoFrame(width, height, "yuv420p")
            for plane, value in zip(frame.planes, (81, 90, 240)):
                plane.update(bytes([value]) * plane.buffer_size)
            container.mux(stream.encode(frame))
        container.mux(stream.encode(None))


@unittest.skipIf(kms_mosaic_web.av is None, "PyAV is not installed")
class ThumbnailRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.cache = self.root / "thumbs"
        self.server = kms_mosaic_web.ReusableThreadingHTTPServer(("127.0.0.1", 0), kms_mosaic_web.Handler)
        self.server.app_config = kms_mosaic_web.WebConfig(
            config_path=self.root / "kms_mosaic.conf",
            host="127.0.0.1",
            port=0,
            snapshot_request_path=self.root / "request",
            preview_lease_path=self.root / "lease",
            snapshot_output_path=self.root / "preview",
            thumb_cache_dir=self.cache,
        )
        self.server.thumbnails = kms_mosaic_web.ThumbnailRenderer()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.thumbnails.close)

    def queue(self, *paths: pathlib.Path) -> None:
        lines = [f"--pane-video 1 {shlex.quote(str(path))}\n" for path in paths]
        self.server.app_config.config_path.write_text("--pane-count 1\n--pane-media 1\n" + "".join(lines), encoding="utf-8")

    def get(self, path: pathlib.Path):
        url = f"http://127.0.0.1:{self.server.server_address[1]}/api/thumb.jpg?path={quote(str(path), safe='')}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    def size(self, jpeg: bytes) -> tuple[int, int]:
        with kms_mosaic_web.av.open(io.BytesIO(jpeg)) as container:
            frame = next(container.decode(video=0))
            return frame.width, frame.height

    def test_thumbnail_is_a_small_jpeg_with_the_duration(self) -> None:
        clip = self.root / "it's a \"clip\" #1 & 日本.mp4"
        write_clip(clip, 640, 360, 6)
        self.queue(clip)

        status, headers, body = self.get(clip)

        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertEqual(headers["X-Media-Duration"], "6.000")
        self.assertEqual(self.size(body), (320, 180))
        self.assertEqual(body[-2:], b"\xff\xd9")

    def test_replaced_file_gets_a_new_thumbnail(self) -> None:
        clip = self.root / "clip.mp4"
        write_clip(clip, 640, 360, 6)
        self.queue(clip)
        self.get(clip)
        write_clip(clip, 360, 640, 2)

        _, headers, body = self.get(clip)

        self.assertEqual(self.size(body), (180, 320))
        self.assertEqual(headers["X-Media-Duration"], "2.000")

    def test_unreadable_media_is_refused_and_not_decoded_again(self) -> None:
        broken = self.root / "broken.mp4"
        broken.write_bytes(b"not a video")
        referenced = self.root / "referenced.mp4"
        write_clip(referenced, 640, 360, 2)
        playlist = self.root / "playlist.mp4"
        playlist.write_text(f"ffconcat version 1.0\nfile '{referenced}'\n", encoding="utf-8")
        self.queue(broken, playlist, self.root / "missing.mp4", self.root)

        self.assertEqual(self.get(broken)[0], 404)
        self.assertEqual(self.get(playlist)[0], 404)
        self.assertEqual(self.get(self.root / "missing.mp4")[0], 404)
        self.assertEqual(self.get(self.root)[0], 404)
        self.server.thumbnails.close()
        self.assertEqual(self.get(broken)[0], 404)
        self.assertIsNone(self.server.thumbnails.process)

    def test_file_outside_the_queue_is_refused(self) -> None:
        queued = self.root / "queued.mp4"
        other = self.root / "other.mp4"
        write_clip(queued, 640, 360, 2)
        write_clip(other, 640, 360, 2)
        self.queue(queued)

        self.assertEqual(self.get(queued)[0], 200)
        self.assertEqual(self.get(other)[0], 404)
        self.assertEqual(self.get(self.root / "sub" / ".." / "other.mp4")[0], 404)


class ThumbnailProxyTests(unittest.TestCase):
    def test_plugin_page_requests_thumbnails_through_the_proxy(self) -> None:
        page = (PLUGIN / "KMSMosaic.page").read_text(encoding="utf-8")
        actions = (PLUGIN / "include" / "actions.php").read_text(encoding="utf-8")

        self.assertIn(".replaceAll('/api/thumb.jpg?path=', `${kmsActionUrl}?action=backend_thumb&path=`)", page)
        self.assertIn("stream_backend_response('GET', $backend . '/api/thumb.jpg?path=' . rawurlencode($path));", actions)
        self.assertIn("'x-media-duration' => 'X-Media-Duration',", actions)
        self.assertIn("curl_setopt($ch, CURLOPT_LOW_SPEED_TIME, 120);", actions)
        self.assertIn(
            "header('X-Accel-Buffering: no');\n    stream_backend_response('GET', $backend . '/api/media?path=' . rawurlencode($path));",
            actions,
        )


if __name__ == "__main__":
    unittest.main()
