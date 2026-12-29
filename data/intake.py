"""Single-table snapshots isolated from the managed ODS and publication path."""
import json
import os
from pathlib import Path
import re

import psycopg
from psycopg import sql

from publish_snapshot import connect_warehouse


def snapshot(warehouse, table, mapping, key):
    contracts = json.loads(Path("projects/retail/source.json").read_text())["datasets"]
    spec = next(s for s in contracts if s["id"] == table)
    types = {"string": "text", "integer": "bigint", "timestamp_with_offset": "timestamptz"}
    if not mapping or len(set(mapping.values())) != len(mapping) or any(
            not re.fullmatch("[a-z][a-z0-9_]{0,47}", name) for name in mapping.values()):
        raise ValueError("Invalid mapping")
    fields = sql.SQL(", ").join(sql.Identifier(k) for k in mapping)
    columns = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(target), sql.SQL(types[spec["columns"][field]]))
        for field, target in mapping.items())
    target = sql.Identifier("intake_stage", "snapshot_" + key.hex)
    with psycopg.connect(host=os.environ["SOURCE_HOST"], dbname="retail_source", user="retail_reader",
                          password=os.environ["RETAIL_SOURCE_PASSWORD"], connect_timeout=5,
                          options="-c default_transaction_read_only=on -c statement_timeout=30000") as source:
        with warehouse.transaction(), source.cursor() as src, warehouse.cursor() as dst:
            dst.execute("SET LOCAL statement_timeout='35s'")
            dst.execute(sql.SQL("CREATE TABLE {} ({})").format(target, columns))
            query = sql.SQL("COPY (SELECT {} FROM {}) TO STDOUT").format(fields, sql.Identifier("trade", table))
            with src.copy(query) as incoming, dst.copy(sql.SQL("COPY {} FROM STDIN").format(target)) as outgoing:
                for block in incoming:
                    outgoing.write(block)
            if src.rowcount < 0 or dst.rowcount != src.rowcount:
                raise ValueError("Row count mismatch")
            dst.execute("INSERT INTO intake_stage.receipt VALUES (%s,%s)", (key, src.rowcount))
            return src.rowcount


def dispatch(platform):
    with platform.transaction():
        job = platform.execute("""
            SELECT d.id, d.source_table, d.mapping, d.request_key, d.enabled, d.authorized
            FROM intake_dispatch d JOIN intake_job j ON j.id=d.id
            WHERE j.status='QUEUED' ORDER BY j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        """).fetchone()
        if not job:
            return False
        job_id, table, mapping, key, enabled, authorized = job
        rows, error = None, None
        with connect_warehouse() as warehouse:
            receipt = warehouse.execute("SELECT row_count FROM intake_stage.receipt WHERE request_key=%s",
                                        (key,)).fetchone()
            if receipt:
                rows = receipt[0]
            elif not enabled or not authorized:
                error = "ACCESS_REVOKED" if not authorized else "DISABLED"
            else:
                try:
                    rows = snapshot(warehouse, table, mapping, key)
                except (ValueError, KeyError, StopIteration):
                    error = "INVALID_MAPPING"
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
