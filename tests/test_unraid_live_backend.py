import itertools
import json
import os
import pathlib
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ROOT = pathlib.Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "unraid-plugin" / "package-root" / "usr" / "local"
WEB_SOURCE = ROOT / "tools" / "kms_mosaic_web.py"
CONFIG_TEXT = (
    "# note é\n--connector HDMI-A-2\n--pane-count 2\n--layout stack\n"
    "--pane 1 'btop --utf-force'\n--pane-media 2\n--pane-video 2 '/mnt/user/a b.mp4'\n"
)
READ_ACTIONS = ("backend_html", "backend_state", "backend_connectors")


PORTS = itertools.count(20000 + os.getpid() % 600 * 20)


def free_port():
    for port in PORTS:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port


UNRAID_PREPEND = """<?php
if (($_SERVER['REQUEST_METHOD'] ?? '') === 'POST') {
  $var = parse_ini_file('VAR_INI');
  $csrf_token = $_POST['csrf_token'] ?? ($_SERVER['HTTP_X_CSRF_TOKEN'] ?? null);
  if ($csrf_token === null || !hash_equals($var['csrf_token'], $csrf_token)) {
    http_response_code(403);
    header('Content-Type: application/json');
    exit(json_encode(['error' => 'wrong csrf_token']));
  }
  unset($_POST['csrf_token']);
  unset($_SERVER['HTTP_X_CSRF_TOKEN']);
}
"""


