"""Read a completed object-storage manifest and load a consistent ticket snapshot."""

from collections import defaultdict
from contextlib import closing
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError
from psycopg import sql

import ingest
from snapshot_errors import InputRejected


BUCKET = os.getenv("TICKET_BUCKET", "techops-demo")
MANIFEST = os.getenv("TICKET_MANIFEST", "tickets/current.json")
COLUMNS = ("ticket_id", "team_id", "created_at", "resolved_at", "status")
BUSINESS_TIME_ZONE = ZoneInfo("Asia/Shanghai")
MAX_CSV_BYTES = 10 * 1024 * 1024
TARGET_SCHEMA = "techops_ods_service_desk"


def read_object(s3, key, limit):
    with closing(s3.get_object(Bucket=BUCKET, Key=key)["Body"]) as body:
        content = body.read(limit + 1)
    if len(content) > limit:
        raise InputRejected("SOURCE_FILE_SIZE", "Object exceeds configured limit")
    return content


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise InputRejected("SOURCE_SCHEMA_INVALID", "Ticket timestamps must include a UTC offset")
    return parsed


def load_snapshot(warehouse, schema, read, archive=None):
    manifest_bytes = read(MANIFEST, 128 * 1024)
    manifest = json.loads(manifest_bytes)
    first = date.fromisoformat(manifest["covered_from"])
    last = date.fromisoformat(manifest["covered_to"])
    as_of = timestamp(manifest["data_as_of"]).astimezone(timezone.utc)
    if manifest["schema_version"] != 1 or not 0 <= (last - first).days < 366:
        raise InputRejected("SOURCE_MANIFEST_INVALID", "Unsupported schema version or snapshot date range")
    partitions = manifest["partitions"]
    dates = {date.fromisoformat(part["date"]) for part in partitions}
    if len(partitions) != len(dates) or len(dates) != (last - first).days + 1 or min(dates) != first or max(dates) != last:
        raise InputRejected("SOURCE_MANIFEST_INVALID", "The manifest must identify one object per covered date")

    if archive:
        archive.add(MANIFEST, io.BytesIO(manifest_bytes), 0)
    with warehouse.cursor() as cursor:
        target_table = sql.Identifier(schema, "tickets")
        cursor.execute(sql.SQL("TRUNCATE {}").format(target_table))
        with cursor.copy(sql.SQL("""
            COPY {}
                (ticket_id, team_id, created_at, resolved_at, status) FROM STDIN
            """).format(target_table)) as target:
            for part in partitions:
                digest = part["sha256"]
                expected_key = f'tickets/{part["date"]}/{digest}.csv'
                if part["key"] != expected_key:
                    raise InputRejected("SOURCE_MANIFEST_INVALID", "Partition key must include its day and checksum")
                content = read(expected_key, MAX_CSV_BYTES)
                if sha256(content).hexdigest() != digest:
                    raise InputRejected("SOURCE_FILE_CHECKSUM", "Partition checksum does not match")
                reader = csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""), strict=True)
                if tuple(reader.fieldnames or ()) != COLUMNS:
                    raise InputRejected("SOURCE_SCHEMA_INVALID", "Unexpected ticket fields")
                count = 0
                for row in reader:
                    if None in row or any(row[column] is None for column in COLUMNS):
                        raise InputRejected("SOURCE_SCHEMA_INVALID", "Unexpected ticket row length")
                    created = timestamp(row["created_at"])
                    if created.astimezone(BUSINESS_TIME_ZONE).date().isoformat() != part["date"]:
                        raise InputRejected("SOURCE_COVERAGE_INVALID", "Ticket is outside its creation-day partition")
                    resolved = timestamp(row["resolved_at"]) if row["resolved_at"] else None
                    target.write_row((row["ticket_id"], row["team_id"], created, resolved, row["status"]))
                    count += 1
                if count != part["rows"]:
                    raise InputRejected("SOURCE_FILE_ROW_COUNT", "Partition row count does not match")
                if archive:
                    archive.add(expected_key, io.BytesIO(content), count)
    return first, last, as_of


def extract(warehouse, archive, previous):
    def read(key, limit):
        return read_object(archive.s3, key, limit)

    coverage = load_snapshot(warehouse, TARGET_SCHEMA, read, archive)
    return archive.seal(coverage, "partition_snapshot")


def ods_tables():
    return TARGET_SCHEMA, ("tickets",)


def replay(warehouse, batch, paths, counts):
    def read(key, limit):
        if paths[key].stat().st_size > limit:
            raise InputRejected("SOURCE_FILE_SIZE", "Archived partition exceeds configured limit")
        return paths.pop(key).read_bytes()

    coverage = load_snapshot(warehouse, "pg_temp", read)
    if batch.mode != "partition_snapshot" or coverage != batch.coverage or paths:
        raise InputRejected("ARCHIVE_INVALID", "Inconsistent archived partition manifest")


def seed():
    with open(Path("fixtures") / "tickets.csv", newline="", encoding="utf-8") as fixture:
        by_date = defaultdict(list)
        for row in csv.DictReader(fixture):
            day = timestamp(row["created_at"]).astimezone(BUSINESS_TIME_ZONE).date().isoformat()
            by_date[day].append(row)

    with closing(ingest.client()) as s3:
        ingest.ensure_bucket(s3, BUCKET)
        partitions = []
        for day, rows in sorted(by_date.items()):
            output = io.StringIO(newline="")
            writer = csv.DictWriter(output, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
            content = output.getvalue().encode()
            checksum = sha256(content).hexdigest()
            key = f"tickets/{day}/{checksum}.csv"
            s3.put_object(Bucket=BUCKET, Key=key, Body=content, ContentType="text/csv")
            partitions.append({"date": day, "key": key, "sha256": checksum, "rows": len(rows)})
        manifest = {
            "schema_version": 1,
            "covered_from": min(by_date), "covered_to": max(by_date),
            "data_as_of": "2026-11-03T01:00:00+00:00",
            "partitions": partitions,
        }
        try:
            s3.put_object(Bucket=BUCKET, Key=MANIFEST, IfNoneMatch="*",
                          Body=json.dumps(manifest).encode(), ContentType="application/json")
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            print(f"Demo manifest already exists: s3://{BUCKET}/{MANIFEST}")
        else:
            print(f"Seeded s3://{BUCKET}/{MANIFEST}")
