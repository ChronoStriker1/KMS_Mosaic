<?php

$plugin = 'kms.mosaic';
$cfg_file = "/boot/config/plugins/{$plugin}/{$plugin}.cfg";
$var_ini_file = '/var/local/emhttp/var.ini';
$service_script = "/usr/local/emhttp/plugins/{$plugin}/scripts/kms_mosaic-service";
$web_wrapper = "/usr/local/bin/kms_mosaic_web";
$web_source = "/usr/local/bin/kms_mosaic_web.py";

function read_csrf_token($var_ini_file) {
  if (!is_string($var_ini_file) || !is_readable($var_ini_file)) return '';
  $lines = @file($var_ini_file, FILE_IGNORE_NEW_LINES);
  if (!is_array($lines)) return '';
  foreach ($lines as $line) {
    if (preg_match('/^\s*csrf_token\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s#;]*))/', $line, $m)) {
      if (isset($m[1]) && $m[1] !== '') return $m[1];
      if (isset($m[2]) && $m[2] !== '') return $m[2];
      if (isset($m[3]) && $m[3] !== '') return $m[3];
      return '';
    }
  }
  return '';
}

function require_post_csrf($var_ini_file) {
  $method = strtoupper((string)($_SERVER['REQUEST_METHOD'] ?? 'GET'));
  if ($method !== 'POST') {
    http_response_code(405);
    header('Content-Type: application/json');
    echo json_encode(['error' => 'POST required']);
    exit;
  }
  $expected = read_csrf_token($var_ini_file);
  $provided = (string)($_POST['csrf_token'] ?? $_GET['csrf_token'] ?? '');
  if ($expected === '' || $provided === '' || !hash_equals($expected, $provided)) {
    http_response_code(403);
    header('Content-Type: application/json');
    echo json_encode(['error' => 'Invalid CSRF token']);
    exit;
  }
}

function read_plugin_cfg_file($cfg_file) {
  $defaults = [
    'SERVICE' => 'enable',
    'WEB_SERVICE' => 'enable',
    'WEB_PORT' => '8788',
    'CONFIG_PATH' => '/boot/config/kms_mosaic.conf',
    'LOG_ENABLE' => 'disable',
  ];
  $cfg = file_exists($cfg_file) ? parse_ini_file($cfg_file) : [];
  return array_merge($defaults, is_array($cfg) ? $cfg : []);
}

function write_plugin_cfg_file($cfg_file, $cfg) {
  $lines = [];
  foreach ($cfg as $key => $value) {
    if (!is_string($key) || !preg_match('/^[A-Z0-9_]+$/', $key)) continue;
    $clean = str_replace(["\r", "\n", "\0"], '', (string)$value);
    $safe = str_replace('"', '\"', $clean);
    $lines[] = sprintf('%s="%s"', $key, $safe);
  }
  file_put_contents($cfg_file, implode("\n", $lines) . "\n");
}

function run_service_command($service_script, $command) {
  $cmd = escapeshellcmd($service_script) . ' ' . escapeshellarg($command);
  return shell_exec($cmd);
}

function backend_base_url($cfg) {
  $port = (int)($cfg['WEB_PORT'] ?? 8788);
  if ($port < 1 || $port > 65535) $port = 8788;
  return "http://127.0.0.1:{$port}";
}

function run_web_wrapper($web_wrapper, $config_path, $args = []) {
  $parts = [escapeshellcmd($web_wrapper), '--config', escapeshellarg($config_path)];
  foreach ($args as $arg) {
    $parts[] = escapeshellarg($arg);
  }
  $cmd = implode(' ', $parts) . ' 2>&1';
  exec($cmd, $output, $code);
  if ($code !== 0) {
    throw new RuntimeException(trim(implode("\n", $output)) ?: 'kms_mosaic_web helper failed');
  }
  return implode("\n", $output);
}

function run_web_wrapper_with_temp_json($web_wrapper, $config_path, $flag, $json_text) {
  $tmp = tempnam(sys_get_temp_dir(), 'kmsmosaic_');
  if ($tmp === false) throw new RuntimeException('Unable to create temp file');
  file_put_contents($tmp, $json_text);
  try {
    return run_web_wrapper($web_wrapper, $config_path, [$flag, $tmp]);
  } finally {
    @unlink($tmp);
  }
}

function request_live_backend($url, $timeout_ms, $body = null) {
  $ch = curl_init($url);
  curl_setopt_array($ch, [
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_PROXY => '',
    CURLOPT_CONNECTTIMEOUT_MS => 1000,
    CURLOPT_TIMEOUT_MS => $timeout_ms,
  ]);
  if ($body !== null) {
    curl_setopt_array($ch, [
      CURLOPT_POSTFIELDS => $body,
      CURLOPT_HTTPHEADER => ['Content-Type: application/json', 'Expect:'],
    ]);
  }
  $response = curl_exec($ch);
  return $response !== false && curl_getinfo($ch, CURLINFO_RESPONSE_CODE) === 200 ? $response : null;
}

