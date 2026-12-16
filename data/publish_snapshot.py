"""Extract and publish the retail demonstration snapshot."""

from hashlib import sha256
import json
import os
import subprocess

import psycopg
from psycopg import sql


WORKSPACE = "retail"
DATASET = "trade_day"
MODEL = sql.Identifier("retail_build_trade", "trade_metric_events")
TABLES = {
    "payments": ("payment_id", "order_id", "store_id", "currency", "status", "event_at", "amount_minor"),
    "refunds": ("refund_id", "payment_id", "currency", "status", "succeeded_at", "delivered_at", "amount_minor"),
}


def extract(source, warehouse):
    with source.transaction(), warehouse.transaction():
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        coverage = source.execute(
            "SELECT covered_from, covered_to, data_as_of FROM trade.snapshot_coverage"
        ).fetchone()
        if coverage is None:
            raise ValueError("The source must declare snapshot coverage before publication")

        for table, columns in TABLES.items():
            column_list = sql.SQL(", ").join(map(sql.Identifier, columns))
            incoming = sql.Identifier("trade", table)
            outgoing = sql.Identifier("retail_ods_trade", table)
            warehouse.execute(sql.SQL("TRUNCATE {}").format(outgoing))
            read = sql.SQL("COPY {} ({}) TO STDOUT").format(incoming, column_list)
            write = sql.SQL("COPY {} ({}) FROM STDIN").format(outgoing, column_list)
            with source.cursor().copy(read) as rows, warehouse.cursor().copy(write) as target:
                for block in rows:
                    target.write(block)

    return coverage


def publish(warehouse, coverage):
    covered_from, covered_to, data_as_of = coverage
    fingerprint = sha256(json.dumps(coverage, default=str).encode())
    select_events = sql.SQL("""
        SELECT metric_key, event_key, biz_date, scope_key, amount_minor, entity_key
        FROM {}
    """).format(MODEL)
    with warehouse.transaction():
        warehouse.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with warehouse.cursor(name="release_fingerprint") as events:
            events.execute(select_events + sql.SQL(" ORDER BY metric_key, event_key"))
            for event in events:
                if not covered_from <= event[2] <= covered_to:
                    raise ValueError(f"Modeled event {event[1]} falls outside source coverage")
                fingerprint.update(json.dumps(event, default=str).encode() + b"\n")

        digest = fingerprint.hexdigest()
        release = warehouse.execute(
            """
            SELECT id FROM metrics_pub.release
            WHERE workspace_slug = %s AND dataset_slug = %s AND digest = %s
            """,
            (WORKSPACE, DATASET, digest),
        ).fetchone()
        if release is None:
            release = warehouse.execute(
                """
                INSERT INTO metrics_pub.release
                    (workspace_slug, dataset_slug, digest, covered_from, covered_to, data_as_of)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (WORKSPACE, DATASET, digest, covered_from, covered_to, data_as_of),
            ).fetchone()
            warehouse.execute(
                sql.SQL("""
                    INSERT INTO metrics_pub.metric_event
                        (release_id, metric_key, event_key, biz_date, scope_key, amount_minor, entity_key)
                    SELECT {}, modeled.* FROM ({}) AS modeled
                """).format(sql.Literal(release[0]), select_events)
            )

        warehouse.execute(
            """
            INSERT INTO metrics_pub.active_release (workspace_slug, dataset_slug, release_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (workspace_slug, dataset_slug) DO UPDATE SET release_id = EXCLUDED.release_id
            """,
            (WORKSPACE, DATASET, release[0]),
        )

    return release[0]


def main():
    with (
        psycopg.connect(
            host=os.environ["SOURCE_HOST"], dbname="retail_source", user="retail_reader",
            password=os.environ["RETAIL_SOURCE_PASSWORD"], connect_timeout=10,
        ) as source,
        psycopg.connect(
            host=os.environ["WAREHOUSE_HOST"], dbname="warehouse", user="warehouse_writer",
            password=os.environ["DBT_ENV_SECRET_WAREHOUSE_PASSWORD"], autocommit=True,
            connect_timeout=10,
        ) as warehouse,
    ):
        warehouse.execute(
            "SELECT pg_advisory_lock(hashtextextended(%s, 0))", (f"{WORKSPACE}/{DATASET}",)
        )
        coverage = extract(source, warehouse)
        print(f"Extracted snapshot covering {coverage[0]} through {coverage[1]}")
        subprocess.run(["dbt", "build", "--project-dir", "dbt", "--profiles-dir", "."], check=True)
        print(f"Published {WORKSPACE}/{DATASET} release {publish(warehouse, coverage)}")


if __name__ == "__main__":
    main()
