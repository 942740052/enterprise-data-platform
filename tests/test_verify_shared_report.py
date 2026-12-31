import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from examples import verify_shared_report as verifier


class VerifySharedReportTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.csv = Path(tmp.name) / "private-records.csv"
        self.csv.write_text("dimension,金额,数量\n001,12.50,3\n002,,5\n", encoding="utf-8-sig")
        self.params = dict(origin="https://platform.example", secret_file=Path("private.secret"),
                           ca=Path("private.crt"), report=7, revision=1, expected=self.csv)
        mock = patch.object(verifier, "shared_reports")
        self.client = mock.start()
        self.addCleanup(mock.stop)
        self.result = dict(id=7, revision=1, snapshotAt="2024-05-01T12:00:00.123+08:00",
                           grouped=True, truncated=False, columns=["金额", "数量"],
                           rows=[dict(dimension="002", values=[None, "5"]),
                                 dict(dimension="001", values=["12.5", "3.0"])])
        self.client.return_value = self.result
        self.args = ["--origin", self.params["origin"], "--secret-file", "private.secret", "--ca", "private.crt",
                     "--expected", str(self.csv), "--report", "7", "--revision", "1"]

    def verify(self, **overrides):
        return verifier.verify_shared_report(**{**self.params, **overrides})

    def test_exact_decimals_nulls_bom_and_reordered_groups(self):
        self.assertEqual(self.verify(), dict(ok=True, report=7, revision=1, rows=2, metrics=2))
        self.client.assert_called_once_with("https://platform.example", Path("private.secret"),
                                            ca=Path("private.crt"), report=7)
        for values in (["12.50000000000000000000001", "3"], ["0", "3"], [None, "3"]):
            self.result["rows"][1]["values"] = values
            with self.assertRaisesRegex(verifier.VerificationError, "values_mismatch"):
                self.verify()

    def test_no_grouping_and_null_versus_zero(self):
        self.csv.write_text('金额,数量\n,9007199254740993\n', encoding="utf-8")
        self.result.update(grouped=False, rows=[dict(dimension=None, values=[None, "9007199254740993.0"])])
        self.assertEqual(self.verify()["rows"], 1)
        self.result["rows"][0]["values"][0] = "0"
        with self.assertRaisesRegex(verifier.VerificationError, "values_mismatch"):
            self.verify()

    def test_refuses_wrong_id_revision_truncation_and_changed_schema(self):
        for changes in (dict(id=8), dict(revision=2), dict(revision=True), dict(truncated=True),
                        dict(truncated=0), dict(grouped=1), dict(grouped=False), dict(columns=["数量", "金额"])):
            with self.subTest(changes=changes), self.assertRaises(verifier.VerificationError):
                self.client.return_value = {**self.result, **changes}
                self.verify()

    def test_group_keys_and_report_shape_are_strict(self):
        first, second = self.result["rows"]
        for rows in ([], [first], [first, first], [first, second, dict(second, dimension="003")],
                     [first, dict(second, dimension="1")], [first, dict(second, dimension=None)],
                     [first, dict(second, values=["12.5"])], [first, dict(second, values=[12.5, "3"])],
                     [dict(first, values=["", "5"]), second], [first, {}], None):
            with self.subTest(rows=rows), self.assertRaises(verifier.VerificationError):
                self.result["rows"] = rows
                self.verify()

    def test_invalid_reference_fails_before_api_request(self):
        for text in ("", "dimension,x\n", "dimension,x,x\n1,1,1\n", "dimension,x\n1,1\n1,2\n",
                     "x\n1\n2\n", "dimension,x\n,1\n", "dimension,x\n1,1,2\n", 'x\n"bad\n',
                     "x\nNaN\n", "x\nInfinity\n", "x\n1_000\n", "x\n \n", "x\n\n",
                     "dimension,x\n" + "".join(f"{i},1\n" for i in range(201))):
            with self.subTest(text=text[:30]):
                self.csv.write_text(text, encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(verifier.main(self.args), 1)
                self.assertFalse(json.loads(log.getvalue())["ok"])
        self.client.assert_not_called()

    def test_freshness_uses_snapshot_time_not_query_time(self):
        now = datetime.now(timezone.utc)
        self.result["queriedAt"] = now.isoformat()
        self.result["snapshotAt"] = (now - timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.assertTrue(self.verify(max_age_hours=1)["ok"])
        for timestamp in ((now - timedelta(hours=2)).isoformat(), (now + timedelta(days=1)).isoformat(),
                          "2024-13-01T15:30:00Z", "2024-01-01T15:30:00", None):
            with self.subTest(timestamp=timestamp), self.assertRaises(verifier.VerificationError):
                self.result["snapshotAt"] = timestamp
                self.verify(max_age_hours=1)

    def test_cli_rejects_invalid_arguments_without_echo(self):
        for options in (["--revision", "0"], ["--max-age-hours", "-1"], ["--report", "private.secret"]):
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit) as caught:
                    verifier.main(self.args + options)
                self.assertEqual(caught.exception.code, 2)
                self.assertNotIn("private", err.getvalue())
        self.client.assert_not_called()

    def test_cli_outputs_counts_and_sanitized_errors(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(verifier.main(self.args), 0)
        self.assertEqual(json.loads(output.getvalue()), dict(ok=True, report=7, revision=1, rows=2, metrics=2))
        for problem in (HTTPError("https://private", 404, "private", {}, None), OSError("private.secret")):
            self.client.side_effect = problem
            with contextlib.redirect_stdout(io.StringIO()) as log:
                self.assertEqual(verifier.main(self.args), 1)
            self.assertNotIn("private", log.getvalue())
            self.assertFalse(json.loads(log.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