function run_live_backend($backend, $web_source, $config_path, $command, $body = null) {
  if (!function_exists('curl_init') || !is_file($web_source)) return null;
  $key = sha1(sha1_file($web_source) . "\n" . $config_path);
  $base = "{$backend}/api/one-shot/{$key}";
  if (request_live_backend("{$base}/key", 1000) !== $key) return null;
  return request_live_backend("{$base}/{$command}", 30000, $body);
}

function write_config_atomic($config_path, $text) {
  $dir = realpath(dirname($config_path));
  $tmp = $dir === false ? false : @tempnam($dir, '.kms_mosaic.');
  if ($tmp === false) return false;
  $written = dirname($tmp) === $dir
    && @file_put_contents($tmp, $text) === strlen($text)
    && @rename($tmp, $config_path);
  if (!$written) @unlink($tmp);
  return $written;
}

function save_with_live_backend($backend, $web_source, $config_path, $command, $json_text) {
  $result = run_live_backend($backend, $web_source, $config_path, $command, $json_text);
  if ($result === null) return null;
  [$output, $text] = explode("\n", $result, 2);
  return write_config_atomic($config_path, $text) ? $output : null;
}

function proxy_backend_request($method, $url, $body = null, $content_type = null) {
  if (!function_exists('curl_init')) {
    throw new RuntimeException('curl is required for backend proxying');
  }

  $headers = [];
  if ($content_type) $headers[] = "Content-Type: {$content_type}";
  if (!empty($_SERVER['HTTP_RANGE'])) $headers[] = "Range: {$_SERVER['HTTP_RANGE']}";

  $ch = curl_init($url);
  curl_setopt($ch, CURLOPT_CUSTOMREQUEST, $method);
  curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
  curl_setopt($ch, CURLOPT_HEADER, true);
  curl_setopt($ch, CURLOPT_FOLLOWLOCATION, false);
  curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 5);
  curl_setopt($ch, CURLOPT_TIMEOUT, 120);
  if ($headers) curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);
  if ($body !== null) curl_setopt($ch, CURLOPT_POSTFIELDS, $body);

  $raw = curl_exec($ch);
  if ($raw === false) {
    $error = curl_error($ch);
    curl_close($ch);
    throw new RuntimeException($error ?: 'Unable to reach preview backend');
  }

  $status = curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
  $header_size = curl_getinfo($ch, CURLINFO_HEADER_SIZE);
  curl_close($ch);

  $header_blob = substr($raw, 0, $header_size);
  $body_blob = substr($raw, $header_size);
  $headers_out = [];

  foreach (preg_split("/\r\n|\n|\r/", trim($header_blob)) as $line) {
    if ($line === '' || stripos($line, 'HTTP/') === 0) continue;
    $parts = explode(':', $line, 2);
    if (count($parts) !== 2) continue;
    $name = trim($parts[0]);
    $value = trim($parts[1]);
    if ($name === '') continue;
    $headers_out[strtolower($name)] = $value;
  }

  return [
    'status' => $status,
    'headers' => $headers_out,
    'body' => $body_blob,
  ];
}

