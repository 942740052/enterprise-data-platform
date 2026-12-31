"""Consistent PostgreSQL bootstrap and ordered changes for single-key tables."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql

from snapshot_errors import InputRejected


def identifiers(names):
    return sql.SQL(", ").join(map(sql.Identifier, names))


def export(source, query, path):
    with source.cursor() as cursor, path.open("wb") as file:
        with cursor.copy(sql.SQL("COPY ({}) TO STDOUT").format(query)) as rows:
            for block in rows:
                file.write(block)
        return cursor.rowcount


def load(warehouse, path, relation, columns, expected):
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(relation, identifiers(columns))
    with path.open("rb") as file, warehouse.cursor() as cursor:
        with cursor.copy(statement) as target:
            while block := file.read(1024 * 1024):
                target.write(block)
        if cursor.rowcount != expected:
            raise InputRejected("SOURCE_FILE_ROW_COUNT", "PostgreSQL COPY row count mismatch")


def collect(source, directory, config, tables, previous):
    source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    schema = config["schema"]
    coverage = source.execute(sql.SQL(
        "SELECT covered_from, covered_to, data_as_of FROM {}"
    ).format(sql.Identifier(schema, config["coverage"]))).fetchone()
    if coverage is None:
        raise InputRejected("SOURCE_COVERAGE_INVALID", "Missing source coverage")

    epoch = lower = upper = None
    if config.get("incremental") == "ordered_change_feed":
        head = source.execute(sql.SQL("SELECT source_epoch, revision FROM {}").format(
            sql.Identifier(schema, config["head"]))).fetchone()
        if not head or (previous and (head[0] != previous[0] or head[1] < previous[1])):
            raise InputRejected("SOURCE_CURSOR_INVALID", "Missing, replaced or rewound feed head")
        epoch, upper = head
        if previous:
            lower = previous[1]
    parts = {}
    if lower is None:
        for name, columns in tables.items():
            query = sql.SQL("SELECT {} FROM {} ORDER BY {}").format(
                identifiers(columns), sql.Identifier(schema, name), sql.Identifier(columns[0]))
            parts[name] = export(source, query, directory / name)
    else:
        query = sql.SQL("""
            SELECT revision, table_name, row_key, payload FROM {}
            WHERE revision > {} AND revision <= {} ORDER BY revision
        """).format(sql.Identifier(schema, config["changes"]), sql.Literal(lower), sql.Literal(upper))
        parts["changes"] = export(source, query, directory / "changes")
        if parts["changes"] != upper - lower:
            raise InputRejected("SOURCE_FEED_GAP", "Missing revisions in the change window")
    return coverage, epoch, lower, upper, parts


def merge_changes(warehouse, path, schema, tables, batch):
    if not batch.rows:
        return
    warehouse.execute("""
        CREATE TEMP TABLE incoming_changes (
            revision bigint PRIMARY KEY, table_name text NOT NULL, row_key text NOT NULL, payload jsonb
        ) ON COMMIT DROP
    """)
    load(warehouse, path, sql.Identifier("incoming_changes"),
         ("revision", "table_name", "row_key", "payload"), batch.rows)
    if warehouse.execute("""
        SELECT 1 FROM incoming_changes
        WHERE revision <= %s OR revision > %s OR NOT table_name = ANY(%s) LIMIT 1
        """, (batch.lower, batch.upper, list(tables))).fetchone():
        raise InputRejected("SOURCE_SCHEMA_INVALID", "Unrecognized change event")

    for name, columns in tables.items():
        key = columns[0]
        if warehouse.execute("""
            SELECT 1 FROM incoming_changes WHERE table_name = %s AND payload IS NOT NULL AND (
                payload ->> %s::text IS DISTINCT FROM row_key OR NOT payload ?& %s::text[]
                OR payload - %s::text[] <> '{}'::jsonb
            ) LIMIT 1
            """, (name, key, list(columns), list(columns))).fetchone():
            raise InputRejected("SOURCE_SCHEMA_INVALID", "Change key or columns do not match the contract")
        target = sql.Identifier(schema, name)
        # Only the final state of a key at the captured upper bound belongs in ODS.
        latest = sql.SQL("""
            WITH latest AS (
                SELECT DISTINCT ON (row_key) row_key, payload FROM incoming_changes
                WHERE table_name = {} ORDER BY row_key, revision DESC
            )
        """).format(sql.Literal(name))
        warehouse.execute(latest + sql.SQL("""
            DELETE FROM {} AS target USING latest WHERE target.{} = latest.row_key AND latest.payload IS NULL
        """).format(target, sql.Identifier(key)))
        updates = sql.SQL(", ").join(sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(column))
                                     for column in columns[1:])
        warehouse.execute(latest + sql.SQL("""
            INSERT INTO {table} ({columns})
            SELECT {columns} FROM latest CROSS JOIN LATERAL
                jsonb_populate_record(NULL::{table}, latest.payload) AS projected
            WHERE latest.payload IS NOT NULL
            ON CONFLICT ({key}) DO UPDATE SET {updates}
        """).format(table=target, columns=identifiers(columns), key=sql.Identifier(key), updates=updates))
    warehouse.execute("DROP TABLE pg_temp.incoming_changes")


def contract_tables():
    contract = json.loads(Path("projects/retail/source.json").read_text(encoding="utf-8"))
    tables = {}
    for table in contract["datasets"]:
        key, = table["primaryKey"]
        tables[table["id"]] = (key, *(column for column in table["columns"] if column != key))
    return contract["ingestion"], tables


def ods_tables():
    config, tables = contract_tables()
    return config["targetSchema"], tuple(tables)


def replay(warehouse, batch, paths, counts):
    _, tables = contract_tables()
    apply_batch(warehouse, "pg_temp", tables, batch, paths, counts)


def apply_batch(warehouse, schema, tables, batch, paths, counts):
    if batch.mode == "snapshot" and paths.keys() == tables.keys():
        for name, columns in tables.items():
            target = sql.Identifier(schema, name)
            warehouse.execute(sql.SQL("TRUNCATE {}").format(target))
            load(warehouse, paths[name], target, columns, counts[name])
    elif batch.mode == "incremental" and paths.keys() == {"changes"}:
        merge_changes(warehouse, paths["changes"], schema, tables, batch)
    else:
        raise InputRejected("SOURCE_SCHEMA_INVALID", "Unexpected PostgreSQL batch contents")


def extract(warehouse, archive, previous):
    config, tables = contract_tables()
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        with psycopg.connect(
            host=os.environ["SOURCE_HOST"], port=int(os.getenv("SOURCE_PORT", "5432")),
            dbname=os.getenv("SOURCE_DATABASE", "retail_source"), user=os.getenv("SOURCE_USER", "retail_reader"),
            sslmode="verify-full" if os.getenv("PLATFORM_LIVE") == "1" else os.getenv("SOURCE_SSLMODE", "prefer"),
            sslrootcert="/etc/platform/source-ca.crt" if os.getenv("PLATFORM_LIVE") == "1" else None,
            password=os.environ["RETAIL_SOURCE_PASSWORD"], connect_timeout=10,
            options="-c statement_timeout=60000 -c timezone=UTC",
        ) as source:
            coverage, epoch, lower, upper, parts = collect(source, directory, config, tables, previous)
        paths = {name: directory / name for name in parts}
        for name, rows in parts.items():
            with paths[name].open("rb") as file:
                archive.add(name, file, rows)
        mode = "snapshot" if lower is None else "incremental"
        batch = archive.seal(coverage, mode, epoch=epoch, lower=lower, upper=upper)
        apply_batch(warehouse, config["targetSchema"], tables, batch, paths, parts)
        return batch
