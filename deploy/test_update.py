"""临时目录模拟部署；测试不调用真实的服务管理器、数据库或网络。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import update as u


class TestUpdate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("PANEL", "SITE", "UNIT", "PROXY", "CONFIG", "DEFAULT", "DATA", "BACKUPS"):
            mocked = patch.object(u, name, self.root / name)
            mocked.start()
            self.addCleanup(mocked.stop)
        u.BACKUPS.mkdir()
        u.DATA.mkdir()
        (u.DATA / "CURRENT").write_text("original admin")
        u.CONFIG.write_text("original client config")
        self.args = SimpleNamespace(install_deps=False)
        self.domain = "admin.example.org"
        self.site = (u.DEPLOY / "panel.conf.example").read_text().replace("panel.example.com", self.domain)
        self.commands = []
        self.active = {u.SERVICE, "trojan"}

        def record(*cmd, **kwargs):
            self.commands.append(cmd)
            if cmd[0] == "systemctl":
                if cmd[1] in ("start", "enable"):
                    self.active.add(cmd[-1])
                if cmd[1] == "stop":
                    self.active.discard(cmd[-1])
            return SimpleNamespace(returncode=0)

        for name, value in dict(run=record, output=lambda *a: "1234", active=self.active.__contains__,
                                build=lambda target: target.write_text("patched"),
                                validate_sites=lambda: None, install_deps=lambda allow, need_nginx: None,
                                wait_ready=lambda domain, panel: None).items():
            mock = patch.object(u, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(u.subprocess, "run", return_value=SimpleNamespace(returncode=1))
        mock.start()
        self.addCleanup(mock.stop)

    def apply(self, site=None, acme=None, panel=None):
        panel = panel or u.Panel(u.PANEL, 18080)
        with tempfile.TemporaryDirectory(dir=self.root) as work:
            with patch.object(u, "preflight", return_value=(self.domain, site, acme, panel)):
                u.update(self.args, self.domain, site, acme, panel, Path(work))

    def assert_preserved(self):
        self.assertEqual(u.CONFIG.read_text(), "original client config")
        self.assertEqual((u.DATA / "CURRENT").read_text(), "original admin")
        self.assertIn(u.SERVICE, self.active)
        self.assertFalse(any(cmd[-1] in ("trojan", "docker", "mariadb") for cmd in self.commands))

    def test_first_migration_and_rollback(self):
        acme = self.root / "cert.conf"
        acme.write_text("Le_Webroot='no'\n")
        u.DEFAULT.symlink_to("original-site")
        self.apply(self.site, acme)
        self.assertEqual(u.PANEL.read_text(), "patched")
        self.assertIn(self.domain, u.SITE.read_text())
        self.assertIn(u.ACME_ROOT, acme.read_text())
        backup, = u.BACKUPS.glob("update-*")
        self.assertEqual((backup / "manager/CURRENT").read_text(), "original admin")
        u.restore(backup)
        self.assertTrue(u.DEFAULT.is_symlink())
        self.assertFalse(u.SITE.exists())
        self.assertFalse(u.PANEL.exists())
        self.assertEqual(acme.read_text(), "Le_Webroot='no'\n")
        self.assert_preserved()

    def test_failed_health_check_restores_previous_binary(self):
        u.PANEL.write_text("previous")
        u.SITE.write_text("existing site")
        with patch.object(u, "wait_ready", side_effect=RuntimeError("health failed")):
            with self.assertRaisesRegex(RuntimeError, "health failed"):
                self.apply()
        self.assertEqual(u.PANEL.read_text(), "previous")
        self.assertEqual(u.SITE.read_text(), "existing site")
        self.assert_preserved()

    def test_same_build_does_not_restart(self):
        u.PANEL.write_text("patched")
        with patch.object(u, "verify") as verify:
            self.apply()
            verify.assert_called_once_with(self.domain, u.Panel(u.PANEL, 18080))
        self.assertEqual(self.commands, [])

    def test_build_failure_leaves_running_panel_untouched(self):
        u.PANEL.write_text("previous")
        with patch.object(u, "build", side_effect=RuntimeError("build failed")):
            with self.assertRaisesRegex(RuntimeError, "build failed"):
                self.apply()
        self.assertEqual(u.PANEL.read_text(), "previous")
        self.assertEqual(self.commands, [])
        self.assert_preserved()

    def test_bad_site_does_not_stop_panel(self):
        with self.assertRaises(RuntimeError):
            self.apply("server {}")
        self.assertEqual(self.commands, [])
        self.assert_preserved()

    def test_migration_failure_restores_default_site_and_acme(self):
        acme = self.root / "cert.conf"
        acme.write_text("Le_Webroot='no'\n")
        u.DEFAULT.symlink_to("original-site")
        with patch.object(u, "wait_ready", side_effect=RuntimeError("health failed")):
            with self.assertRaisesRegex(RuntimeError, "health failed"):
                self.apply(self.site, acme)
        self.assertEqual(u.DEFAULT.readlink(), Path("original-site"))
        self.assertEqual(acme.read_text(), "Le_Webroot='no'\n")
        for p in (u.PANEL, u.UNIT, u.PROXY, u.SITE):
            self.assertFalse(p.exists())
        self.assert_preserved()

    def test_patched_service_matches_only_local_listener_and_exact_command(self):
        binary = u.PANEL.parent / "trojan-web.subfix-abcdef012345"
        self.assertTrue(u.panel_path(binary))
        self.assertFalse(u.panel_path(self.root.parent / binary.name))
        for port in (8080, 18080):
            argv = [bytes(binary), b"web", b"--host", b"127.0.0.1", b"--port", str(port).encode()]
            with patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=0, st_mode=0o755)), (
                patch.object(u, "listener", return_value=[f"LISTEN 0 64 127.0.0.1:{port} pid=42,"])
            ), patch.object(u, "check_admin"):
                self.assertEqual(u.existing_panel("42", binary, argv), u.Panel(binary, port))
                with self.assertRaises(RuntimeError):
                    u.existing_panel("43", binary, argv)
                with self.assertRaises(RuntimeError):
                    u.existing_panel("42", binary, argv + [b"--ssl"])

    def test_existing_override_preserves_port_and_rollback(self):
        for port in (8080, 18080):
            with self.subTest(port=port):
                binary = self.root / f"trojan-web.subfix-{port}"
                binary.write_text("previous")
                panel = u.Panel(binary, port)
                with patch.object(u, "install_deps") as deps:
                    self.apply(panel=panel)
                    deps.assert_called_once_with(False, port == 18080)
                self.assertEqual(binary.read_text(), "patched")
                self.assertFalse(u.UNIT.exists())
                self.assertFalse(u.SITE.exists())
                backup, = [b for b in u.BACKUPS.glob("update-*") if (b / binary.name).exists()]
                u.restore(backup)
                self.assertEqual(binary.read_text(), "previous")

    def test_subscription_rejects_login_page_and_unauthorized(self):
        for response in ("Unauthorized\n401", "<html>login</html>\n200", "token is error\n404"):
            with patch.object(u, "output", return_value=response):
                with self.assertRaises(RuntimeError):
                    u.check_subscription("http://127.0.0.1:8080/")
        with patch.object(u, "output", return_value="token is error\n200") as probe:
            u.check_subscription("https://admin.example.org:8443/", "admin.example.org")
            self.assertIn("admin.example.org:8443:127.0.0.1", probe.call_args.args)
            self.assertTrue(probe.call_args.args[-1].endswith("/trojan/user/subscribe?token=probe"))

    def test_uninitialized_admin_stops_update(self):
        with patch.object(u, "output", return_value='{"code":201}'):
            with self.assertRaises(RuntimeError):
                u.check_admin(80)
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
