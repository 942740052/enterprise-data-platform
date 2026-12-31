"""Offline archive and publication tests. No Docker or deployment files are used."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import platformctl as ctl


# A synthetic custom-format header and payload, not a database or a real restore.
DUMP = b"PGDMP\x01\x10\x00\x04\x08\x01" + bytes(128)


class BackupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "archive"
        self.source.mkdir()
        self.manifest = self.source / "manifest.json"
        for name in ctl.SETTINGS:
            (self.source / name).write_bytes(b"" if name in {"intake.env", "source-ca.crt"} else b"private")
        (self.source / "live.env").write_bytes(b"EDP_INSTANCE=original\n")
        for db in ctl.DATABASES:
            (self.source / (db + ".dump")).write_bytes(DUMP)
        self.seal()
        for guard in (patch.object(ctl, "RUNTIME", self.root),
                      patch.object(subprocess, "run", side_effect=AssertionError("External process"))):
            guard.start()
            self.addCleanup(guard.stop)

    def seal(self):
        # Existing deployments have a flat filename-to-checksum map.
        self.files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in self.source.iterdir() if p != self.manifest}
        self.manifest.write_text(json.dumps(self.files, indent=2), encoding="ascii")

    def test_legacy_archive_and_offline_cli(self):
        output = io.StringIO()
        with patch.object(ctl.os, "umask"), patch.object(sys, "argv", ["ctl", "verify-backup", str(self.source)]), \
                redirect_stdout(output):
            ctl.main()
        self.assertIn("verified", output.getvalue())
        self.assertNotIn("private", output.getvalue())
        self.assertEqual(set(self.root.iterdir()), {self.source})

    def test_missing_and_corrupt_file_rejected_before_restore(self):
        for name in self.files:
            with self.subTest(name=name):
                path = self.source / name
                content = path.read_bytes()
                path.unlink()
                with self.assertRaises(SystemExit):
                    ctl.verify_backup(self.source)
                path.write_bytes(content + b"private")
                with self.assertRaises(SystemExit):
                    ctl.restore("unused", self.source)
                self.assertFalse((self.root / "unused").exists())
                path.write_bytes(content)

    def test_invalid_manifest_and_duplicate_keys_do_not_echo_input(self):
        original = self.manifest.read_text(encoding="ascii")
        for raw in ("", "private", "null", "[]", "{}", original + "private",
                    '{"reader.secret":"private",' + original[1:],
                    json.dumps({**self.files, "../private": "a" * 64}),
                    json.dumps({**self.files, "server.key": "private"}),
                    json.dumps({**self.files, "live.env": 0}), " " * 65536 + original):
            self.manifest.write_text(raw, encoding="ascii")
            with self.assertRaises(SystemExit) as caught:
                ctl.verify_backup(self.source)
            self.assertNotIn("private", str(caught.exception))

    def test_rejects_non_custom_or_truncated_dump_even_with_updated_checksum(self):
        for content in (b"", b"PGDMP", b"SQL" + bytes(128), DUMP[:10] + b"\x03" + DUMP[11:]):
            (self.source / "warehouse.dump").write_bytes(content)
            self.seal()
            with self.assertRaisesRegex(SystemExit, "warehouse.dump"):
                ctl.verify_backup(self.source)

    def test_rejects_symlinks_to_otherwise_valid_files_and_directories(self):
        for target in (self.manifest, self.source / "server.key", self.source / "platform.dump", self.source):
            original = target.rename(self.root / "original")
            try:
                target.symlink_to(original, target_is_directory=original.is_dir())
            except OSError:
                # Windows often disallows symlinks. Simulate link metadata there;
                # CI still exercises real links on Linux.
                original.rename(target)
                lstat = Path.lstat

                def metadata(path):
                    return Mock(st_mode=stat.S_IFLNK) if path == target else lstat(path)

                with patch.object(Path, "lstat", metadata), self.assertRaisesRegex(SystemExit, "links"):
                    ctl.verify_backup(self.source)
                continue
            with self.assertRaises(SystemExit):
                ctl.verify_backup(self.source)
            target.unlink()
            original.rename(target)

    def deployment(self, fail=False):
        app = ctl.Deployment.__new__(ctl.Deployment)
        app.path = self.source
        app.check = Mock()
        running = " ".join(["postgres", *ctl.WRITERS])

        def compose(*args, **kwargs):
            if args[0] == "ps":
                return Mock(stdout=running)
            if args[0] == "exec":
                self.assertFalse(list((app.path / "backups").glob("[0-9]*")))
                if fail and args[-1] == "warehouse":
                    raise subprocess.CalledProcessError(1, "docker")
                kwargs["stdout"].write(DUMP)

        app.run = Mock(side_effect=compose)
        return app

    def test_backup_published_at_once_and_restorable(self):
        app = self.deployment()
        with redirect_stdout(io.StringIO()):
            app.backup()
        target, = (app.path / "backups").iterdir()
        self.assertRegex(target.name, r"^\d{8}T\d{6}Z$")
        app.check.assert_called_once()
        with patch.object(ctl, "ensure_unused"), patch.object(ctl.Deployment, "run") as compose, \
                redirect_stdout(io.StringIO()):
            ctl.restore("restored", target)
        self.assertEqual([c.args[-1] for c in compose.call_args_list if "pg_restore" in c.args], list(ctl.DATABASES))
        self.assertEqual(ctl.Deployment("restored").values["EDP_INSTANCE"], "restored")
        self.assertFalse((self.root / "restored" / "restoring").exists())

    def test_failed_dump_restarts_services_without_publishing(self):
        app = self.deployment(fail=True)
        with self.assertRaises(subprocess.CalledProcessError):
            app.backup()
        self.assertEqual(app.run.call_args.args[0], "up")
        self.assertEqual(list((app.path / "backups").iterdir()), [])
