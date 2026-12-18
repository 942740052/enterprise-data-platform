"""Verify release freshness and the compiled reconciliation SQL on the Compose stack."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from publish_snapshot import DATASETS, connect_warehouse


class QualityIntegrationTest(unittest.TestCase):
    def test_freshness_boundary_and_pending_retry(self):
        with connect_warehouse() as warehouse, warehouse.transaction(force_rollback=True):
            def activate(minutes):
                warehouse.execute("""
                    WITH candidate AS (
                        INSERT INTO metrics_pub.release
                            (workspace_slug, dataset_slug, digest, covered_from, covered_to, data_as_of)
                        VALUES ('health_probe', 'daily', %s, current_date, current_date,
                                CURRENT_TIMESTAMP - make_interval(mins => %s))
                        RETURNING workspace_slug, dataset_slug, id
                    )
                    INSERT INTO metrics_pub.active_release
                    SELECT * FROM candidate
                    ON CONFLICT (workspace_slug, dataset_slug) DO UPDATE SET release_id = EXCLUDED.release_id
                """, (str(minutes), minutes))

            def reason():
                return warehouse.execute("""
                    SELECT stale_reason FROM metrics_pub.release_health
                    WHERE workspace_slug = 'health_probe' AND dataset_slug = 'daily'
                """).fetchone()[0]

            activate(91)
            self.assertEqual(reason(), "SOURCE_LAG")
            activate(90)
            self.assertIsNone(reason())
            warehouse.execute("""
                INSERT INTO metrics_pub.pipeline_run
                    (workspace_slug, dataset_slug, attempt, status, phase, finished_at)
                VALUES ('health_probe', 'daily', 1, 'FAILED', 'build', CURRENT_TIMESTAMP),
                       ('health_probe', 'daily', 2, 'RUNNING', 'extract', NULL)
            """)
            self.assertEqual(reason(), "REFRESH_FAILED")
            warehouse.execute("""
                UPDATE metrics_pub.pipeline_run
                SET status = 'SUCCEEDED', finished_at = CURRENT_TIMESTAMP, phase = 'publish',
                    release_id = (SELECT release_id FROM metrics_pub.active_release WHERE workspace_slug = 'health_probe')
                WHERE workspace_slug = 'health_probe' AND status = 'RUNNING'
            """)
            self.assertIsNone(reason())

    def test_model_drift_is_detected(self):
        cases = [
            ("retail", "reconcile_trade_events", """
                UPDATE retail_build_trade.trade_metric_events SET amount_minor = amount_minor + 1
                WHERE metric_key = 'paid_amount@1' AND event_key = 'P1'
            """, ("A", "2026-11-01")),
            ("techops", "reconcile_ticket_events", """
                DELETE FROM techops_build_service_desk.ticket_metric_events
                WHERE metric_key = 'avg_resolution_minutes@1' AND event_key = 'T2'
            """, ("X", "2026-11-02")),
        ]
        for name, rule, inject, expected in cases:
            with self.subTest(name=name), TemporaryDirectory() as output:
                subprocess.run(
                    ["dbt", "compile", "--quiet", "--project-dir", f"projects/{name}", "--profiles-dir", ".",
                     "--target-path", output, "--select", rule],
                    check=True, timeout=120, env={**os.environ, "DBT_TARGET_SCHEMA": DATASETS[name].schema},
                )
                compiled, = Path(output).glob(f"compiled/*/tests/{rule}.sql")
                statement = compiled.read_text(encoding="utf-8")
                with connect_warehouse() as warehouse, warehouse.transaction(force_rollback=True):
                    self.assertEqual(warehouse.execute(statement).fetchall(), [])
                    self.assertEqual(warehouse.execute(inject).rowcount, 1)
                    self.assertEqual([(scope, day.isoformat()) for scope, day in warehouse.execute(statement)],
                                     [expected])


if __name__ == "__main__":
    unittest.main(verbosity=2)
