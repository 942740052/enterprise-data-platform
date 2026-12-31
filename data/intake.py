"""Read allowlisted PostgreSQL columns into independent staging snapshots."""
from hashlib import sha256
import csv
import io
from datetime import date
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg import sql

from publish_snapshot import connect_warehouse
from snapshot_errors import InputRejected

PROFILES = Path("/etc/platform/intake.json")
TYPES = {"text", "int8", "int4", "timestamptz", "date", "bool", "numeric"}
RESERVED = {"oid", "ctid", "xmin", "xmax", "cmin", "cmax", "tableoid"}
IDENTIFIER = re.compile("[a-z][a-z0-9_]{0,62}")


def profile_hash(profile):
    # Match the API's registration fingerprint. Display names and password values may change.
    lines = [str(profile[key]) for key in ("id", "host", "port", "database", "schema", "user", "passwordEnv")]
    for table, spec in sorted(profile["tables"].items()):
        for field, kind in sorted(spec["columns"].items()):
            lines.append(f"{table}.{field}:{kind}")
    return sha256("\n".join(lines).encode("utf-8")).hexdigest()


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate configuration field")
    return fields


def load_profile(profile_id, digest):
    try:
        profiles = json.loads(PROFILES.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        profile, = [item for item in profiles if item["id"] == profile_id]
        if (not re.fullmatch("[a-z][a-z0-9_-]{0,62}", profile_id)
                or not re.fullmatch("[A-Za-z0-9.-]+", profile["host"])
                or type(profile["port"]) is not int or not 1 <= profile["port"] <= 65535
                or not re.fullmatch("[A-Za-z0-9_-]+", profile["database"])
                or not profile["user"].strip() or re.search(r"[\x00-\x1f\x7f-\x9f]", profile["user"])
                or not re.fullmatch("[A-Z][A-Z0-9_]*", profile["passwordEnv"])
                or not IDENTIFIER.fullmatch(profile["schema"])
                or not profile["tables"] or profile_hash(profile) != digest):
            raise ValueError
        for name, spec in profile["tables"].items():
            if (not IDENTIFIER.fullmatch(name) or not spec["columns"]
                    or any(not IDENTIFIER.fullmatch(col) or col in RESERVED or kind not in TYPES
                           for col, kind in spec["columns"].items())):
                raise ValueError
        return profile
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise InputRejected("PROFILE_CHANGED", "Invalid or mismatched source configuration") from None


def check_access(platform, job_id):
    row = platform.execute("""
        SELECT enabled, authorized, plan_enabled, profile, profile_hash
        FROM intake_dispatch WHERE id = %s
    """, (job_id,)).fetchone()
    if not row or not row[1]:
        raise InputRejected("ACCESS_REVOKED", "Operator is no longer authorized")
    if row[3] == "csv-upload":
        return {"id": "csv-upload", "digest": row[4]}
    if not row[0]:
        raise InputRejected("DISABLED", "Connection was disabled")
    if not row[2]:
        raise InputRejected("PLAN_PAUSED", "Plan was paused")
    return load_profile(row[3], row[4])


def cell_type(value):
    if re.fullmatch(r"-?(?:0|[1-9][0-9]{0,37})(?:\.[0-9]{1,18})?", value):
        return "numeric"
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            date.fromisoformat(value)
            return "date"
        except ValueError:
            pass
    return "text"


def upload_snapshot(platform, warehouse, job_id, mapping, key, profile):
    saved = platform.execute("SELECT content FROM pending_upload WHERE job_id=%s", (job_id,)).fetchone()
    if not saved or sha256(saved[0]).hexdigest() != profile["digest"]:
        raise InputRejected("CSV_INVALID", "Missing or changed file")
    invalid = InputRejected("CSV_INVALID", "Invalid encoding, columns or row count")
    try:
        with io.TextIOWrapper(io.BytesIO(saved[0]), encoding="utf-8-sig", newline="") as stream:
            def records():
                stream.seek(0)
                header = next(csv.reader(stream, strict=True, skipinitialspace=True))
                keys = [k.strip() for k in header]
                rows = csv.reader(stream, strict=True)
                if len(keys) != len(mapping) or any(mapping.get(k) != f"column_{i+1}" for i,k in enumerate(keys)):
                    raise invalid
                for row in rows:
                    if not row:
                        continue
                    if len(row) != len(keys) or any("\0" in val for val in row):
                        raise invalid
                    yield row

            kinds = [None] * len(mapping)
            count = 0
            for row in records():
                count += 1
                if count > 100000:
                    raise invalid
                for i, value in enumerate(row):
                    if value and kinds[i] != "text":
                        kind = cell_type(value)
                        kinds[i] = kind if kinds[i] in (None, kind) else "text"
            if count == 0:
                raise invalid
            target = sql.Identifier("intake_stage", "snapshot_" + key.hex)
            columns = sql.SQL(", ").join(sql.SQL("{} {}").format(sql.Identifier(f"column_{i+1}"),
                                          sql.SQL(kind or "text")) for i,kind in enumerate(kinds))
            with warehouse.transaction(), warehouse.cursor() as dst:
                dst.execute("SET LOCAL statement_timeout='35s'")
                dst.execute(sql.SQL("CREATE TABLE {} ({})").format(target, columns))
                with dst.copy(sql.SQL("COPY {} FROM STDIN").format(target)) as out:
                    for row in records():
                        out.write_row([v or None for v in row])
                if dst.rowcount != count:
                    raise invalid
                dst.execute(sql.SQL("GRANT SELECT ON {} TO warehouse_reader").format(target))
                dst.execute("INSERT INTO intake_stage.receipt VALUES (%s,%s)", (key, count))
                if check_access(platform, job_id) != profile:
                    raise invalid
            return count
    except (csv.Error, UnicodeError, StopIteration, RuntimeError):
        raise invalid from None


def snapshot(platform, warehouse, job_id, table, mapping, key):
    profile = check_access(platform, job_id)
    if profile["id"] == "csv-upload":
        return upload_snapshot(platform, warehouse, job_id, mapping, key, profile)
    spec = profile["tables"].get(table)
    if not spec or not isinstance(mapping, dict) or not mapping or any(
            field not in spec["columns"] or not isinstance(name, str)
            or not re.fullmatch("[a-z][a-z0-9_]{0,47}", name) or name in RESERVED
            for field, name in mapping.items()) or len(set(mapping.values())) != len(mapping):
        raise InputRejected("INVALID_MAPPING", "Invalid source or target columns")
    password = os.environ.get(profile["passwordEnv"])
    if not password or not password.strip():
        raise InputRejected("CONNECTION_FAILED", "No source credentials configured")
    relation = sql.Identifier(profile["schema"], table)
    fields = sql.SQL(", ").join(sql.Identifier(k) for k in mapping)
    columns = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(target), sql.SQL(spec["columns"][field]))
        for field, target in mapping.items())
    target = sql.Identifier("intake_stage", "snapshot_" + key.hex)
    tls = ({"sslmode": "verify-full", "sslrootcert": "/etc/platform/source-ca.crt"}
           if os.getenv("PLATFORM_LIVE") == "1" else {})
    with psycopg.connect(host=profile["host"], port=profile["port"], dbname=profile["database"],
                          user=profile["user"], password=password, connect_timeout=5,
                          **tls,
                          options="-c default_transaction_read_only=on -c statement_timeout=30000 "
                                  "-c timezone=UTC -c datestyle=ISO", client_encoding="UTF8") as source:
        with warehouse.transaction(), source.cursor() as src, warehouse.cursor() as dst:
            # Hold the table's read lock across validation and COPY to exclude concurrent DDL.
            allowed = sql.SQL(", ").join(sql.Identifier(k) for k in spec["columns"])
            src.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(allowed, relation))
            actual = {col.name: col.type_code for col in src.description}
            expected = {col: psycopg.postgres.types[kind].oid for col, kind in spec["columns"].items()}
            if actual != expected:
                raise InputRejected("PROFILE_CHANGED", "Source columns changed")
            dst.execute("SET LOCAL statement_timeout='35s'")
            dst.execute("SET LOCAL datestyle='ISO'")
            dst.execute(sql.SQL("CREATE TABLE {} ({})").format(target, columns))
            query = sql.SQL("COPY (SELECT {} FROM {}) TO STDOUT").format(fields, relation)
            with src.copy(query) as incoming, dst.copy(sql.SQL("COPY {} FROM STDIN").format(target)) as outgoing:
                for block in incoming:
                    outgoing.write(block)
            if src.rowcount < 0 or dst.rowcount != src.rowcount:
                raise InputRejected("COPY_FAILED", "Row count mismatch")
            dst.execute(sql.SQL("GRANT SELECT ON {} TO warehouse_reader").format(target))
            dst.execute("INSERT INTO intake_stage.receipt VALUES (%s,%s)", (key, src.rowcount))
            # A pause, revocation or configuration change during streaming rolls back both writes.
            if profile_hash(check_access(platform, job_id)) != profile_hash(profile):
                raise InputRejected("PROFILE_CHANGED", "Connection changed")
            return src.rowcount