class OneShotCommandTests(unittest.TestCase):
    def run_with_fake_av(self, *args):
        with tempfile.TemporaryDirectory() as tmp:
            pathlib.Path(tmp, "av.py").write_text("import sys\nsys.stderr.write('av imported')\nraise ImportError\n")
            config = pathlib.Path(tmp, "kms.conf")
            config.write_text(CONFIG_TEXT, encoding="utf-8")
            return subprocess.run(
                [sys.executable, str(WEB_SOURCE), "--config", str(config), *args],
                capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": tmp},
            )

    def test_one_shot_commands_do_not_import_the_webrtc_stack(self):
        for flag in ("--print-html", "--dump-state", "--dump-connectors"):
            with self.subTest(flag=flag):
                result = self.run_with_fake_av(flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("av imported", result.stderr)

    def test_other_commands_still_import_the_webrtc_stack(self):
        self.assertIn("av imported", self.run_with_fake_av("--help").stderr)


@unittest.skipUnless(shutil.which("php"), "php is required")
class LiveBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="kms_live_backend."))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.config = self.tmp / "kms_mosaic.conf"
        self.config.write_text(CONFIG_TEXT, encoding="utf-8")
        self.calls = self.tmp / "calls.log"
        self.calls.touch()
        self.source = self.bin / "kms_mosaic_web.py"
        shutil.copy2(WEB_SOURCE, self.source)
        wrapper = (PACKAGE / "bin" / "kms_mosaic_web").read_text(encoding="utf-8")
        self.write_script("service", wrapper.replace("/usr/local/bin", str(self.bin)))
        self.write_script("kms_mosaic_web", f'#!/bin/bash\necho call >> {self.calls}\nexec {self.bin}/service "$@"\n')
        self.write_script("kms_mosaic", "#!/bin/bash\necho '1: HDMI-A-2 (connected) monitor=\"Panel\"'\n")
        self.port = free_port()
        self.cfg = self.tmp / "kms.mosaic.cfg"
        self.write_cfg()
        self.csrf_token = "TEST_CSRF_TOKEN_0123456789ABCDEF"
        self.var_ini = self.bin / "var.ini"
        self.var_ini.write_text(f'NAME="Tower"\ncsrf_token="{self.csrf_token}"\n', encoding="utf-8")
        self.prepend = self.bin / "local_prepend.php"
        self.prepend.write_text(UNRAID_PREPEND.replace("VAR_INI", str(self.var_ini)), encoding="utf-8")
        self.service_log = self.bin / "service.log"
        self.service_log.touch()
        self.write_script(
            "kms_mosaic-service",
            f'#!/bin/bash\necho "$1" >> {self.service_log}\n'
            'if [ "$1" = "status" ]; then echo \'{"kms_running":true,"web_running":true}\'; fi\n',
        )
        actions = (PACKAGE / "emhttp" / "plugins" / "kms.mosaic" / "include" / "actions.php").read_text(encoding="utf-8")
        actions = actions.replace('"/boot/config/plugins/{$plugin}/{$plugin}.cfg"', f'"{self.cfg}"')
        actions = actions.replace(
            '"/usr/local/emhttp/plugins/{$plugin}/scripts/kms_mosaic-service"',
            f'"{self.bin / "kms_mosaic-service"}"',
        )
        actions = actions.replace("/usr/local/bin", str(self.bin))
        (self.tmp / "actions.php").write_text(actions, encoding="utf-8")
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "PHP_CLI_SERVER_WORKERS": "4"}
        self.start_php()

    def write_script(self, name, text):
        path = self.bin / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def write_cfg(self, port=None, config=None):
        self.cfg.write_text(f'WEB_PORT="{port or self.port}"\nCONFIG_PATH="{config or self.config}"\n')

    def spawn(self, command, port):
        process = subprocess.Popen(
            command, env=self.env, cwd=self.tmp, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.kill, process)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                return process
            except OSError:
                time.sleep(0.05)
        self.fail(f"{command[0]} did not start")

    def kill(self, process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()

    def start_php(self, *options):
        self.php_port = free_port()
        self.php = self.spawn(
            ["php", "-d", "display_errors=1", "-d", f"auto_prepend_file={self.prepend}", *options, "-S", f"127.0.0.1:{self.php_port}", "-t", str(self.tmp)],
            self.php_port,
        )

    def start_service(self, config=None):
        return self.spawn(
            [str(self.bin / "service"), "--config", str(config or self.config), "--host", "127.0.0.1", "--port", str(self.port)],
            self.port,
        )

    def call(self, action, payload=None, csrf_token=None):
        token = self.csrf_token if csrf_token is None else csrf_token
        body = None if payload is None else urllib.parse.urlencode({"payload": payload, "csrf_token": token}).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f"http://127.0.0.1:{self.php_port}/actions.php?action={action}"
        try:
            with opener.open(url, body, timeout=90) as response:
                return response.status, response.headers["Content-Type"], response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers["Content-Type"], error.read()

    def request_raw(self, query="", form=None):
        body = None if form is None else urllib.parse.urlencode(form).encode()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = f"http://127.0.0.1:{self.php_port}/actions.php" + (f"?{query}" if query else "")
        try:
            with opener.open(url, body, timeout=30) as response:
                return response.status, response.headers["Content-Type"], response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers["Content-Type"], error.read()

    def wrapper_runs(self):
        return len(self.calls.read_text().splitlines())

    def assert_uses(self, runs, action, payload=None):
        before = self.wrapper_runs()
        result = self.call(action, payload)
        self.assertEqual(self.wrapper_runs() - before, runs, action)
        return result

    def save_payloads(self):
        state = json.loads(self.call("backend_state")[2])["state"]
        return (
            ("backend_config", json.dumps({"state": {**state, "visibility_mode": "no-video"}})),
            ("backend_raw_config", json.dumps({"raw_config": "--pane-count 1\r\n# é ☃\r--layout row\n\n"})),
            ("backend_raw_config", json.dumps({"raw_config": ""})),
            ("backend_raw_config", json.dumps({"raw_config": "".join(f"# line {n} é\n" for n in range(120000))})),
        )

    def collect(self, runs):
        results = {action: self.assert_uses(runs, action) for action in READ_ACTIONS}
        for index, (action, payload) in enumerate(self.save_payloads()):
            self.config.write_text(CONFIG_TEXT, encoding="utf-8")
            results[f"{action} {index}"] = self.assert_uses(runs, action, payload)
            results[f"file {index}"] = self.config.read_bytes()
            results[f"mode {index}"] = self.config.stat().st_mode
        self.config.write_text(CONFIG_TEXT, encoding="utf-8")
        return results

    def assert_nothing_left_behind(self):
        names = {path.name for path in self.tmp.iterdir()}
        self.assertEqual(names, {"bin", "kms_mosaic.conf", "calls.log", "kms.mosaic.cfg", "actions.php"})

    def test_live_service_answers_exactly_like_the_wrapper(self):
        stopped = self.collect(1)
        self.start_service()
        live = self.collect(0)
        self.assertEqual(live, stopped)
        self.assertEqual(live["file 1"], "--pane-count 1\r\n# é ☃\r--layout row\n\n".encode())
        self.assertEqual(live["backend_html"][:2], (200, "text/html; charset=utf-8"))
        self.assertEqual(live["backend_state"][:2], (200, "application/json"))
        self.assertEqual(json.loads(live["backend_connectors"][2])["connectors"][0]["name"], "HDMI-A-2")
        self.assert_nothing_left_behind()

    def test_saving_an_unchanged_config_still_rewrites_the_file(self):
        self.start_service()
        payload = json.dumps({"raw_config": CONFIG_TEXT})
        before = self.config.stat().st_ino
        self.assertEqual(self.assert_uses(0, "backend_raw_config", payload)[0], 200)
        self.assertNotEqual(self.config.stat().st_ino, before)
        self.assert_nothing_left_behind()

    def test_rejected_saves_report_the_same_error_and_keep_the_config(self):
        bad = ("{bad", "{}", '{"state": 5}', '{"raw_config": "\\ud800"}')
        requests = [(action, payload) for action in ("backend_config", "backend_raw_config") for payload in bad]
        stopped = [self.assert_uses(1, *request) for request in requests]
        self.start_service()
        live = [self.assert_uses(1, *request) for request in requests]
        last_line = [json.loads(body)["error"].splitlines()[-1] for _, _, body in live]
        self.assertEqual([result[:2] for result in live], [(500, "application/json")] * len(requests))
        self.assertEqual(last_line, [json.loads(body)["error"].splitlines()[-1] for _, _, body in stopped])
        self.assertEqual(self.config.read_text(encoding="utf-8"), CONFIG_TEXT)

    def test_service_running_an_older_file_is_not_used(self):
        self.start_service()
        self.assert_uses(0, "backend_state")
        stat = self.source.stat()
        text = self.source.read_text(encoding="utf-8").replace("<title>KMS Mosaic", "<title>KMS mosaic", 1)
        self.source.write_text(text, encoding="utf-8")
        os.utime(self.source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.source.stat().st_size, stat.st_size)
        self.assertIn(b"<title>KMS mosaic", self.assert_uses(1, "backend_html")[2])

    def test_service_for_another_config_is_not_used(self):
        other = self.tmp / "other.conf"
        other.write_text("--pane-count 1\n", encoding="utf-8")
        self.start_service()
        self.write_cfg(config=other)
        self.assertEqual(json.loads(self.assert_uses(1, "backend_state")[2])["raw_config"], "--pane-count 1\n")
        self.assert_uses(1, "backend_raw_config", '{"raw_config": "--pane-count 3\\n"}')
        self.assertEqual(other.read_text(encoding="utf-8"), "--pane-count 3\n")
        self.assertEqual(self.config.read_text(encoding="utf-8"), CONFIG_TEXT)

    def test_changed_port_and_foreign_server_fall_back(self):
        self.start_service()
        self.write_cfg(port=free_port())
        expected = self.assert_uses(1, "backend_state")
        self.write_cfg(port=self.php_port)
        (self.tmp / "index.php").write_text("<?php echo 'some other site';")
        self.assertEqual(self.assert_uses(1, "backend_state"), expected)

    def test_hung_service_falls_back_and_never_writes_later(self):
        service = self.start_service()
        os.killpg(service.pid, signal.SIGSTOP)
        self.assertEqual(json.loads(self.assert_uses(1, "backend_state")[2])["raw_config"], CONFIG_TEXT)
        for text in ("# first\n", "# second\n"):
            result = self.assert_uses(1, "backend_raw_config", json.dumps({"raw_config": text}))
            self.assertEqual(json.loads(result[2])["raw_config"], text)
        os.killpg(service.pid, signal.SIGCONT)
        self.assertEqual(json.loads(self.assert_uses(0, "backend_state")[2])["raw_config"], "# second\n")
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# second\n")

    def test_slow_service_is_used_until_the_timeout_and_never_writes_after_it(self):
        source = self.source.read_text(encoding="utf-8")
        marker = "                self._send_text(f\"{dump_state_json("
        slow = "                time.sleep(float(payload.get('delay', 0)))\n"
        self.source.write_text(source.replace(marker, slow + marker), encoding="utf-8")
        actions = self.tmp / "actions.php"
        actions.write_text(actions.read_text(encoding="utf-8").replace("30000", "3000"), encoding="utf-8")
        self.start_service()
        self.assert_uses(0, "backend_raw_config", '{"raw_config": "# slow\\n", "delay": 1.5}')
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# slow\n")
        self.assert_uses(1, "backend_raw_config", '{"raw_config": "# too slow\\n", "delay": 5}')
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# too slow\n")
        self.assert_uses(0, "backend_raw_config", '{"raw_config": "# newer\\n"}')
        time.sleep(3)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# newer\n")

    def test_service_that_dies_during_a_save_does_not_lose_it(self):
        source = self.source.read_text(encoding="utf-8")
        marker = "                self._send_text(f\"{dump_state_json("
        self.assertEqual(source.count(marker), 1)
        self.source.write_text(source.replace(marker, "                os._exit(1)\n" + marker), encoding="utf-8")
        service = self.start_service()
        self.assert_uses(0, "backend_state")
        result = self.assert_uses(1, "backend_raw_config", '{"raw_config": "# kept\\n"}')
        self.assertEqual(json.loads(result[2])["raw_config"], "# kept\n")
        self.assertEqual(self.config.read_text(encoding="utf-8"), "# kept\n")
        self.assertIsNotNone(service.wait(10))

    def test_missing_curl_falls_back(self):
        self.start_service()
        self.kill(self.php)
        self.start_php("-d", "disable_functions=curl_init")
        self.assertEqual(json.loads(self.assert_uses(1, "backend_state")[2])["raw_config"], CONFIG_TEXT)

    def test_http_proxy_setting_is_ignored(self):
        self.start_service()
        self.kill(self.php)
        self.env["http_proxy"] = self.env["ALL_PROXY"] = f"http://127.0.0.1:{free_port()}"
        self.start_php()
        self.assertEqual(json.loads(self.assert_uses(0, "backend_state")[2])["raw_config"], CONFIG_TEXT)

    def test_concurrent_saves_leave_one_complete_config(self):
        self.start_service()
        texts = [f"# tab {tab}\n" * 2000 for tab in range(2)]
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(
                lambda n: self.call("backend_raw_config", json.dumps({"raw_config": texts[n % 2]})), range(12),
            ))
        self.assertEqual({result[0] for result in results}, {200})
        self.assertEqual([json.loads(result[2])["raw_config"] for result in results], [texts[n % 2] for n in range(12)])
        self.assertIn(self.config.read_text(encoding="utf-8"), texts)
        self.assert_nothing_left_behind()

    def test_state_changing_actions_reject_get_and_invalid_csrf_and_accept_valid_post(self):
        before_cfg = self.cfg.read_text(encoding="utf-8")

        for query in (
            "action=save&CONFIG_PATH=$(touch+/tmp/pwned)",
            "action=start",
            "action=stop",
            "action=restart",
            "action=backend_config",
            "action=backend_raw_config",
            "action=backend_webrtc_offer",
        ):
            status, _, _ = self.request_raw(query=query)
            self.assertEqual(status, 405, query)

        self.assertEqual(self.cfg.read_text(encoding="utf-8"), before_cfg)
        self.assertEqual(self.service_log.read_text(encoding="utf-8"), "")

        for form in (
            {"action": "save", "CONFIG_PATH": "/tmp/evil.conf"},
            {"action": "save", "CONFIG_PATH": "/tmp/evil.conf", "csrf_token": "wrong"},
            {"action": "start", "csrf_token": "wrong"},
            {"action": "stop", "csrf_token": ""},
            {"action": "restart"},
        ):
            status, _, _ = self.request_raw(form=form)
            self.assertEqual(status, 403, form)

        self.assertEqual(self.cfg.read_text(encoding="utf-8"), before_cfg)
        self.assertEqual(self.service_log.read_text(encoding="utf-8"), "")

        status, _, body = self.request_raw(
            form={
                "action": "save",
                "csrf_token": self.csrf_token,
                "SERVICE": "disable",
                "WEB_SERVICE": "enable",
                "WEB_PORT": str(self.port),
                "CONFIG_PATH": str(self.config),
            }
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), {"kms_running": True, "web_running": True})
        self.assertIn('SERVICE="disable"', self.cfg.read_text(encoding="utf-8"))
        self.assertIn(f'CONFIG_PATH="{self.config}"', self.cfg.read_text(encoding="utf-8"))

        for action in ("start", "stop", "restart"):
            status, _, body = self.request_raw(form={"action": action, "csrf_token": self.csrf_token})
            self.assertEqual(status, 200, body)

        status, _, body = self.request_raw(query="action=status")
        self.assertEqual(status, 200, body)
        self.assertEqual(
            self.service_log.read_text(encoding="utf-8").splitlines(),
            ["restart", "status", "start", "status", "stop", "status", "restart", "status", "status"],
        )

    def start_recording_backend(self):
        requests = []

        class Backend(BaseHTTPRequestHandler):
            def do_GET(self):
                length = int(self.headers.get("Content-Length") or 0)
                requests.append((self.command, self.path, self.headers.get("Range"), self.rfile.read(length)))
                body = b"0123456789"
                self.send_response(206 if self.headers.get("Range") else 200)
                for name, value in (
                    ("Content-Type", "video/mp4"), ("Content-Length", str(len(body))), ("Content-Range", "bytes 0-9/99"),
                    ("X-Media-Duration", "6.000"), ("Cache-Control", "max-age=60"), ("Set-Cookie", "secret=1"),
                ):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", self.port), Backend)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return requests

    def test_media_and_thumbnails_are_streamed_with_their_headers(self):
        requests = self.start_recording_backend()
        path = "/mnt/user/a b&c é.mp4"
        quoted = urllib.parse.quote(path, safe="")
        for action, endpoint, unbuffered in (("backend_media", "media", "no"), ("backend_thumb", "thumb.jpg", None)):
            with self.subTest(action=action):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{self.php_port}/actions.php?action={action}&path={quoted}",
                    headers={"Range": "bytes=0-9"},
                )
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as response:
                    self.assertEqual((response.status, response.read()), (206, b"0123456789"))
                    self.assertEqual(response.headers["Content-Type"], "video/mp4")
                    self.assertEqual(response.headers["Content-Range"], "bytes 0-9/99")
                    self.assertEqual(response.headers["X-Media-Duration"], "6.000")
                    self.assertEqual(response.headers["X-Accel-Buffering"], unbuffered)
                    self.assertIsNone(response.headers["Set-Cookie"])
                self.assertEqual(requests.pop(), ("GET", f"/api/{endpoint}?path={quoted}", "bytes=0-9", b""))

    def test_only_known_editor_requests_reach_the_web_service(self):
        requests = self.start_recording_backend()

        def ask(path, form=None):
            return self.request_raw(f"action=backend_api&path={urllib.parse.quote(path, safe='')}", form)[0]

        self.assertEqual(ask("/api/history/diff?id=5"), 200)
        self.assertEqual(ask("/api/scenes/apply", {"payload": '{"id": "é"}', "csrf_token": self.csrf_token}), 200)
        self.assertEqual(
            requests, [("GET", "/api/history/diff?id=5", None, b""), ("POST", "/api/scenes/apply", None, '{"id": "é"}'.encode())],
        )
        for path in (
            "", "/api/monitors", "/api/config", "/api/health/../config", "http://127.0.0.1/api/health",
            "//evil.example/api/health", "/api/health\r\nX-Evil: 1",
        ):
            self.assertEqual(ask(path), 500, path)
        self.assertEqual(len(requests), 2)

    def test_scene_schedules_are_saved_and_deleted_through_the_plugin_page(self):
        self.start_service()

        def ask(path, payload=None):
            form = None if payload is None else {"payload": json.dumps(payload), "csrf_token": self.csrf_token}
            status, _, body = self.request_raw(f"action=backend_api&path={urllib.parse.quote(path, safe='')}", form)
            self.assertEqual(status, 200, body)
            return json.loads(body)

        state = json.loads(self.call("backend_state")[2])["state"]
        scene = ask("/api/scenes/save", {"name": "Évening", "state": state})["scene"]["id"]
        for at_time, days in (("07:30", [1, 3]), ("23:59", [0, 6])):
            ask("/api/schedules/save", {"scene_id": scene, "time": at_time, "days": days})
        saved = ask("/api/scenes")["schedules"]
        self.assertEqual(
            [(item["scene_id"], item["time"], item["days"], item["enabled"]) for item in saved],
            [(scene, "07:30", [1, 3], True), (scene, "23:59", [0, 6], True)],
        )
        ask("/api/schedules/delete", {"id": saved[0]["id"]})
        self.assertEqual(ask("/api/scenes")["schedules"], saved[1:])

    def test_saving_plugin_settings_preserves_existing_log_enable(self) -> None:
        self.cfg.write_text(
            f'SERVICE="enable"\nWEB_SERVICE="enable"\nWEB_PORT="{self.port}"\n'
            f'CONFIG_PATH="{self.config}"\nLOG_ENABLE="enable"\n',
            encoding="utf-8",
        )
        status, _, body = self.request_raw(
            form={
                "action": "save",
                "csrf_token": self.csrf_token,
                "SERVICE": "enable",
                "WEB_SERVICE": "enable",
                "WEB_PORT": str(self.port),
                "CONFIG_PATH": str(self.config),
            }
        )
        self.assertEqual(status, 200, body)
        self.assertIn('LOG_ENABLE="enable"', self.cfg.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
