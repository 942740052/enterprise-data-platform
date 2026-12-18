"""Exercise replay, quality blocking and date correction on the seeded Compose stack."""

import subprocess
import unittest


def compose(*arguments, check=True):
    return subprocess.run(
        ["docker", "compose", *arguments],
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def source(sql):
    return compose(
        "exec", "-T", "retail-source", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
        "-U", "retail_seed", "-d", "retail_source", "-c", sql,
    ).stdout.strip()


def warehouse(sql):
    return compose(
        "exec", "-T", "postgres", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
        "-U", "local_admin", "-d", "warehouse", "-c", sql,
    ).stdout.strip()


def release_refunds():
    return warehouse("""
            SELECT active.release_id, event.biz_date, SUM(event.amount_minor)
            FROM metrics_pub.active_release AS active
            JOIN metrics_pub.metric_event AS event ON event.release_id = active.release_id
            WHERE active.workspace_slug = 'retail'
              AND active.dataset_slug = 'trade_day'
              AND metric_key = 'refund_amount@1'
            GROUP BY active.release_id, event.biz_date
            ORDER BY event.biz_date
        """)


def stale_reason():
    return warehouse("""
        SELECT stale_reason FROM metrics_pub.release_health
        WHERE workspace_slug = 'retail' AND dataset_slug = 'trade_day'
    """)


def publish():
    return compose("run", "--rm", "--no-deps", "pipeline", check=False)


class SnapshotPublicationTest(unittest.TestCase):
    def require_publication(self):
        run = publish()
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_replay_quality_failure_and_cross_day_correction(self):
        original = release_refunds()
        self.assertRegex(original, r"^\d+\|2026-11-02\|3000$")
        self.assertEqual(
            "3000|2026-11-02 15:00:00|2026-11-01|2026-11-02|2026-11-03 08:30:00",
            source("""
                SELECT amount_minor, succeeded_at AT TIME ZONE 'Asia/Shanghai', covered_from,
                       covered_to, data_as_of AT TIME ZONE 'Asia/Shanghai'
                FROM trade.refunds CROSS JOIN trade.snapshot_coverage WHERE refund_id = 'R1'
            """),
        )

        self.require_publication()
        self.assertEqual(release_refunds(), original)

        try:
            source("UPDATE trade.refunds SET amount_minor = 900000 WHERE refund_id = 'R1'")
            blocked = publish()
            self.assertNotEqual(blocked.returncode, 0)
            self.assertRegex(blocked.stdout + blocked.stderr, r"FAIL 1 refund_within_payment")
            self.assertEqual(release_refunds(), original)
            self.assertEqual(stale_reason(), "REFRESH_FAILED")
            self.assertEqual(warehouse("""
                SELECT rule_code, outcome, failures FROM metrics_pub.quality_summary
                WHERE batch_id = (SELECT max(id) FROM metrics_pub.pipeline_run WHERE workspace_slug = 'retail')
                ORDER BY rule_code
            """).splitlines(), [
                "reconcile_trade_events|SKIPPED|",
                "refund_payment_link|PASS|0",
                "refund_within_payment|FAIL|1",
                "valid_trade_snapshot|PASS|0",
            ])

            source("""
                BEGIN;
                UPDATE trade.refunds SET amount_minor = 3000, succeeded_at = succeeded_at + interval '1 day'
                WHERE refund_id = 'R1';
                UPDATE trade.snapshot_coverage SET covered_to = covered_to + 1,
                    data_as_of = data_as_of + interval '1 day';
                COMMIT;
            """)
            self.require_publication()
            self.assertNotEqual(stale_reason(), "REFRESH_FAILED")
            corrected = release_refunds()
            self.assertRegex(corrected, r"^\d+\|2026-11-03\|3000$")
            self.assertNotEqual(corrected.split("|")[0], original.split("|")[0])
        finally:
            source("""
                BEGIN;
                UPDATE trade.refunds SET amount_minor = 3000, succeeded_at = '2026-11-02T15:00:00+08:00'
                WHERE refund_id = 'R1';
                UPDATE trade.snapshot_coverage SET covered_to = '2026-11-02',
                    data_as_of = '2026-11-03T08:30:00+08:00';
                COMMIT;
            """)
            self.require_publication()

        self.assertEqual(release_refunds(), original)


if __name__ == "__main__":
    unittest.main()
