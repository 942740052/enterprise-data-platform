"""Local mixed-window query drill. Use a disposable seeded Compose project with no scheduler."""
import json
import os
import subprocess
from uuid import uuid4


def compose(*args):
    return subprocess.run(["docker", "compose", *args], text=True, encoding="utf-8",
                          stdout=subprocess.PIPE, check=True).stdout.strip()


def sql(statement):
    return compose("exec", "-T", "retail-source", "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                   "-U", "retail_seed", "-d", "retail_source", "-c", statement)


def publish():
    compose("run", "--rm", "--no-deps", "pipeline", "run", "retail")


def main():
    project = os.environ.get("COMPOSE_PROJECT_NAME", "")
    if not project.endswith("-acceptance") or "scheduler" in compose("ps", "--services", "--status", "running").split():
        raise SystemExit("Requires a disposable *-acceptance project without a running scheduler")
    if sql("SELECT covered_from, covered_to FROM trade.snapshot_coverage") != "2026-11-01|2026-11-02":
        raise SystemExit("Unexpected initial coverage")
    original = json.loads(compose("run", "--rm", "--no-deps", "retail-report", "--verify"))
    prefix = "load-" + uuid4().hex + "-"
    sql(f"""
        BEGIN;
        UPDATE trade.snapshot_coverage SET covered_from = DATE '2026-08-05';
        INSERT INTO trade.payments (payment_id, order_id, store_id, currency, status, event_at, amount_minor)
        SELECT '{prefix}' || n, '{prefix}' || n, 'A', 'CNY', 'succeeded',
               TIMESTAMPTZ '2026-08-05 10:00:00+08' + (n / 100) * INTERVAL '1 day', 100
        FROM generate_series(0, 8999) AS n;
        COMMIT;
    """)
    try:
        publish()
        print(compose("run", "--rm", "--no-deps", "retail-report", "--benchmark"), flush=True)
    finally:
        sql(f"""
            BEGIN;
            DELETE FROM trade.payments WHERE payment_id LIKE '{prefix}%';
            UPDATE trade.snapshot_coverage SET covered_from = DATE '2026-11-01';
            COMMIT;
        """)
        publish()
        restored = json.loads(compose("run", "--rm", "--no-deps", "retail-report", "--verify"))
        if restored["releaseId"] != original["releaseId"] or restored["rows"] != original["rows"]:
            raise RuntimeError("Initial release was not restored")
        print("Verified original release and daily totals after cleanup")


if __name__ == "__main__":
    main()