function stream_backend_response($method, $url, $content_type = null) {
  if (!function_exists('curl_init')) {
    throw new RuntimeException('curl is required for backend proxying');
  }

  $headers = [];
  if ($content_type) $headers[] = "Content-Type: {$content_type}";
  if (!empty($_SERVER['HTTP_RANGE'])) $headers[] = "Range: {$_SERVER['HTTP_RANGE']}";

  $allowed_headers = [
    'content-type' => 'Content-Type',
    'content-length' => 'Content-Length',
    'accept-ranges' => 'Accept-Ranges',
    'content-range' => 'Content-Range',
    'cache-control' => 'Cache-Control',
    'x-media-duration' => 'X-Media-Duration',
  ];
  $status = 200;
  $header_lines = [];
  $sent_headers = false;

  $ch = curl_init($url);
  curl_setopt($ch, CURLOPT_CUSTOMREQUEST, $method);
  curl_setopt($ch, CURLOPT_RETURNTRANSFER, false);
  curl_setopt($ch, CURLOPT_FOLLOWLOCATION, false);
  curl_setopt($ch, CURLOPT_CONNECTTIMEOUT, 5);
  curl_setopt($ch, CURLOPT_LOW_SPEED_LIMIT, 1);
  curl_setopt($ch, CURLOPT_LOW_SPEED_TIME, 120);
  if ($headers) curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);
  curl_setopt($ch, CURLOPT_HEADERFUNCTION, function($ch, $line) use (&$status, &$header_lines, &$sent_headers, $allowed_headers) {
    $trimmed = trim($line);
    if ($trimmed === '') {
      if (!$sent_headers) {
        http_response_code($status);
        foreach ($header_lines as $name => $value) {
          if (isset($allowed_headers[$name])) {
            header($allowed_headers[$name] . ': ' . $value);
          }
        }
        $sent_headers = true;
      }
      return strlen($line);
    }
    if (stripos($trimmed, 'HTTP/') === 0) {
      $header_lines = [];
      if (preg_match('#^HTTP/\S+\s+(\d{3})#', $trimmed, $m)) {
        $status = (int)$m[1];
      }
      return strlen($line);
    }
    $parts = explode(':', $trimmed, 2);
    if (count($parts) === 2) {
      $name = strtolower(trim($parts[0]));
      $value = trim($parts[1]);
      if ($name !== '') $header_lines[$name] = $value;
    }
    return strlen($line);
  });
  curl_setopt($ch, CURLOPT_WRITEFUNCTION, function($ch, $data) use (&$sent_headers, &$status, &$header_lines, $allowed_headers) {
    if (!$sent_headers) {
      http_response_code($status);
      foreach ($header_lines as $name => $value) {
        if (isset($allowed_headers[$name])) {
          header($allowed_headers[$name] . ': ' . $value);
        }
      }
      $sent_headers = true;
    }
    echo $data;
    return strlen($data);
  });

  $ok = curl_exec($ch);
  if ($ok === false) {
    $error = curl_error($ch);
    curl_close($ch);
    throw new RuntimeException($error ?: 'Unable to reach preview backend');
  }
  curl_close($ch);
  if (!$sent_headers) {
    http_response_code($status);
    foreach ($header_lines as $name => $value) {
      if (isset($allowed_headers[$name])) {
        header($allowed_headers[$name] . ': ' . $value);
      }
    }
  }
  exit;
}

function proxy_backend_json_post($url, $json_text) {
  $headers = [
    'Content-Type: application/json',
    'Content-Length: ' . strlen($json_text),
  ];
  $context = stream_context_create([
    'http' => [
      'method' => 'POST',
      'header' => implode("\r\n", $headers) . "\r\n",
      'content' => $json_text,
      'ignore_errors' => true,
      'timeout' => 120,
    ],
  ]);

  $body = @file_get_contents($url, false, $context);
  if ($body === false) {
    throw new RuntimeException('Unable to reach preview backend');
  }

  $status = 200;
  $content_type = 'application/json';
  $response_headers = $http_response_header ?? [];
  foreach ($response_headers as $line) {
    if (preg_match('#^HTTP/\S+\s+(\d{3})#', $line, $m)) {
      $status = (int)$m[1];
      continue;
    }
    if (stripos($line, 'Content-Type:') === 0) {
      $content_type = trim(substr($line, strlen('Content-Type:')));
    }
  }

  return [
    'status' => $status,
    'headers' => ['content-type' => $content_type],
    'body' => $body,
  ];
}

function output_proxy_response($result, $allowed_headers = []) {
  http_response_code($result['status']);
  foreach ($allowed_headers as $name) {
    $key = strtolower($name);
    if (isset($result['headers'][$key])) {
      header($name . ': ' . $result['headers'][$key]);
    }
  }
  echo $result['body'];
  exit;
}

function validate_backend_api_path($path) {
  if (!is_string($path) || $path === '' || preg_match('/[\r\n]/', $path)) {
    throw new RuntimeException('Invalid backend API path');
  }
  $parsed = parse_url($path);
  if (!is_array($parsed) || isset($parsed['scheme']) || isset($parsed['host'])) {
    throw new RuntimeException('Invalid backend API path');
  }
  $endpoint = $parsed['path'] ?? '';
  $allowed = [
    '/api/health',
    '/api/scenes',
    '/api/scenes/save',
    '/api/scenes/apply',
    '/api/scenes/delete',
    '/api/templates',
    '/api/templates/save',
    '/api/templates/delete',
    '/api/panes/restart',
    '/api/history',
    '/api/history/diff',
    '/api/history/rollback',
    '/api/webrtc-close',
    '/api/webrtc-keepalive',
  ];
  if (!in_array($endpoint, $allowed, true)) {
    throw new RuntimeException('Unsupported backend API path');
  }
  return $path;
}

$action = $_POST['action'] ?? $_GET['action'] ?? 'status';

