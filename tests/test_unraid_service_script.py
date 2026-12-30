import os
import pathlib
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE_SCRIPT = ROOT / "unraid-plugin" / "package-root" / "usr" / "local" / "emhttp" / "plugins" / "kms.mosaic" / "scripts" / "kms_mosaic-service"


class UnraidServiceScriptTests(unittest.TestCase):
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

    def test_clearing_a_missing_pidfile_is_not_an_error(self) -> None:
        tmp = self.make_temp_dir()
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"), f'cleanup_pidfile "{tmp / "missing.pid"}"; echo reached'
        )
        self.assertEqual((result.returncode, result.stdout), (0, "reached\n"), result.stderr)

    def test_graphics_libraries_that_must_come_from_the_host_are_removed(self) -> None:
        tmp = self.make_temp_dir()
        libs = tmp / "lib"
        libs.mkdir()
        host = """libdrm.so.2 libdrm_intel.so.1 libgbm.so.1 libEGL.so.1 libEGL_mesa.so.0 libGLESv2.so.2 libGL.so.1
            libGLdispatch.so.0 libOpenGL.so.0 libX11.so.6 libX11-xcb.so.1 libXau.so.6 libXdmcp.so.6 libXext.so.6
            libxcb.so.1 libxcb-dri3.so.0 libwayland-client.so.0 libexpat.so.1 libz.so.1 libzstd.so.1 liblzma.so.5
            libffi.so.8 libncursesw.so.6 libtinfo.so.6""".split()
        packaged = "libva.so.2 libva-drm.so.2 libXss.so.1 libvterm.so.0 libmpv.so.2 libvulkan.so.1".split()
        for name in host + packaged:
            (libs / name).touch()
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n", KMS_LIBDIR=str(libs)), "cleanup_host_gpu_libs"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in libs.iterdir()), sorted(packaged))

    def start_kms(self, setup: str, config: str = "", **overrides: str) -> tuple[list[str], str]:
        tmp = self.make_temp_dir()
        (tmp / "kms.conf").write_text(config, encoding="utf-8")
        env = self.service_env(tmp, "#!/bin/bash\n", BOOT_SETTLE_STAMP=str(tmp / "settled"), **overrides)
        result = self.run_service_functions(
            env,
            f'CONFIG_PATH="{tmp / "kms.conf"}"; calls="{tmp / "calls"}"; '
            'is_kms_running() { [ -e "$TEST_DIR/running" ]; }; is_kms_supervisor_running() { return 1; }; '
            'kms_pid_from_system() { echo 1; }; sleep() { :; }; '
            'wait_for_runtime_dependencies() { echo dependencies >> "$calls"; }; '
            'launch_detached() { echo "launch ${*:2}" >> "$calls"; touch "$TEST_DIR/running"; : & }; '
            'stop_kms() { echo stop >> "$calls"; rm -f "$TEST_DIR/running"; }; '
            'kms_render_healthy() { return 0; }; '
            f'{setup}; rc=0; start_kms || rc=$?; wait; echo "rc=$rc"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = tmp / "calls"
        log = tmp / "lifecycle.log"
        events = re.findall(r"event=(\S+)", log.read_text(encoding="utf-8")) if log.exists() else []
        return (calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []) + events, result.stdout.strip()

    def test_start_tries_twice_when_nothing_is_drawn(self) -> None:
        steps, result = self.start_kms("kms_render_healthy() { return 1; }")
        self.assertEqual(result, "rc=1")
        self.assertEqual(steps, ["dependencies"] + ["launch supervise-kms", "stop"] * 2 + ["startup-unhealthy"] * 2)

    def test_start_leaves_kms_running_while_the_monitor_is_absent(self) -> None:
        steps, result = self.start_kms("kms_render_healthy() { return 2; }")
        self.assertEqual(result, "rc=0")
        self.assertEqual(steps, ["dependencies", "launch supervise-kms", "startup-waiting-for-output"])

    def test_start_waits_for_the_array_only_when_media_is_stored_on_it(self) -> None:
        stopped = "unraid_array_started() { return 1; }"
        steps, result = self.start_kms(stopped, "--pane-media 1 --pane-video 1 /mnt/user/a.mp4")
        self.assertEqual((steps, result), (["array-stopped"], "rc=0"))
        steps, result = self.start_kms(stopped, "--pane-a htop")
        self.assertEqual(steps, ["dependencies", "launch supervise-kms", "startup-healthy"])

    def test_start_goes_ahead_when_media_never_appears(self) -> None:
        steps, result = self.start_kms(
            "unraid_array_started() { return 0; }",
            "--pane-media 1 --pane-video 1 /mnt/missing/a.mp4",
            STARTUP_MEDIA_TIMEOUT="2", BOOT_SETTLE_RESTART_DELAY="0",
        )
        self.assertEqual(result, "rc=0")
        self.assertEqual(steps, ["dependencies", "launch supervise-kms", "media-timeout", "startup-healthy"])

    def test_first_start_with_media_restarts_once_after_boot_settles(self) -> None:
        media = "--pane-media 1 --pane-video 1 /mnt/user/a.mp4"
        ready = "unraid_array_started() { return 0; }; configured_media_ready() { return 0; }"
        stamp = 'trap \'[ -e "$BOOT_SETTLE_STAMP" ] && echo stamped\' EXIT'
        steps, result = self.start_kms(f"{ready}; {stamp}", media, BOOT_SETTLE_RESTART_DELAY="1")
        self.assertIn("stamped", result)
        self.assertEqual(steps.count("boot-settle-restart"), 1)
        self.assertEqual(steps.count("launch supervise-kms"), 2)
        steps, _ = self.start_kms(f'{ready}; touch "$BOOT_SETTLE_STAMP"', media, BOOT_SETTLE_RESTART_DELAY="1")
        self.assertEqual(steps.count("launch supervise-kms"), 1)

    def test_health_check_needs_two_fresh_frames(self) -> None:
        tmp = self.make_temp_dir()
        env = self.service_env(tmp, "#!/bin/bash\n", STARTUP_HEALTH_TIMEOUT="1")
        result = self.run_service_functions(
            env,
            'is_kms_running() { return 0; }; '
            'check() { frames=$1; asked=0; rc=0; '
            'sleep() { [ -e "$SNAPSHOT_REQUEST" ] && [ ! -e "$SNAPSHOT_OUTPUT" ] && [ "$asked" -lt "$frames" ] '
            '&& { asked=$((asked + 1)); echo frame > "$SNAPSHOT_OUTPUT"; }; command sleep 0.02; }; '
            'kms_render_healthy || rc=$?; echo "$frames frames rc=$rc"; }; '
            'check 2; check 1; check 0; touch "$KMS_OUTPUT_WAIT_FILE"; check 0',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(), ["2 frames rc=0", "1 frames rc=1", "0 frames rc=1", "0 frames rc=2"]
        )

    def test_media_on_the_array_is_listed_for_each_pane(self) -> None:
        tmp = self.make_temp_dir()
        media = tmp / "clip.mp4"
        (tmp / "kms.conf").write_text(
            "--pane-media 2\n--pane-video 2 /mnt/user/b.mp4\n--pane-video 2 '/mnt/user/two words.mp4'\n"
            "--pane-media 10\n--pane-playlist 10 /mnt/user/c.m3u\n--pane-video 3 /mnt/user/not-a-media-pane.mp4\n"
            "--pane-media 4\n--pane-video 4 /boot/local.mp4\n--playlist-extended /mnt/user/all.txt\n",
            encoding="utf-8",
        )
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"),
            f'CONFIG_PATH="{tmp / "kms.conf"}"; configured_media_requirements; '
            f'configured_media_requirements() {{ printf "pane:1\t/missing\t{media}\n"; }}; '
            'ready() { configured_media_ready && echo ready || echo waiting; }; '
            f'ready; touch "{media}"; ready; echo data > "{media}"; ready',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["pane:2\t/mnt/user/b.mp4\t/mnt/user/two words.mp4", "pane:10\t/mnt/user/c.m3u",
             "global\t/mnt/user/all.txt", "waiting", "waiting", "ready"],
        )

    @unittest.skipIf(pathlib.Path("/root/mdcmd").exists(), "this computer has its own array")
    def test_array_state_comes_from_unraid(self) -> None:
        tmp = self.make_temp_dir()
        (tmp / "bin").mkdir()
        mdcmd = tmp / "bin" / "mdcmd"
        mdcmd.write_text('#!/bin/bash\nprintf \'sbName=x\nmdState="%s"\n\' "$STATE"\n', encoding="utf-8")
        mdcmd.chmod(0o755)
        env = self.service_env(tmp, "#!/bin/bash\n", PATH=f"{tmp / 'bin'}:{os.environ['PATH']}")
        result = self.run_service_functions(
            env,
            'for state in STARTED STOPPED STOPPING STARTING; do export STATE=$state; '
            'unraid_array_started && echo yes || echo no; done',
        )
        self.assertEqual(result.stdout.split(), ["yes", "no", "no", "no"], result.stderr)

    def test_services_launch_in_their_own_session(self) -> None:
        tmp = self.make_temp_dir()
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"),
            "launch_detached bash -c 'read -r -a stat < /proc/$$/stat; echo \"$$ ${stat[5]}\"' 2>/dev/null; wait $!",
        )
        pid, session = result.stdout.split()
        self.assertEqual(pid, session)

    def test_logging_adds_debug_to_the_configured_arguments(self) -> None:
        tmp = self.make_temp_dir()
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"),
            'kms_extra_args; echo; LOG_ENABLE=enable; kms_extra_args; echo; KMS_ARGS=; kms_extra_args',
        )
        self.assertEqual(result.stdout.splitlines(), ["--atomic-nonblock", "--atomic-nonblock --debug", "--debug"])

    def test_restart_stops_everything_before_starting(self) -> None:
        tmp = self.make_temp_dir()
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"),
            'for name in stop_web stop_kms wait_for_kms_exit start_kms start_web; do '
            'eval "$name() { echo $name; }"; done; set -- restart; '
            f'eval "$(sed -n \'/^cmd=/,$p\' "{SERVICE_SCRIPT}")"',
        )
        self.assertEqual(
            result.stdout.split(), ["stop_web", "stop_kms", "wait_for_kms_exit", "start_kms", "start_web"], result.stderr
        )

    def test_stop_ends_panes_and_the_programs_they_started(self) -> None:
        tmp = self.make_temp_dir()
        parent = subprocess.Popen(
            [sys.executable, "-c",
             "import subprocess, time\n"
             "subprocess.Popen(['bash', '-c', 'trap \"\" HUP; sleep 60 & echo $$ $!; wait'], start_new_session=True)\n"
             "time.sleep(60)\n"],
            stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(parent.stdout.close)
        self.addCleanup(parent.wait)
        self.addCleanup(parent.kill)
        pane = [int(pid) for pid in parent.stdout.readline().split()]
        result = self.run_service_functions(
            self.service_env(tmp, "#!/bin/bash\n"),
            f'kms_pids_from_system() {{ echo {parent.pid}; }}; wait_for_kms_exit() {{ return 0; }}; stop_kms',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(parent.wait(timeout=5), -signal.SIGTERM)
        self.assertEqual([pid for pid in pane if self.is_alive(pid)], [])

    def test_web_service_restarts_when_its_preferred_python_appears(self) -> None:
        tmp = self.make_temp_dir()
        preferred = tmp / "python"
        web = tmp / "web"
        web.write_text('#!/bin/bash\necho run >> "$TEST_DIR/runs"\nexec sleep 60\n', encoding="utf-8")
        web.chmod(0o755)
        env = self.service_env(
            tmp, "#!/bin/bash\n", WEB_WRAPPER=str(web), WEB_PREFERRED_PY=str(preferred), WEB_LOG=str(tmp / "web.log"),
            WEB_RECOVERY_INTERVAL="1", SUPERVISOR_POLL_INTERVAL="0.05", RESTART_DELAY="0.05",
        )
        proc = subprocess.Popen(
            ["bash", str(SERVICE_SCRIPT), "supervise-web"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.addCleanup(self.stop_supervisor, proc, tmp / "web.stop", tmp / "web.pid")
        runs = tmp / "runs"
        self.wait_for(runs.exists, 5)
        time.sleep(1.5)
        self.assertEqual(runs.read_text(encoding="utf-8").count("run"), 1)
        preferred.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        preferred.chmod(0o755)
        self.wait_for(lambda: runs.read_text(encoding="utf-8").count("run") >= 2, 5)
        log = (tmp / "lifecycle.log").read_text(encoding="utf-8")
        self.assertIn("event=restarting-for-webrtc-deps", log)
        self.assertIn("service=web event=unexpected-exit", log)


if __name__ == "__main__":
    unittest.main()