def dispatch(platform):
    # Commit due jobs independently of any failed or interrupted COPY.
    with platform.transaction():
        platform.execute("SELECT enqueue_intake_plans()")
    with platform.transaction():
        job = platform.execute("""
            SELECT d.id, d.source_table, d.mapping, d.request_key
            FROM intake_dispatch d JOIN intake_job j ON j.id=d.id
            WHERE j.status='QUEUED' ORDER BY j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        """).fetchone()
        if not job:
            return False
        job_id, table, mapping, key = job
        rows, error = None, None
        with connect_warehouse() as warehouse:
            receipt = warehouse.execute("SELECT row_count FROM intake_stage.receipt WHERE request_key=%s",
                                        (key,)).fetchone()
            if receipt:
                rows = receipt[0]
            else:
                try:
                    rows = snapshot(platform, warehouse, job_id, table, mapping, key)
                except InputRejected as rejected:
                    error = rejected.code
                except (psycopg.errors.UndefinedColumn, psycopg.errors.UndefinedTable,
                        psycopg.errors.InvalidSchemaName):
                    error = "PROFILE_CHANGED"
                except psycopg.OperationalError:
                    # If the commit response was lost, reconcile the receipt on a new connection.
                    with connect_warehouse() as check:
                        saved = check.execute("SELECT row_count FROM intake_stage.receipt WHERE request_key=%s",
                                              (key,)).fetchone()
                        if saved:
                            rows = saved[0]
                        else:
                            error = "CONNECTION_FAILED"
                except psycopg.Error:
                    error = "COPY_FAILED"
        platform.execute("""
            UPDATE intake_job SET status=%s, row_count=%s, error_code=%s, finished_at=clock_timestamp()
            WHERE id=%s
        """, ("FAILED" if error else "SUCCEEDED", rows, error, job_id))
        return True
