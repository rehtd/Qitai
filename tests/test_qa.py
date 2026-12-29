"""Test the test runner with isolated, short-lived commands. No browser or SDK needed."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from qa import __main__ as center
from qa.suite import ROOT, clean, execute, plan


class EmulatorPortTests(unittest.TestCase):
    def test_slow_boot_reserves_port_pair_across_launchers(self):
        import socket
        from qa.android_device import free_port
        with socket.socket() as first, socket.socket() as second:
            a = free_port(first)
            b = free_port(second)
            self.assertGreaterEqual(abs(a-b), 2)
            self.assertEqual(first.getsockname(), ("127.0.0.1", a+20000))


class PeerNetworkTests(unittest.TestCase):
    def phone(self, port, leases, routes=()):
        from itertools import chain, repeat
        phone = Mock(port=port)
        phone.owned.return_value = True
        leases = iter(leases)
        routes = chain(routes, repeat("0\nbroadcast 10.0.2.255 dev wlan0"))

        def shell(channel, command, timeout=None):
            self.assertEqual(channel, "shell")
            if command == "ip -4 addr show wlan0":
                ip = next(leases)
                if isinstance(ip, Exception):
                    raise ip
                return f"inet {ip}/24 scope global wlan0" if ip else ""
            if command == "settings get global mobile_data; ip -4 route get 10.0.2.255":
                return next(routes)
            self.assertIn(command, ("cmd wifi connect-network AndroidWifi open", "svc data disable"))
            return ""

        phone.command.side_effect = shell
        return phone

    def setUp(self):
        from itertools import repeat
        self.a = self.phone(5580, repeat("10.0.2.16"))

    def test_waits_for_both_leases_and_restarts_on_address_change(self):
        from qa.peer_run import wait_for_lan
        b = self.phone(5582, [RuntimeError("ADB not ready"), "", "169.254.1.3", "10.0.2.16",
                              "10.0.2.18", "10.0.2.18"] + ["10.0.2.17"] * 3)
        with patch("qa.peer_run.sleep") as pause:
            self.assertEqual(wait_for_lan(self.a, b), ("10.0.2.16", "10.0.2.17"))
        self.assertEqual(pause.call_count, 8)
        b.command.assert_any_call("shell", "cmd wifi connect-network AndroidWifi open", timeout=12)
        self.assertTrue(all("connect-network" not in c.args[1] for c in self.a.command.call_args_list))

    def test_late_cellular_startup_cannot_take_over_broadcast(self):
        from qa.peer_run import wait_for_lan
        b = self.phone(5582, ["10.0.2.17"] * 6,
                       ["0\nbroadcast 10.0.2.255 dev wlan0", "1\nbroadcast 10.0.2.255 dev eth0",
                        "0\nbroadcast 10.0.2.255 dev eth0"])
        with patch("qa.peer_run.sleep") as pause:
            self.assertEqual(wait_for_lan(self.a, b), ("10.0.2.16", "10.0.2.17"))
        self.assertEqual(pause.call_count, 5)
        b.command.assert_any_call("shell", "svc data disable")

    def test_reconnect_checks_emulator_ownership_again(self):
        from qa.peer_run import wait_for_lan
        b = self.phone(5582, [""] * 3)
        b.owned.side_effect = [True, False]
        with patch("qa.peer_run.sleep"), self.assertRaisesRegex(RuntimeError, "停止配置"):
            wait_for_lan(self.a, b)
        self.assertTrue(all("connect-network" not in c.args[1] for c in b.command.call_args_list))

    def test_duplicate_or_missing_addresses_never_start_a_transfer(self):
        from qa.peer_run import wait_for_lan
        for response, error in (("10.0.2.16", "地址相同"), ("", "超时")):
            b = self.phone(5582, [response])
            with patch("qa.peer_run.monotonic", side_effect=[0, 91]), self.assertRaisesRegex(RuntimeError, error):
                wait_for_lan(self.a, b)

    def test_unowned_device_is_never_probed(self):
        from qa.peer_run import wait_for_lan
        b = self.phone(5582, [])
        b.owned.return_value = False
        with self.assertRaisesRegex(RuntimeError, "临时模拟器"):
            wait_for_lan(self.a, b)
        self.a.command.assert_not_called()
        b.command.assert_not_called()


class TestCenter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        quiet = patch("qa.__main__.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_emulator_retry_keeps_failure_and_never_retries_other_assertions(self):
        def fake(stage, folder, cancel):
            path = folder / stage["id"]
            path.mkdir()
            if (folder / ("first-" + stage["id"])).is_dir():
                stage.update(status="passed", exit=0, elapsed=3, log="ok")
                return
            (path / "trace").write_text("first")
            stage.update(status="failed", exit=1, elapsed=4, log="未找到模拟器界面元素")

        with patch.dict("os.environ", {"QITAI_QA_RETRY_UI": "1"}), patch("qa.suite._execute", side_effect=fake):
            stage = dict(id="routes")
            execute(stage, self.out)
            self.assertEqual((stage["status"], stage["elapsed"]), ("passed", 7))
            self.assertTrue((self.out / stage["firstAttempt"]["evidence"]).is_file())
            self.assertEqual((self.out / "first-routes/trace").read_text(), "first")
            self.assertIn("首次未通过", stage["log"])
            failed = dict(id="android", status="failed", exit=1, log="unexpected app error")
            with patch("qa.suite._execute") as attempt:
                execute(failed, self.out)
                self.assertEqual(attempt.call_count, 1)
                self.assertEqual(failed["status"], "failed")

    def test_video_is_kept_on_failure_but_never_counted_as_a_pass(self):
        cmd = ("python -c __import__('pathlib').Path(__import__('sys').argv[-1],'browser.mp4').touch();"
               "__import__('sys').exit(1)")
        stage = dict(id="browser", command=cmd, timeout=5)
        with patch("qa.suite.check_recording", return_value={"duration": 4}):
            execute(stage, self.out)
        self.assertEqual(stage["status"], "failed")
        self.assertEqual(stage["video"]["duration"], 4)

    def test_background_errors_fail_even_after_successful_exit(self):
        for message in ("Unhandled exception", "Traceback (most recent call last):",
                        "Task exception was never retrieved", "Task was destroyed but it is pending!"):
            cmd = "python -c print(bytes.fromhex('" + message.encode().hex() + "').decode())"
            stage = dict(id="smoke", command=cmd, timeout=5)
            execute(stage, self.out)
            self.assertEqual(stage["exit"], 0)
            self.assertEqual(stage["status"], "failed")
            self.assertIn("后台异常", stage["log"])

    def test_suite_selection(self):
        ids = {key: {s["id"] for s in plan(key)} for key in center.SUITES}
        self.assertEqual(ids["full"], ids["quick"] | ids["browser"] | ids["android"])
        self.assertEqual(len(ids["full"]), len(plan("full")))
        self.assertIn("universal", ids["android"])
        for device in ("browser", "android"):
            self.assertIn(device, ids[device])
            self.assertIn("connection", ids[device])
            self.assertNotIn(device, ids["quick"])
        with self.assertRaises(ValueError):
            plan("unknown")

    def test_lock_releases_and_rejects_overlap(self):
        with center.exclusive(self.out):
            with self.assertRaises(SystemExit):
                with center.exclusive(self.out):
                    self.fail("lock should be exclusive")
        with center.exclusive(self.out):
            pass

    def test_log_and_html(self):
        text = clean(f"{ROOT} X-Device: sampleKey token=example https://localhost:1234/#pair=123456")
        self.assertNotIn(str(ROOT), text)
        for key in ("sampleKey", "example", "123456"):
            self.assertNotIn(key, text)
        raw = '</script><img src=x onerror=alert(1)>'
        body = center.render("@@MODEL", {"log": raw})
        self.assertNotIn("</script>", body)
        self.assertEqual(json.loads(body)["log"], raw)

    def test_empty_recording_and_empty_discovery_cannot_pass(self):
        for name in ("browser", "core"):
            stage = dict(id=name, command="python -c pass", timeout=5)
            execute(stage, self.out)
            self.assertEqual(stage["exit"], 0)
            self.assertEqual(stage["status"], "failed")
            self.assertTrue(stage["log"])

    def test_timeout_is_recorded(self):
        stage = dict(id="slow", command="python -c __import__('time').sleep(15)", timeout=.1)
        execute(stage, self.out)
        self.assertEqual(stage["status"], "failed")
        self.assertIn("中止", stage["log"])

    def test_failure_does_not_mask_next_result_or_overwrite_history(self):
        def trial(fail):
            stages = [dict(id="first", label="第一个", command="python -B -c __import__('sys').exit(1)" if fail else "python -V",
                           timeout=5, status="waiting"),
                      dict(id="second", label="第二个", command="python -V", timeout=5, status="waiting")]
            with patch.object(center, "plan", return_value=stages), patch.object(center, "revision", return_value="test"):
                return center.run("quick", self.out)
        self.assertEqual(trial(True), 1)
        first = next(self.out.glob("*/report.json"))
        data = json.loads(first.read_text("utf-8"))
        self.assertEqual([s["status"] for s in data["stages"]], ["failed", "passed"])
        self.assertEqual(trial(False), 0)
        self.assertEqual(len(list(self.out.glob("*/report.json"))), 2)
        self.assertEqual(json.loads(first.read_text("utf-8")), data)
        self.assertIn(first.parent.name, (self.out / "index.html").read_text("utf-8"))

    def test_cancel_is_not_success(self):
        with patch.object(center, "execute", side_effect=KeyboardInterrupt), patch.object(center, "revision", return_value="test"):
            self.assertEqual(center.run("quick", self.out), 130)
        data = json.loads(next(self.out.glob("*/report.json")).read_text("utf-8"))
        self.assertEqual(data["status"], "cancelled")
        self.assertTrue(all(s["status"] == "omitted" for s in data["stages"]))
