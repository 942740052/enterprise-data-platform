"""Configuration checks use only synthetic instance files and rendered settings."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from ops import platformctl, preflight


class PreflightTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        for name in platformctl.SETTINGS:
            (self.path / name).touch()
        self.app = Mock(path=self.path)
        self.configure("localhost", "127.0.0.1")
        self.api = {"PLATFORM_ALERT_WEBHOOK": ""}
        self.worker = {}
        self.scheduler = {"PLATFORM_DATASETS": ""}
        self.services = {name: {"environment": env} for name, env in
                         [("backend", self.api), ("backfill-worker", self.worker), ("scheduler", self.scheduler)]}
        self.profile = dict(id="stock", name="库存", host="source", port=5432, database="ops", schema="public",
                            user="readonly", passwordEnv="DB_PASSWORD",
                            tables={"inventory": {"name": "Inventory", "columns": {"code": "text", "qty": "int4"}}})
        self.profiles = self.path / "profiles.json"
        self.profiles.write_text("[]")
        cert = patch.object(preflight, "check_certificate")
        self.cert = cert.start()
        self.addCleanup(cert.stop)

    def configure(self, host, bind):
        origin = "https://" + host
        self.app.values = dict(EDP_ORIGIN=origin, EDP_HOST=host, EDP_PORT="443", EDP_BIND=bind, EDP_AUTHORITY=host)
        client = dict(clientId="platform-web", rootUrl=origin, webOrigins=[origin], redirectUris=[origin + "/*"])
        (self.path / "platform-realm.json").write_text(json.dumps(dict(realm="platform", clients=[client])))

    def check(self, production=False):
        self.app.run.return_value.stdout = json.dumps({"services": self.services})
        with redirect_stdout(StringIO()) as out:
            preflight.run(self.app, platformctl.SETTINGS, production)
        self.assertNotIn("private-value", out.getvalue())

    def test_file_only_and_production(self):
        self.check()
        self.cert.assert_called_once_with(self.path, "localhost", 1)
        self.app.run.assert_called_once_with("config", "--format", "json", capture_output=True, timeout=45)
        with self.assertRaisesRegex(SystemExit, "企业入口"):
            self.check(True)
        self.configure("data.company.test", "10.8.2.17")
        self.check(True)
        self.cert.assert_called_with(self.path, "data.company.test", 30)

    def test_incomplete_deployment_and_callback_drift(self):
        marker = self.path / "restoring"
        marker.touch()
        with self.assertRaisesRegex(SystemExit, "恢复未完成"):
            self.check()
        marker.unlink()
        self.app.values.update(EDP_PORT="8443", EDP_ORIGIN="https://localhost:8443", EDP_AUTHORITY="localhost:8443")
        with self.assertRaisesRegex(SystemExit, "回调"):
            self.check()
        self.profiles.unlink()
        with self.assertRaisesRegex(SystemExit, "profiles.json"):
            self.check()
        self.app.run.assert_not_called()

    def test_profile_injection_and_missing_ca(self):
        self.profiles.write_text(json.dumps([self.profile]))
        self.api["DB_PASSWORD"] = "private-value"
        for secret in ("", "different"):
            self.worker["DB_PASSWORD"] = secret
            with self.assertRaisesRegex(SystemExit, "passwordEnv"):
                self.check()
        self.worker["DB_PASSWORD"] = "private-value"
        with self.assertRaisesRegex(SystemExit, "source-ca"):
            self.check()
        with patch.object(preflight.ssl, "SSLContext"):
            self.check()

    def test_invalid_contracts_and_embedded_secret_are_rejected(self):
        self.api["DB_PASSWORD"] = self.worker["DB_PASSWORD"] = "private-value"
        for data in ([self.profile] * 2, [dict(self.profile, password="private-value")],
                     [dict(self.profile, tables={"x": {"name": "table", "columns": {"qty": "unknown"}}})],
                     [dict(self.profile, id="csv-upload")], [dict(self.profile, port=True)]):
            self.profiles.write_text(json.dumps(data))
            with self.assertRaises(SystemExit) as exc:
                self.check()
            self.assertNotIn("private-value", str(exc.exception))
        self.profiles.write_text('[{"id":"x","id":"private-value"}]')
        with self.assertRaisesRegex(SystemExit, "重复"):
            self.check()

    def test_scheduler_and_notification_configuration(self):
        for url in ("http://notify", "https://private-value@host/path", "https://host/path#private-value"):
            self.api["PLATFORM_ALERT_WEBHOOK"] = url
            with self.assertRaisesRegex(SystemExit, "HTTPS"):
                self.check()
        self.api["PLATFORM_ALERT_WEBHOOK"] = "https://hooks.test/private-value"
        self.scheduler.update(PLATFORM_DATASETS="techops", RAW_BUCKET="raw", S3_ENDPOINT="https://object.test")
        with self.assertRaisesRegex(SystemExit, "techops"):
            self.check()
        self.scheduler.update(TICKET_BUCKET="ops", TICKET_MANIFEST="manifest.json")
        self.check()

    def test_compose_errors_are_redacted(self):
        self.app.run.side_effect = subprocess.CalledProcessError(1, ["private-value"], stderr="private-value")
        with self.assertRaisesRegex(SystemExit, "Compose") as exc:
            self.check()
        self.assertNotIn("private-value", str(exc.exception))
