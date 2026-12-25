import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
ACTIONS_PHP = ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic" / "include" / "actions.php"


class UnraidActionsProxyTests(unittest.TestCase):
    def test_backend_media_uses_streaming_proxy(self) -> None:
        src = ACTIONS_PHP.read_text(encoding="utf-8")
        self.assertIn("function stream_backend_response($method, $url, $content_type = null)", src)
        self.assertIn("curl_setopt($ch, CURLOPT_WRITEFUNCTION", src)
        self.assertIn("curl_setopt($ch, CURLOPT_HEADERFUNCTION", src)
        self.assertIn("if ($action === 'backend_media') {", src)
        self.assertIn("stream_backend_response('GET', $backend . '/api/media?path=' . rawurlencode($path));", src)

    def test_backend_connectors_falls_back_to_wrapper_json_output(self) -> None:
        src = ACTIONS_PHP.read_text(encoding="utf-8")
        self.assertIn("if ($action === 'backend_connectors') {", src)
        self.assertIn("?? run_web_wrapper($web_wrapper, $cfg['CONFIG_PATH'], ['--dump-connectors']);", src)

    def test_backend_api_proxy_is_explicitly_allowlisted(self) -> None:
        src = ACTIONS_PHP.read_text(encoding="utf-8")
        self.assertIn("function validate_backend_api_path($path)", src)
        self.assertIn("if (!in_array($endpoint, $allowed, true))", src)
        self.assertIn("if ($action === 'backend_api') {", src)
        for path in (
            "/api/scenes",
            "/api/templates",
            "/api/panes/restart",
            "/api/history/diff",
            "/api/webrtc-close",
            "/api/webrtc-keepalive",
        ):
            self.assertIn(f"'{path}'", src)
        self.assertNotIn("/api/monitors", src)
        self.assertIn("proxy_backend_request($method, $backend . $path, $body, $content_type)", src)


if __name__ == "__main__":
    unittest.main()
