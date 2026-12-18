"""Run inside the pipeline container against the disposable demo fixture."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import unittest

import ingest
import ticket_source
from publish_snapshot import connect_warehouse, run
from snapshot_errors import InputRejected


def active_release(warehouse):
    return warehouse.execute(
        """
        SELECT release_id FROM metrics_pub.active_release
        WHERE workspace_slug = 'techops' AND dataset_slug = 'ticket_day'
        """,
    ).fetchone()[0]


class TicketPipelineTest(unittest.TestCase):
    def test_schedule_retry_and_partition_replacement(self):
        slot = datetime.now(timezone.utc)
        with connect_warehouse() as warehouse, closing(ingest.client()) as s3:
            original = active_release(warehouse)
            contents = ticket_source.read_object(s3, ticket_source.MANIFEST, 128 * 1024)
            manifest = json.loads(contents)

            def upload_manifest(body):
                s3.put_object(
                    Bucket=ticket_source.BUCKET, Key=ticket_source.MANIFEST,
                    Body=body, ContentType="application/json",
                )

            def attempts():
                return warehouse.execute(
                    """
                    SELECT status, phase, attempt, release_id FROM metrics_pub.pipeline_run
                    WHERE workspace_slug = 'techops' AND dataset_slug = 'ticket_day' AND scheduled_for = %s
                    ORDER BY attempt
                    """,
                    (slot,),
                ).fetchall()

            try:
                invalid = json.loads(contents)
                invalid["partitions"][0]["rows"] += 1
                upload_manifest(json.dumps(invalid).encode())
                with self.assertRaisesRegex(ValueError, "row count"):
                    run("techops", slot)
                self.assertEqual(active_release(warehouse), original)
                self.assertEqual(attempts(), [("FAILED", "extract", 1, None)])

                upload_manifest(contents)
                run("techops", slot)
                self.assertEqual(len(attempts()), 1, "Retry must respect the delay")
                warehouse.execute(
                    """
                    UPDATE metrics_pub.pipeline_run SET finished_at = clock_timestamp() - interval '2 minutes'
                    WHERE workspace_slug = 'techops' AND dataset_slug = 'ticket_day' AND scheduled_for = %s
                    """,
                    (slot,),
                )

                partition = next(p for p in manifest["partitions"] if p["date"] == "2026-11-01")
                old_csv = ticket_source.read_object(s3, partition["key"], ticket_source.MAX_CSV_BYTES)
                old_time = b"2026-11-02T12:00:00+08:00"
                self.assertIn(old_time, old_csv)
                invalid_csv = old_csv.replace(old_time, b"2026-11-01T08:00:00+08:00")
                bad_digest = sha256(invalid_csv).hexdigest()
                bad_key = f'tickets/{partition["date"]}/{bad_digest}.csv'
                s3.put_object(Bucket=ticket_source.BUCKET, Key=bad_key, Body=invalid_csv, ContentType="text/csv")
                partition.update(key=bad_key, sha256=bad_digest)
                upload_manifest(json.dumps(manifest).encode())
                with self.assertRaises(InputRejected) as blocked:
                    run("techops")
                self.assertEqual(blocked.exception.code, "DBT_TEST_FAILED")
                self.assertEqual(active_release(warehouse), original)
                self.assertEqual(warehouse.execute("""
                    SELECT rule_code, outcome, failures FROM metrics_pub.quality_summary
                    WHERE batch_id = (SELECT max(id) FROM metrics_pub.pipeline_run WHERE workspace_slug = 'techops')
                    ORDER BY rule_code
                """).fetchall(), [
                    ("reconcile_ticket_events", "SKIPPED", None),
                    ("ticket_resolution_order", "FAIL", 1),
                    ("valid_ticket_snapshot", "PASS", 0),
                ])
                revised = old_csv.replace(old_time, b"2026-11-01T12:00:00+08:00")
                digest = sha256(revised).hexdigest()
                key = f'tickets/{partition["date"]}/{digest}.csv'
                s3.put_object(Bucket=ticket_source.BUCKET, Key=key, Body=revised, ContentType="text/csv")
                partition.update(key=key, sha256=digest)
                upload_manifest(json.dumps(manifest).encode())
                run("techops", slot)
                corrected = active_release(warehouse)
                self.assertNotEqual(corrected, original)
                self.assertEqual(attempts(), [
                    ("FAILED", "extract", 1, None),
                    ("SUCCEEDED", "publish", 2, corrected),
                ])
                run("techops", slot)
                self.assertEqual(len(attempts()), 2, "A successful hour must not run again")
                self.assertEqual(
                    warehouse.execute(
                        """
                        SELECT biz_date::text, SUM(amount_minor) FROM metrics_pub.metric_event
                        WHERE release_id = %s AND scope_key = 'X'
                          AND metric_key = 'avg_resolution_minutes@1' GROUP BY biz_date ORDER BY biz_date
                        """,
                        (corrected,),
                    ).fetchall(),
                    [("2026-11-01", 12_600_000)],
                )
            finally:
                upload_manifest(contents)
                run("techops")

            self.assertEqual(active_release(warehouse), original)


if __name__ == "__main__":
    unittest.main()
