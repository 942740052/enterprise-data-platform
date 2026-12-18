"""Identical ordered fingerprints for publication and historical release validation."""

from hashlib import sha256
import json

from psycopg import sql

from snapshot_errors import InputRejected


def release_digest(warehouse, coverage, select_events):
    fingerprint = sha256(json.dumps(coverage, default=str).encode())
    with warehouse.cursor(name="release_fingerprint") as events:
        events.execute(select_events + sql.SQL(" ORDER BY metric_key, event_key"))
        for event in events:
            if not coverage[0] <= event[2] <= coverage[1]:
                raise InputRejected("SOURCE_COVERAGE_INVALID", "A modeled event falls outside source coverage")
            fingerprint.update(json.dumps(event, default=str).encode() + b"\n")
    return fingerprint.hexdigest()


def verify_stored_release(warehouse, release_id, expected):
    coverage = warehouse.execute("""
        SELECT covered_from, covered_to, data_as_of FROM metrics_pub.release WHERE id = %s
    """, (release_id,)).fetchone()
    events = sql.SQL("""
        SELECT metric_key, event_key, biz_date, scope_key, amount_minor, entity_key
        FROM metrics_pub.metric_event WHERE release_id = {}
    """).format(sql.Literal(release_id))
    if not coverage or release_digest(warehouse, coverage, events) != expected:
        raise InputRejected("INTEGRITY_FAILED", "Stored release does not match the published digest")
