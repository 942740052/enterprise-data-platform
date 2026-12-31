"""Reconcile a pinned shared report with an independent UTF-8 CSV, without logging its contents."""
import argparse
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError

if __package__:
    from .shared_reports import shared_reports
else:
    from shared_reports import shared_reports


class VerificationError(ValueError):
    """Only use fixed, non-sensitive error codes in this exception."""


def number(value):
    if value is None:
        return None
    if (not isinstance(value, str) or len(value) > 256
            or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", value)):
        raise VerificationError("invalid_number")
    try:
        return Decimal(value)
    except InvalidOperation:
        raise VerificationError("invalid_number") from None


def add_row(rows, grouped, dimension, values, width):
    if grouped:
        if not isinstance(dimension, str) or not dimension.strip() or len(dimension) > 256 or "\0" in dimension:
            raise VerificationError("invalid_dimension")
    elif dimension is not None:
        raise VerificationError("unexpected_dimension")
    if dimension in rows:
        raise VerificationError("duplicate_row")
    if len(rows) >= 200 or not isinstance(values, list) or len(values) != width:
        raise VerificationError("invalid_row")
    rows[dimension] = tuple(number(v) for v in values)


def read_expected(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        header = next(reader, [])
        grouped = header[:1] == ["dimension"]
        columns = header[1:] if grouped else header
        if (not 1 <= len(columns) <= 4 or len(set(col.strip() for col in header)) != len(header)
                or any(not col.strip() or len(col) > 40 or not col.isprintable() for col in columns)):
            raise VerificationError("invalid_header")
        rows = {}
        for row in reader:
            if len(row) != len(header):
                raise VerificationError("invalid_row")
            cells = row[1:] if grouped else row
            add_row(rows, grouped, row[0] if grouped else None,
                    [v if v != "" else None for v in cells], len(columns))
        if not rows:
            raise VerificationError("empty_csv")
        return grouped, columns, rows


def check_age(timestamp, max_age_hours):
    if not isinstance(timestamp, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?"
            r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", timestamp):
        raise VerificationError("invalid_snapshot_time")
    # Python 3.10 needs an explicit UTC offset and 3 or 6 fractional digits.
    normalized = re.sub(r"\.([0-9]+)", lambda m: "." + m[1].ljust(6, "0")[:6], timestamp)
    try:
        snapshot = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        raise VerificationError("invalid_snapshot_time") from None
    age = (datetime.now(timezone.utc) - snapshot).total_seconds()
    if age < 0 or (max_age_hours is not None and age > max_age_hours * 3600):
        raise VerificationError("snapshot_out_of_range")


def verify_shared_report(*, origin, secret_file, report, revision, expected, ca=None, max_age_hours=None):
    """Return counts only. Reject incomplete, ambiguous or stale results before comparing values."""
    numbers = [report, revision]
    if max_age_hours is not None:
        numbers.append(max_age_hours)
    if any(type(n) is not int or not 0 < n < 2**63 for n in numbers):
        raise VerificationError("invalid_arguments")
    grouped, columns, reference = read_expected(expected)
    result = shared_reports(origin, secret_file, ca=ca, report=report)
    if not isinstance(result, dict) or result.get("truncated") is not False:
        raise VerificationError("incomplete_report")
    for key, pinned in (("id", report), ("revision", revision)):
        if type(result.get(key)) is not int or result[key] != pinned:
            raise VerificationError("report_or_revision_mismatch")
    if result.get("grouped") is not grouped or result.get("columns") != columns:
        raise VerificationError("schema_mismatch")
    check_age(result.get("snapshotAt"), max_age_hours)
    if not isinstance(result.get("rows"), list) or not result["rows"]:
        raise VerificationError("empty_report")
    actual = {}
    for row in result["rows"]:
        if not isinstance(row, dict) or "dimension" not in row:
            raise VerificationError("invalid_row")
        add_row(actual, grouped, row["dimension"], row.get("values"), len(columns))
    if reference.keys() != actual.keys():
        raise VerificationError("groups_mismatch")
    if reference != actual:
        raise VerificationError("values_mismatch")
    return dict(ok=True, report=report, revision=revision, rows=len(actual), metrics=len(columns))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default error includes raw argument values and paths.
        self.exit(2, '{"ok":false,"error":"invalid_arguments"}\n')


def positive(value):
    if not re.fullmatch(r"[0-9]{1,19}", value) or not 0 < int(value) < 2**63:
        raise ValueError()
    return int(value)


def main(argv=None):
    cli = Parser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--origin", required=True)
    cli.add_argument("--secret-file", type=Path, required=True)
    cli.add_argument("--ca", type=Path)
    cli.add_argument("--report", type=positive, required=True)
    cli.add_argument("--revision", type=positive, required=True)
    cli.add_argument("--expected", type=Path, required=True,
                     help="CSV with optional leading dimension column, followed by metric names in order")
    cli.add_argument("--max-age-hours", type=positive, help="maximum age of the main snapshot")
    args = cli.parse_args(argv)
    try:
        summary = verify_shared_report(**vars(args))
    except VerificationError as exc:
        summary = dict(ok=False, error=str(exc))
    except HTTPError as exc:
        exc.close()
        summary = dict(ok=False, error="platform_http_error", status=exc.code)
    except (csv.Error, UnicodeDecodeError):
        summary = dict(ok=False, error="invalid_encoding_or_csv")
    except Exception:
        # Library and transport exceptions may contain file paths, URLs and raw server responses.
        summary = dict(ok=False, error="read_failed")
    print(json.dumps(summary))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
