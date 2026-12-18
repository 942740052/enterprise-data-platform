"""Persist operator-safe dbt test evidence and require a complete passing build."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from snapshot_errors import InputRejected


def project_digest(project):
    digest = sha256()
    for path in sorted(project.rglob("*")):
        relative = path.relative_to(project)
        if relative.parts[0] in ("target", "logs") or not path.is_file():
            continue
        digest.update(relative.as_posix().encode() + b"\0" + sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def assess(rules, project_name, model, results):
    if not rules:
        raise InputRejected("QUALITY_EVIDENCE_INVALID", "No required quality rules configured")
    observed = Counter(item["unique_id"] for item in results)
    by_id = {item["unique_id"]: item for item in results}
    expected = {f"test.{project_name}.{code}" for code in rules}
    actual = {uid for uid in by_id if uid.startswith("test.")}
    checks = []
    for code, rule in rules.items():
        uid = f"test.{project_name}.{code}"
        result = by_id.get(uid, {})
        outcome = {"pass": "PASS", "fail": "FAIL", "skipped": "SKIPPED"}.get(result.get("status"), "ERROR")
        count = result.get("failures")
        if observed[uid] != 1 or (outcome in ("PASS", "FAIL") and
                (type(count) is not int or count < 0 or (outcome == "PASS" and count != 0))):
            outcome = "ERROR"
        checks.append((code, rule["name"], rule["guidance"], outcome,
                       count if outcome in ("PASS", "FAIL") else None))
    outcomes = {row[3] for row in checks}
    model_id = f"model.{project_name}.{model}"
    if actual != expected or "ERROR" in outcomes:
        failure = "QUALITY_EVIDENCE_INVALID"
    elif "FAIL" in outcomes:
        failure = "DBT_TEST_FAILED"
    elif observed[model_id] != 1 or by_id[model_id].get("status") != "success":
        failure = "BUILD_FAILED"
    elif outcomes != {"PASS"}:
        failure = "QUALITY_EVIDENCE_INVALID"
    else:
        failure = None
    return checks, failure


def record(warehouse, run_id, project, model, output, returncode):
    try:
        rules = json.loads((project / "quality.json").read_text(encoding="utf-8"))
        report = json.loads((Path(output) / "run_results.json").read_text(encoding="utf-8"))
        metadata = json.loads((Path(output) / "manifest.json").read_text(encoding="utf-8"))["metadata"]
        if not metadata["invocation_id"] or metadata["invocation_id"] != report["metadata"]["invocation_id"]:
            raise ValueError("Mismatched dbt invocation")
        checks, failure = assess(rules, metadata["project_name"], model, report["results"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise InputRejected("BUILD_FAILED" if returncode else "QUALITY_EVIDENCE_INVALID",
                            "Missing or invalid dbt evidence") from None

    # Failed checks remain available even though no release transaction will run.
    with warehouse.transaction(), warehouse.cursor() as cursor:
        digest = project_digest(project)
        cursor.execute("""
            INSERT INTO metrics_pub.quality_contract (project_digest, required_rules)
            VALUES (%s, %s) ON CONFLICT (project_digest) DO NOTHING
        """, (digest, sorted(rules)))
        cursor.execute("UPDATE metrics_pub.pipeline_run SET project_digest = %s WHERE id = %s",
                       (digest, run_id))
        cursor.executemany("""
            INSERT INTO metrics_pub.quality_result (run_id, rule_code, rule_name, guidance, outcome, failures)
            VALUES (%s, %s, %s, %s, %s, %s)
        """, [(run_id, *row) for row in checks])
    if failure or returncode:
        raise InputRejected(failure or "BUILD_FAILED", "Build or required quality checks did not pass")
