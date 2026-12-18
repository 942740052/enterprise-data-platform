"""Rebuild the latest committed ingestion state in private tables without a source connection."""

from contextlib import closing
from datetime import date, datetime
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from psycopg import sql

import ingest
from snapshot_errors import InputRejected


def history(warehouse, dataset):
    # Failed builds or interrupted publications can still have committed ODS changes.
    rows = warehouse.execute("""
        WITH committed AS (
            SELECT id, ingest_digest, mode, input_rows, source_epoch, lower_revision, upper_revision
            FROM metrics_pub.pipeline_run
            JOIN metrics_pub.ingest_batch USING (workspace_slug, dataset_slug, ingest_digest)
            WHERE workspace_slug = %s AND dataset_slug = %s
        )
        SELECT ingest_digest, mode, input_rows, source_epoch, lower_revision, upper_revision
        FROM committed WHERE id >= (SELECT MAX(id) FROM committed WHERE mode <> 'incremental')
        ORDER BY id
    """, (dataset.workspace, dataset.key)).fetchall()
    head = warehouse.execute("""
        SELECT ingest_digest FROM metrics_pub.ingest_head WHERE workspace_slug = %s AND dataset_slug = %s
    """, (dataset.workspace, dataset.key)).fetchone()
    if not rows or head != (rows[-1][0],):
        raise InputRejected("ARCHIVE_INVALID", "Missing baseline or unlinked checkpoint")
    return rows


def restore_batch(s3, prefix, row, directory):
    digest, mode, count, epoch, lower, upper = row
    buffer = BytesIO()
    ingest.download(s3, prefix, "manifests", digest, buffer)
    manifest = json.loads(buffer.getvalue())
    expected = {
        "version": 1, "dataset": prefix, "mode": mode, "epoch": str(epoch) if epoch else None,
        "lower": lower, "upper": upper,
    }
    if any(manifest[key] != value for key, value in expected.items()):
        raise InputRejected("ARCHIVE_INVALID", "Manifest does not match the ingestion record")
    coverage = (date.fromisoformat(manifest["covered_from"]), date.fromisoformat(manifest["covered_to"]),
                datetime.fromisoformat(manifest["data_as_of"]))
    paths, counts = {}, {}
    for index, part in enumerate(manifest["parts"]):
        # Source-supplied object keys never become local paths.
        name = part["name"]
        paths[name] = directory / str(index)
        counts[name] = part["rows"]
        with paths[name].open("wb") as file:
            ingest.download(s3, prefix, "objects", part["sha256"], file)
    if len(paths) != len(manifest["parts"]) or sum(counts.values()) != count:
        raise InputRejected("ARCHIVE_INVALID", "Duplicate object name or inconsistent input row count")
    return ingest.Batch(digest, coverage, mode, count, epoch, lower, upper), paths, counts


def verify(warehouse, dataset):
    prefix = f"{dataset.workspace}/{dataset.key}"
    schema, tables = dataset.source.ods_tables()
    with warehouse.transaction(force_rollback=True), closing(ingest.client()) as s3:
        rows = history(warehouse, dataset)
        for table in tables:
            warehouse.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {} INCLUDING ALL) ON COMMIT DROP").format(
                sql.Identifier(table), sql.Identifier(schema, table)))
        cursor = None
        for row in rows:
            with TemporaryDirectory() as directory:
                batch, paths, counts = restore_batch(s3, prefix, row, Path(directory))
                if batch.mode == "incremental" and cursor != (batch.epoch, batch.lower):
                    raise InputRejected("ARCHIVE_INVALID", "Non-contiguous archive")
                dataset.source.replay(warehouse, batch, paths, counts)
                cursor = batch.epoch, batch.upper
        totals = {}
        for table in tables:
            target, restored = sql.Identifier(schema, table), sql.Identifier("pg_temp", table)
            mismatch = warehouse.execute(sql.SQL("""
                (TABLE {live} EXCEPT ALL TABLE {restored})
                UNION ALL
                (TABLE {restored} EXCEPT ALL TABLE {live})
                LIMIT 1
            """).format(live=target, restored=restored)).fetchone()
            if mismatch is not None:
                raise InputRejected("ARCHIVE_INVALID", f"Restored rows differ for {table}")
            totals[table] = warehouse.execute(sql.SQL("SELECT count(*) FROM {}").format(restored)).fetchone()[0]
    return {"dataset": prefix, "batches": len(rows), "verifiedRows": totals, "upperRevision": cursor[1]}