try {
  $cfg = read_plugin_cfg_file($cfg_file);
  $backend = backend_base_url($cfg);

  if ($action === 'backend_html') {
    header('Content-Type: text/html; charset=utf-8');
    echo run_live_backend($backend, $web_source, $cfg['CONFIG_PATH'], 'html')
      ?? run_web_wrapper($web_wrapper, $cfg['CONFIG_PATH'], ['--print-html']);
    exit;
  }

  if ($action === 'backend_state') {
    header('Content-Type: application/json');
    echo run_live_backend($backend, $web_source, $cfg['CONFIG_PATH'], 'state')
      ?? run_web_wrapper($web_wrapper, $cfg['CONFIG_PATH'], ['--dump-state']);
    exit;
  }

  if ($action === 'backend_connectors') {
    header('Content-Type: application/json');
    echo run_live_backend($backend, $web_source, $cfg['CONFIG_PATH'], 'connectors')
      ?? run_web_wrapper($web_wrapper, $cfg['CONFIG_PATH'], ['--dump-connectors']);
    exit;
  }

  if ($action === 'backend_config') {
    require_post_csrf($var_ini_file);
    header('Content-Type: application/json');
    $json_payload = (string)($_POST['payload'] ?? file_get_contents('php://input'));
    echo save_with_live_backend($backend, $web_source, $cfg['CONFIG_PATH'], 'config', $json_payload)
      ?? run_web_wrapper_with_temp_json($web_wrapper, $cfg['CONFIG_PATH'], '--write-state-json', $json_payload);
    exit;
  }

  if ($action === 'backend_raw_config') {
    require_post_csrf($var_ini_file);
    header('Content-Type: application/json');
    $json_payload = (string)($_POST['payload'] ?? file_get_contents('php://input'));
    echo save_with_live_backend($backend, $web_source, $cfg['CONFIG_PATH'], 'raw_config', $json_payload)
      ?? run_web_wrapper_with_temp_json($web_wrapper, $cfg['CONFIG_PATH'], '--write-raw-json', $json_payload);
    exit;
  }

  if ($action === 'backend_webrtc_offer') {
    require_post_csrf($var_ini_file);
    $json_payload = $_POST['payload'] ?? file_get_contents('php://input');
    $result = proxy_backend_json_post($backend . '/api/webrtc-offer', (string)$json_payload);
    output_proxy_response($result, ['Content-Type']);
  }

  if ($action === 'backend_thumb') {
    $path = (string)($_GET['path'] ?? '');
    stream_backend_response('GET', $backend . '/api/thumb.jpg?path=' . rawurlencode($path));
  }

  if ($action === 'backend_media') {
    $path = (string)($_GET['path'] ?? '');
    header('X-Accel-Buffering: no');
    stream_backend_response('GET', $backend . '/api/media?path=' . rawurlencode($path));
  }

  if ($action === 'backend_api') {
    $path = validate_backend_api_path((string)($_GET['path'] ?? ''));
    $method = strtoupper((string)($_SERVER['REQUEST_METHOD'] ?? 'GET'));
    if ($method !== 'GET' && $method !== 'POST') {
      throw new RuntimeException('Unsupported backend API method');
    }
    $body = null;
    $content_type = null;
    if ($method === 'POST') {
      require_post_csrf($var_ini_file);
      $body = (string)($_POST['payload'] ?? file_get_contents('php://input'));
      $content_type = 'application/json';
    }
    $result = proxy_backend_request($method, $backend . $path, $body, $content_type);
    output_proxy_response($result, ['Content-Type', 'Cache-Control']);
  }

  if ($action === 'save') {
    require_post_csrf($var_ini_file);
    $cfg['SERVICE'] = (($_POST['SERVICE'] ?? 'enable') === 'enable') ? 'enable' : 'disable';
    $cfg['WEB_SERVICE'] = (($_POST['WEB_SERVICE'] ?? 'enable') === 'enable') ? 'enable' : 'disable';
    $port = (int)($_POST['WEB_PORT'] ?? 8788);
    if ($port < 1 || $port > 65535) $port = 8788;
    $cfg['WEB_PORT'] = (string)$port;
    $cfg['CONFIG_PATH'] = trim((string)($_POST['CONFIG_PATH'] ?? '/boot/config/kms_mosaic.conf'));
    if ($cfg['CONFIG_PATH'] === '' || preg_match('/[\r\n\0]/', $cfg['CONFIG_PATH'])) {
      $cfg['CONFIG_PATH'] = '/boot/config/kms_mosaic.conf';
    }
    $cfg['LOG_ENABLE'] = (($_POST['LOG_ENABLE'] ?? 'disable') === 'enable') ? 'enable' : 'disable';
    write_plugin_cfg_file($cfg_file, $cfg);
    run_service_command($service_script, 'restart');
  } elseif ($action === 'start' || $action === 'stop' || $action === 'restart') {
    require_post_csrf($var_ini_file);
    run_service_command($service_script, $action);
  }

  $status = run_service_command($service_script, 'status');
  if (!$status) {
    throw new RuntimeException('Unable to read service status');
  }

  header('Content-Type: application/json');
  echo $status;
} catch (Throwable $e) {
  http_response_code(500);
  header('Content-Type: application/json');
  echo json_encode(['error' => $e->getMessage()]);
}
