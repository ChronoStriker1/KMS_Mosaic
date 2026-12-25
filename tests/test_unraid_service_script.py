import os
import pathlib
import signal
import subprocess
import tempfile
import time
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE_SCRIPT = ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic" / "scripts" / "kms_mosaic-service"
KMS_MAIN = ROOT / "src" / "kms_mosaic.c"


class UnraidServiceScriptTests(unittest.TestCase):
    def test_pidfile_cleanup_is_idempotent_under_errexit(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn('rm -f "$file" 2>/dev/null || true', text)
        self.assertNotIn('[ -f "$file" ] && rm -f "$file"', text)

    def test_stop_kms_refreshes_child_group_cleanup_across_shutdown(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("kms_pids_from_system()", text)
        self.assertIn("wait_for_kms_exit()", text)
        self.assertIn("track_pane_groups()", text)
        self.assertIn("ps -o pid= --ppid", text)
        self.assertIn('pids="$(kms_pids_from_system)"', text)
        stop_kms = text[text.index("stop_kms() {") : text.index("start_web() {")]
        self.assertEqual(stop_kms.count('track_pane_groups "$pid"'), 2)
        self.assertIn('for pid in $pids; do', text)
        self.assertIn('if [ "$any_running" = "false" ]; then', text)
        self.assertIn("wait_for_kms_exit 20 || true", text)
        self.assertLess(stop_kms.index("wait_for_kms_exit 20 || true"), stop_kms.index("kill_pane_groups"))
        self.assertNotIn('child_pids="$(pgrep -P "$pid"', text)
        self.assertNotIn("for child_pid in $child_pids; do", text)

    def test_restart_waits_for_old_kms_pid_to_clear_before_starting(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        restart_case = text[text.index("  restart)") : text.index("  status)")]

        self.assertLess(restart_case.index("stop_kms"), restart_case.index("wait_for_kms_exit 20 || true"))
        self.assertLess(restart_case.index("wait_for_kms_exit 20 || true"), restart_case.index("start_kms"))

    def test_start_kms_removes_packaged_host_gpu_libraries(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn('KMS_LIBDIR="${KMS_LIBDIR:-/usr/local/lib/kms_mosaic}"', text)
        self.assertIn("cleanup_host_gpu_libs()", text)
        for lib_name in (
            "libdrm*.so*",
            "libgbm.so*",
            "libEGL*.so*",
            "libGLESv2.so*",
            "libGL*.so*",
            "libOpenGL.so*",
            "libX11*.so*",
            "libXau.so*",
            "libXdmcp.so*",
            "libXext.so*",
            "libxcb*.so*",
            "libwayland*.so*",
            "libexpat.so*",
            "libz.so*",
            "libzstd.so*",
            "liblzma.so*",
            "libffi.so*",
            "libncursesw.so*",
            "libtinfo.so*",
        ):
            self.assertIn(f'"$KMS_LIBDIR"/{lib_name}', text)

        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]
        self.assertIn("cleanup_host_gpu_libs", start_kms)

    def test_start_kms_retries_when_new_process_exits_immediately(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]

        self.assertIn("for attempt in 1 2; do", start_kms)
        self.assertIn("kms_render_healthy || health=$?", start_kms)
        self.assertIn('launch_detached "$SELF" supervise-kms', start_kms)
        self.assertIn('write_pidfile "$KMS_SUPERVISOR_PIDFILE" "$!"', start_kms)
        self.assertIn("sleep 5", start_kms)
        self.assertIn("return 1", start_kms)

    def test_start_waits_for_host_graphics_stack_and_two_fresh_frames(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]

        self.assertIn("wait_for_runtime_dependencies", start_kms)
        self.assertIn("kms_render_healthy", start_kms)
        self.assertEqual(text.count("request_fresh_render || return $?"), 2)
        self.assertIn('touch "$SNAPSHOT_REQUEST"', text)
        self.assertIn('[ -s "$SNAPSHOT_OUTPUT" ]', text)

    def test_start_waits_for_configured_media_panes(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]

        self.assertIn('STARTUP_MEDIA_TIMEOUT="${STARTUP_MEDIA_TIMEOUT:-300}"', text)
        self.assertIn("configured_media_requirements()", text)
        self.assertIn("has_configured_media_requirements()", text)
        self.assertIn("unraid_array_started()", text)
        self.assertIn("configured_media_ready()", text)
        self.assertIn("wait_for_configured_media()", text)
        self.assertIn('tok == "--pane-media"', text)
        self.assertIn('tok == "--pane-video"', text)
        self.assertIn('tok in {"--pane-playlist", "--pane-playlist-extended"}', text)
        self.assertIn('if has_configured_media_requirements && ! unraid_array_started; then', start_kms)
        self.assertIn('"array-stopped"', start_kms)
        self.assertLess(start_kms.index("! unraid_array_started"), start_kms.index("wait_for_runtime_dependencies"))
        self.assertLess(start_kms.index("! unraid_array_started"), start_kms.index("wait_for_configured_media"))
        self.assertIn("wait_for_configured_media", start_kms)
        self.assertIn('"media-timeout"', start_kms)

    def test_array_stopped_detection_uses_unraid_state_before_mount_fallback(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        array_started = text[text.index("unraid_array_started() {") : text.index("configured_media_ready() {")]

        self.assertIn("mdcmd=\"/root/mdcmd\"", array_started)
        self.assertIn("command -v mdcmd", array_started)
        self.assertIn('s/^mdState=//p', array_started)
        self.assertIn('tr -d \'"\'', array_started)
        self.assertIn("STARTED) return 0", array_started)
        self.assertIn("STOPPED|STOPPING|STARTING", array_started)
        self.assertIn('awk \'$2 == "/mnt/user" || $2 ~ "^/mnt/disk[0-9]+$"', array_started)
        self.assertIn("[ -d /boot/config ] && return 1", array_started)

    def test_start_schedules_one_boot_settle_restart_for_media_configs(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]

        self.assertIn('BOOT_SETTLE_RESTART_DELAY="${BOOT_SETTLE_RESTART_DELAY:-90}"', text)
        self.assertIn('BOOT_SETTLE_STAMP="${BOOT_SETTLE_STAMP:-/var/run/kms_mosaic.boot-settle-restart}"', text)
        self.assertIn("schedule_boot_settle_restart()", text)
        self.assertIn("boot_settle_restart_already_scheduled()", text)
        self.assertIn('touch "$BOOT_SETTLE_STAMP"', text)
        self.assertIn('"boot-settle-restart"', text)
        self.assertIn("has_configured_media_requirements || return 0", text[text.index("schedule_boot_settle_restart() {") : text.index("launch_detached() {")])
        self.assertIn("stop_kms", text[text.index("schedule_boot_settle_restart() {") : text.index("launch_detached() {")])
        self.assertIn("start_kms || true", text[text.index("schedule_boot_settle_restart() {") : text.index("launch_detached() {")])
        self.assertIn("schedule_boot_settle_restart", start_kms)

    def test_services_launch_in_isolated_sessions(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("launch_detached()", text)
        self.assertIn('nohup setsid "$@" &', text)
        self.assertIn('launch_detached "$SELF" supervise-kms', text)
        self.assertIn('launch_detached "$SELF" supervise-web', text)
        self.assertIn('setsid "$KMS_WRAPPER" --config "$CONFIG_PATH"', text)

    def test_web_supervisor_recovers_when_webrtc_venv_appears(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        supervise_web = text[text.index("supervise_web() {") : text.index("stop_supervisor() {")]

        self.assertIn('WEB_RECOVERY_INTERVAL="${WEB_RECOVERY_INTERVAL:-30}"', text)
        self.assertIn('WEB_PREFERRED_PY="${WEB_PREFERRED_PY:-/mnt/cache/appdata/kms_mosaic/venv/bin/python}"', text)
        self.assertIn("web_preferred_python_ready()", text)
        self.assertIn("web_pid_uses_preferred_python()", text)
        self.assertIn("import aiortc", text)
        self.assertIn("import av", text)
        self.assertIn('local next_dependency_check=$SECONDS', supervise_web)
        self.assertIn('! web_pid_uses_preferred_python "$child" && web_preferred_python_ready', supervise_web)
        self.assertIn('"restarting-for-webrtc-deps"', supervise_web)
        self.assertIn('kill "$child"', supervise_web)

    def test_supervisors_record_and_restart_unexpected_exits(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("supervise_kms()", text)
        self.assertIn("supervise_web()", text)
        self.assertIn('"unexpected-exit"', text)
        self.assertIn('restart_in=${RESTART_DELAY}s', text)
        self.assertIn('LIFECYCLE_LOG="${LIFECYCLE_LOG:-/boot/config/plugins/${PLUGIN}/lifecycle.log}"', text)
        self.assertIn('trim_file "$LIFECYCLE_LOG" "$LIFECYCLE_MAX_BYTES"', text)
        self.assertIn('trim_file "$target" "$LOG_MAX_BYTES"', text)
        self.assertIn('stop_supervisor "$KMS_SUPERVISOR_PIDFILE" "supervise-kms"', text)
        self.assertIn('stop_supervisor "$WEB_SUPERVISOR_PIDFILE" "supervise-web"', text)
        supervise_kms = text[text.index("supervise_kms() {") : text.index("supervise_web() {")]
        self.assertIn('monitor_kms_child "$child" "$groups_file" "$reason_file" &', supervise_kms)
        self.assertLess(supervise_kms.index('read_pane_groups "$groups_file"'), supervise_kms.index("kill_pane_groups"))
        self.assertIn("cleaned_groups=", supervise_kms)

    def test_supervised_config_reload_uses_a_fresh_process(self) -> None:
        service = SERVICE_SCRIPT.read_text(encoding="utf-8")
        main = KMS_MAIN.read_text(encoding="utf-8")

        self.assertIn("KMS_MOSAIC_SUPERVISED_RELOAD=1", service)
        self.assertIn('if [ "$rc" -eq "$RELOAD_EXIT_CODE" ]; then', service)
        self.assertIn('"config-reload"', service)
        self.assertIn('getenv("KMS_MOSAIC_SUPERVISED_RELOAD")', main)
        self.assertIn("return 75;", main)

    def test_supervisor_restarts_a_live_process_that_stops_rendering(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn("supervised_child_is_active()", text)
        self.assertIn("local next_health_check=$SECONDS", text)
        self.assertIn("monitor_kms_child()", text)
        self.assertIn("snapshot_fingerprint()", text)
        self.assertIn('touch "$SNAPSHOT_REQUEST"', text)
        self.assertIn('"render-timeout"', text)
        self.assertIn('"restarting-unresponsive"', text)
        self.assertIn('kill -9 "$child"', text)

    def test_kms_supervisor_restarts_a_failed_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = pathlib.Path(tmp_dir)
            wrapper = tmp / "wrapper"
            count_file = tmp / "count"
            wrapper.write_text(
                "#!/bin/bash\n"
                f"printf 'run\\n' >> {count_file!s}\n"
                "exit 7\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "KMS_MOSAIC_CFG": str(tmp / "missing.cfg"),
                    "KMS_WRAPPER": str(wrapper),
                    "KMS_PIDFILE": str(tmp / "kms.pid"),
                    "KMS_SUPERVISOR_PIDFILE": str(tmp / "supervisor.pid"),
                    "KMS_STOP_FILE": str(tmp / "stop"),
                    "KMS_LOG": str(tmp / "kms.log"),
                    "LIFECYCLE_LOG": str(tmp / "lifecycle.log"),
                    "RESTART_DELAY": "0.05",
                    "SUPERVISOR_POLL_INTERVAL": "0.05",
                }
            )
            proc = subprocess.Popen(
                ["bash", str(SERVICE_SCRIPT), "supervise-kms"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    runs = count_file.read_text(encoding="utf-8").count("run") if count_file.exists() else 0
                    if runs >= 2:
                        break
                    time.sleep(0.05)
                self.assertGreaterEqual(runs, 2)
                (tmp / "stop").touch()
                proc.wait(timeout=6)
                lifecycle = (tmp / "lifecycle.log").read_text(encoding="utf-8")
                self.assertIn("event=unexpected-exit", lifecycle)
                self.assertIn("rc=7", lifecycle)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=6)

    def test_kms_supervisor_restarts_a_stalled_wrapper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = pathlib.Path(tmp_dir)
            wrapper = tmp / "wrapper"
            count_file = tmp / "count"
            pid_file = tmp / "kms.pid"
            stop_file = tmp / "stop"
            wrapper.write_text(
                "#!/bin/bash\n"
                f"printf 'run\\n' >> {count_file!s}\n"
                "trap 'exit 0' TERM INT HUP\n"
                "while :; do sleep 0.1; done\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "KMS_MOSAIC_CFG": str(tmp / "missing.cfg"),
                    "KMS_WRAPPER": str(wrapper),
                    "KMS_PIDFILE": str(pid_file),
                    "KMS_SUPERVISOR_PIDFILE": str(tmp / "supervisor.pid"),
                    "KMS_STOP_FILE": str(stop_file),
                    "KMS_LOG": str(tmp / "kms.log"),
                    "LIFECYCLE_LOG": str(tmp / "lifecycle.log"),
                    "SNAPSHOT_REQUEST": str(tmp / "snapshot.request"),
                    "SNAPSHOT_OUTPUT": str(tmp / "snapshot.rgba"),
                    "STARTUP_HEALTH_TIMEOUT": "1",
                    "RUNTIME_HEALTH_INTERVAL": "1",
                    "RUNTIME_HEALTH_TIMEOUT": "1",
                    "HEALTH_RESTART_DELAY": "0.05",
                    "SUPERVISOR_POLL_INTERVAL": "0.05",
                }
            )
            proc = subprocess.Popen(
                ["bash", str(SERVICE_SCRIPT), "supervise-kms"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 8
                runs = 0
                while time.monotonic() < deadline:
                    runs = count_file.read_text(encoding="utf-8").count("run") if count_file.exists() else 0
                    if runs >= 2:
                        break
                    time.sleep(0.05)
                self.assertGreaterEqual(runs, 2)
                lifecycle = (tmp / "lifecycle.log").read_text(encoding="utf-8")
                self.assertIn("event=render-timeout", lifecycle)
                self.assertIn("event=restarting-unresponsive", lifecycle)
            finally:
                stop_file.touch()
                if pid_file.exists():
                    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
                    try:
                        os.kill(child_pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                if proc.poll() is None:
                    proc.wait(timeout=6)

    def test_start_keeps_supervisor_running_while_selected_output_is_absent(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        start_kms = text[text.index("start_kms() {") : text.index("stop_kms() {")]

        self.assertIn('[ -e "$KMS_OUTPUT_WAIT_FILE" ] && return 2', text)
        self.assertIn('if [ "$health" -eq 2 ]; then', start_kms)
        self.assertIn('"startup-waiting-for-output"', start_kms)

    def test_kms_supervisor_pauses_frame_watchdog_while_waiting_for_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = pathlib.Path(tmp_dir)
            wrapper = tmp / "wrapper"
            count_file = tmp / "count"
            pid_file = tmp / "kms.pid"
            stop_file = tmp / "stop"
            release = tmp / "release"
            wait_file = tmp / "waiting-output"
            wrapper.write_text(
                "#!/bin/bash\n"
                f"printf 'run\\n' >> {count_file!s}\n"
                "trap 'rm -f \"$KMS_MOSAIC_OUTPUT_WAIT_FILE\"; exit 0' TERM INT HUP\n"
                "printf 'monitor:ingnok\\n' > \"$KMS_MOSAIC_OUTPUT_WAIT_FILE\"\n"
                f"while [ ! -e {release!s} ]; do sleep 0.05; done\n"
                "rm -f \"$KMS_MOSAIC_OUTPUT_WAIT_FILE\"\n"
                "while :; do sleep 0.1; done\n",
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "KMS_MOSAIC_CFG": str(tmp / "missing.cfg"),
                    "KMS_WRAPPER": str(wrapper),
                    "KMS_PIDFILE": str(pid_file),
                    "KMS_SUPERVISOR_PIDFILE": str(tmp / "supervisor.pid"),
                    "KMS_STOP_FILE": str(stop_file),
                    "KMS_OUTPUT_WAIT_FILE": str(wait_file),
                    "KMS_LOG": str(tmp / "kms.log"),
                    "LIFECYCLE_LOG": str(tmp / "lifecycle.log"),
                    "SNAPSHOT_REQUEST": str(tmp / "snapshot.request"),
                    "SNAPSHOT_OUTPUT": str(tmp / "snapshot.rgba"),
                    "STARTUP_HEALTH_TIMEOUT": "1",
                    "RUNTIME_HEALTH_INTERVAL": "1",
                    "RUNTIME_HEALTH_TIMEOUT": "1",
                    "HEALTH_RESTART_DELAY": "0.05",
                    "SUPERVISOR_POLL_INTERVAL": "0.05",
                }
            )
            proc = subprocess.Popen(
                ["bash", str(SERVICE_SCRIPT), "supervise-kms"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            lifecycle_log = tmp / "lifecycle.log"
            try:
                time.sleep(3)
                lifecycle = lifecycle_log.read_text(encoding="utf-8")
                self.assertIn("event=waiting-for-output", lifecycle)
                self.assertIn("connector=monitor:ingnok", lifecycle)
                self.assertNotIn("event=render-timeout", lifecycle)
                self.assertEqual(count_file.read_text(encoding="utf-8").count("run"), 1)

                release.touch()
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and "event=render-timeout" not in lifecycle_log.read_text(encoding="utf-8"):
                    time.sleep(0.05)
                self.assertIn("event=render-timeout", lifecycle_log.read_text(encoding="utf-8"))
            finally:
                stop_file.touch()
                if pid_file.exists():
                    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
                    try:
                        os.kill(child_pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                if proc.poll() is None:
                    proc.wait(timeout=6)
            self.assertFalse(wait_file.exists())

    def make_temp_dir(self) -> pathlib.Path:
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        return pathlib.Path(tmp_dir.name)

    def service_env(self, tmp: pathlib.Path, wrapper_source: str, **overrides: str) -> dict[str, str]:
        wrapper = tmp / "wrapper"
        wrapper.write_text(wrapper_source, encoding="utf-8")
        wrapper.chmod(0o755)
        return {
            **os.environ,
            "KMS_MOSAIC_CFG": str(tmp / "missing.cfg"),
            "KMS_WRAPPER": str(wrapper),
            "KMS_PIDFILE": str(tmp / "kms.pid"),
            "KMS_SUPERVISOR_PIDFILE": str(tmp / "supervisor.pid"),
            "KMS_STOP_FILE": str(tmp / "stop"),
            "KMS_OUTPUT_WAIT_FILE": str(tmp / "waiting-output"),
            "KMS_LOG": str(tmp / "kms.log"),
            "WEB_PIDFILE": str(tmp / "web.pid"),
            "WEB_SUPERVISOR_PIDFILE": str(tmp / "web-supervisor.pid"),
            "WEB_STOP_FILE": str(tmp / "web.stop"),
            "LIFECYCLE_LOG": str(tmp / "lifecycle.log"),
            "SNAPSHOT_REQUEST": str(tmp / "snapshot.request"),
            "SNAPSHOT_OUTPUT": str(tmp / "snapshot.rgba"),
            "TEST_DIR": str(tmp),
            **overrides,
        }

    def start_supervisor(self, env: dict[str, str]) -> subprocess.Popen:
        proc = subprocess.Popen(
            ["bash", str(SERVICE_SCRIPT), "supervise-kms"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.addCleanup(self.stop_supervisor, proc, pathlib.Path(env["KMS_STOP_FILE"]), pathlib.Path(env["KMS_PIDFILE"]))
        return proc

    def stop_supervisor(self, proc: subprocess.Popen, stop_file: pathlib.Path, pid_file: pathlib.Path) -> None:
        if proc.poll() is None:
            stop_file.touch()
            proc.terminate()
            if pid_file.exists():
                try:
                    os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait(timeout=10)

    def wait_for(self, condition, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            time.sleep(0.02)

    def is_alive(self, pid: int) -> bool:
        try:
            stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        return stat.rsplit(") ", 1)[1][0] != "Z"

    def run_service_functions(self, env: dict[str, str], commands: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", f'set -- status; source "{SERVICE_SCRIPT}" >/dev/null; {commands}'],
            env=env, capture_output=True, text=True, timeout=20,
        )

    def test_reload_clears_every_old_pane_together_and_restarts_at_once(self) -> None:
        tmp = self.make_temp_dir()
        env = self.service_env(
            tmp,
            "#!/usr/bin/env python3\n"
            "import os, pathlib, subprocess, sys, time\n"
            "tmp = pathlib.Path(os.environ['TEST_DIR'])\n"
            "with (tmp / 'starts').open('a') as f: f.write(f'{time.monotonic()}\\n')\n"
            "if (tmp / 'ended').exists(): time.sleep(60)\n"
            "script = 'trap \"\" TERM HUP; sleep 60 & echo $! >> \"$TEST_DIR/helpers\"; [ $0 = 0 ] && exec sleep 0.1; wait'\n"
            "panes = [subprocess.Popen(['bash', '-c', script, str(n)], start_new_session=True) for n in range(5)]\n"
            "time.sleep(1)\n"
            "panes[0].wait()\n"
            "time.sleep(1.5)\n"
            "(tmp / 'ended').write_text(str(time.monotonic()))\n"
            "os._exit(75)\n",
            SUPERVISOR_POLL_INTERVAL="0.05",
        )
        self.start_supervisor(env)
        starts = tmp / "starts"
        self.wait_for(lambda: starts.exists() and len(starts.read_text(encoding="utf-8").splitlines()) == 2, 15)

        gap = float(starts.read_text(encoding="utf-8").splitlines()[1]) - float((tmp / "ended").read_text(encoding="utf-8"))
        helpers = [int(pid) for pid in (tmp / "helpers").read_text(encoding="utf-8").split()]
        self.assertEqual(len(helpers), 5)
        self.assertEqual([pid for pid in helpers if self.is_alive(pid)], [])
        self.assertLess(gap, 3)

    def test_pane_records_drop_programs_that_ended(self) -> None:
        tmp = self.make_temp_dir()
        env = self.service_env(
            tmp,
            "#!/usr/bin/env python3\n"
            "import subprocess, time\n"
            "for _ in range(10): subprocess.run(['sleep', '0.2'], start_new_session=True)\n"
            "subprocess.Popen(['sleep', '8'], start_new_session=True)\n"
            "time.sleep(60)\n",
            SUPERVISOR_POLL_INTERVAL="0.05",
        )
        self.start_supervisor(env)
        time.sleep(4)
        child = (tmp / "kms.pid").read_text(encoding="utf-8").strip()
        records = (tmp / f"kms.pid.groups.{child}").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(records), 1)

    def test_a_reused_pane_id_is_never_signalled(self) -> None:
        tmp = self.make_temp_dir()
        env = self.service_env(tmp, "#!/bin/bash\n")
        unrelated = subprocess.Popen(["sleep", "60"], start_new_session=True)
        pane = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(unrelated.wait)
        self.addCleanup(unrelated.kill)
        self.addCleanup(pane.kill)
        started = pathlib.Path(f"/proc/{pane.pid}/stat").read_text(encoding="utf-8").rsplit(") ", 1)[1].split()[19]
        (tmp / "groups").write_text(f"{unrelated.pid} 1\n{pane.pid} {started}\n", encoding="utf-8")

        result = self.run_service_functions(
            env, f'declare -A PANE_GROUPS=(); read_pane_groups "{tmp / "groups"}"; kill_pane_groups'
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(pane.wait(timeout=5), -signal.SIGTERM)
        self.assertIsNone(unrelated.poll())

    def test_stale_web_pidfile_never_signals_another_program(self) -> None:
        tmp = self.make_temp_dir()
        unrelated = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(unrelated.wait)
        self.addCleanup(unrelated.kill)
        (tmp / "web.pid").write_text(f"{unrelated.pid}\n", encoding="utf-8")

        result = self.run_service_functions(self.service_env(tmp, "#!/bin/bash\n"), "stop_web")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(unrelated.poll())
        self.assertFalse((tmp / "web.pid").exists())

    def test_stop_interrupts_the_restart_delay(self) -> None:
        tmp = self.make_temp_dir()
        proc = self.start_supervisor(self.service_env(tmp, "#!/bin/bash\nexit 7\n", RESTART_DELAY="15"))
        log = tmp / "lifecycle.log"
        self.wait_for(lambda: log.exists() and "event=unexpected-exit" in log.read_text(encoding="utf-8"), 5)
        time.sleep(0.3)

        proc.terminate()

        self.assertEqual(proc.wait(timeout=5), 0)

    def test_repeated_instant_reloads_are_paced(self) -> None:
        tmp = self.make_temp_dir()
        self.start_supervisor(self.service_env(tmp, "#!/bin/bash\necho run >> \"$TEST_DIR/runs\"\nexit 75\n"))
        time.sleep(3.5)
        self.assertIn(len((tmp / "runs").read_text(encoding="utf-8").splitlines()), (1, 2, 3))

    def test_unraid_defaults_to_event_driven_atomic_presentation(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")

        self.assertIn('KMS_ARGS="--atomic-nonblock"', text)
        self.assertIn('local args="${KMS_ARGS:-}"', text)
        self.assertIn('args="${args:+${args} }--debug"', text)

    def test_service_and_manifest_send_no_monitor_commands(self) -> None:
        text = SERVICE_SCRIPT.read_text(encoding="utf-8")
        manifest = (ROOT / "unraid-plugin" / "kms.mosaic.plg").read_text(encoding="utf-8")

        for removed in ("post_start_ddc", "DDC_", "I2C_SLAVE", "/dev/i2c"):
            self.assertNotIn(removed, text)
        self.assertNotIn('DDC_STARTUP=', manifest)
        self.assertIn("sed -i '/^DDC_/d' /boot/config/plugins/kms.mosaic/kms.mosaic.cfg", manifest)

    def test_service_and_started_event_parse_cfg_without_executing_commands(self) -> None:
        tmp = self.make_temp_dir()
        marker_service = tmp / "pwned_service"
        marker_line = tmp / "pwned_line"
        marker_started = tmp / "pwned_started"
        cfg = tmp / "kms.mosaic.cfg"
        cfg.write_text(
            'SERVICE="enable"\n'
            'WEB_SERVICE="disable"\n'
            'WEB_PORT="9999"\n'
            f'CONFIG_PATH="/tmp/$(touch {marker_service})/kms \\"quoted\\".conf"\n'
            'LOG_ENABLE="enable"\n'
            'KMS_ARGS="--atomic-nonblock"\n'
            f'$(touch {marker_line})\n'
            'UNRELATED="ignored"\n',
            encoding="utf-8",
        )
        env = self.service_env(tmp, "#!/bin/bash\n", KMS_MOSAIC_CFG=str(cfg))
        result = self.run_service_functions(
            env,
            'printf "%s\\n%s\\n%s\\n%s\\n%s\\n%s\\n" "$SERVICE" "$WEB_SERVICE" "$WEB_PORT" "$CONFIG_PATH" "$LOG_ENABLE" "$KMS_ARGS"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker_service.exists())
        self.assertFalse(marker_line.exists())
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "enable",
                "disable",
                "9999",
                f'/tmp/$(touch {marker_service})/kms "quoted".conf',
                "enable",
                "--atomic-nonblock",
            ],
        )

        started_script = (
            ROOT
            / "unraid-plugin"
            / "package-root"
            / "usr"
            / "local"
            / "emhttp"
            / "plugins"
            / "kms.mosaic"
            / "event"
            / "started"
        )
        started_copy = tmp / "started"
        started_copy.write_text(
            started_script.read_text(encoding="utf-8")
            .replace("/boot/config/plugins/kms.mosaic/kms.mosaic.cfg", str(cfg))
            .replace(
                "/usr/local/emhttp/plugins/kms.mosaic/scripts/kms_mosaic-service",
                str(tmp / "fake-service"),
            ),
            encoding="utf-8",
        )
        started_copy.chmod(0o755)
        fake_service = tmp / "fake-service"
        fake_service.write_text(f"#!/bin/bash\necho \"$@\" >> {tmp / 'started.calls'}\n", encoding="utf-8")
        fake_service.chmod(0o755)
        cfg.write_text(
            'SERVICE="disable"\n'
            'WEB_SERVICE="enable"\n'
            f'CONFIG_PATH="$(touch {marker_started})"\n',
            encoding="utf-8",
        )
        started_result = subprocess.run(
            ["bash", str(started_copy)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(started_result.returncode, 0, started_result.stderr)
        self.assertFalse(marker_started.exists())
        self.assertEqual((tmp / "started.calls").read_text(encoding="utf-8").strip(), "start")

    def test_trim_file_preserves_inode_for_open_append_writer(self) -> None:
        tmp = self.make_temp_dir()
        log_file = tmp / "web.log"
        env = self.service_env(tmp, "#!/bin/bash\n")
        result = self.run_service_functions(
            env,
            f'exec 3>>"{log_file}"; '
            f'for i in $(seq 1 200); do printf "line-%04d-0123456789\\n" "$i" >&3; done; '
            f'before_inode=$(stat -c "%i" "{log_file}"); '
            f'trim_file "{log_file}" 1000; '
            f'after_inode=$(stat -c "%i" "{log_file}"); '
            f'printf "after-trim-marker\\n" >&3; '
            f'exec 3>&-; '
            f'printf "same_inode=%s\\n" "$([ "$before_inode" = "$after_inode" ] && echo 1 || echo 0)"; '
            f'grep -q "after-trim-marker" "{log_file}" && echo "marker=1" || echo "marker=0"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("same_inode=1", result.stdout)
        self.assertIn("marker=1", result.stdout)

    def test_large_media_config_and_comments_work_in_media_requirements(self) -> None:
        tmp = self.make_temp_dir()
        cfg_file = tmp / "kms_mosaic.conf"
        lines = [
            "# don't rotate this display",
            "# --playlist /mnt/user/commented_out.m3u",
            "--pane-media 1",
        ]
        for idx in range(500):
            lines.append(f"--pane-video 1 /mnt/user/videos/clip_{idx:04d}.mp4")
        cfg_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        env = self.service_env(tmp, "#!/bin/bash\n")
        result = self.run_service_functions(
            env,
            f'CONFIG_PATH="{cfg_file}"; '
            'has_configured_media_requirements && echo "has=1" || echo "has=0"; '
            'reqs="$(configured_media_requirements)"; '
            'printf "%s\\n" "$reqs" | grep -q "commented_out.m3u" && echo "comment_leaked=1" || echo "comment_leaked=0"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("has=1", result.stdout)
        self.assertIn("comment_leaked=0", result.stdout)

    def test_boot_disable_only_gates_boot_start_not_manual_start(self) -> None:
        tmp = self.make_temp_dir()
        cfg = tmp / "kms.mosaic.cfg"
        cfg.write_text('SERVICE="disable"\nWEB_SERVICE="disable"\n', encoding="utf-8")
        env = self.service_env(tmp, "#!/bin/bash\n", KMS_MOSAIC_CFG=str(cfg))
        result = self.run_service_functions(
            env,
            'is_kms_running() { return 1; }; is_kms_supervisor_running() { return 1; }; '
            'has_configured_media_requirements() { return 1; }; '
            'wait_for_runtime_dependencies() { echo "manual_kms_reached"; return 1; }; '
            'is_web_running() { return 1; }; is_web_supervisor_running() { return 1; }; '
            'launch_detached() { echo "manual_web_reached"; sleep 0.1 & }; '
            'KMS_MOSAIC_BOOT=1 start_kms; echo "boot_kms=$?"; '
            'KMS_MOSAIC_BOOT=1 start_web; echo "boot_web=$?"; '
            'KMS_MOSAIC_BOOT=0 start_kms || true; '
            'WEB_SUPERVISOR_PIDFILE="' + str(tmp / 'w.pid') + '"; '
            'KMS_MOSAIC_BOOT=0 start_web >/dev/null 2>&1 || true',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("boot_kms=0", result.stdout)
        self.assertIn("boot_web=0", result.stdout)
        self.assertIn("manual_kms_reached", result.stdout)
        started_text = (
            ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic" / "event" / "started"
        ).read_text(encoding="utf-8")
        self.assertIn("KMS_MOSAIC_BOOT=1", started_text)

    def test_startup_health_timeout_protects_slow_first_frame_from_runtime_watchdog(self) -> None:
        tmp = self.make_temp_dir()
        count_file = tmp / "count"
        snap_out = tmp / "snapshot.rgba"
        wrapper_src = (
            "#!/bin/bash\n"
            f"printf 'run\\n' >> {count_file!s}\n"
            "trap 'exit 0' TERM INT HUP\n"
            "sleep 2\n"
            f"printf 'frame1' > {snap_out!s}\n"
            "while :; do sleep 0.1; done\n"
        )
        env = self.service_env(
            tmp,
            wrapper_src,
            STARTUP_HEALTH_TIMEOUT="4",
            RUNTIME_HEALTH_INTERVAL="1",
            RUNTIME_HEALTH_TIMEOUT="1",
            HEALTH_RESTART_DELAY="0.05",
            SUPERVISOR_POLL_INTERVAL="0.05",
        )
        self.start_supervisor(env)
        time.sleep(2.4)
        self.assertEqual(count_file.read_text(encoding="utf-8").count("run"), 1)
        self.assertTrue(snap_out.exists())
        lifecycle_log = pathlib.Path(env["LIFECYCLE_LOG"])
        self.wait_for(
            lambda: lifecycle_log.exists()
            and "event=render-timeout" in lifecycle_log.read_text(encoding="utf-8")
            and count_file.read_text(encoding="utf-8").count("run") >= 2,
            8.0,
        )


if __name__ == "__main__":
    unittest.main()
