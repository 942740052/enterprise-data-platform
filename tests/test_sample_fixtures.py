import csv
from datetime import datetime
import json
from pathlib import Path
import unittest


DOMAINS = Path(__file__).resolve().parents[1] / "domains"


def load_csv(domain, file_name):
    with (DOMAINS / domain / file_name).open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def expected(domain):
    return json.loads((DOMAINS / domain / "expected.json").read_text(encoding="utf-8"))


class SampleFixtureTest(unittest.TestCase):
    def test_connector_fixtures_follow_source_specs(self):
        for domain in ("retail", "techops"):
            with self.subTest(domain=domain):
                spec = json.loads((DOMAINS / domain / "source.json").read_text(encoding="utf-8"))
                for dataset in spec["datasets"]:
                    rows = load_csv(domain, dataset["fixture"])
                    self.assertTrue(rows)
                    keys = set()
                    for row in rows:
                        self.assertEqual(set(row), set(dataset["columns"]))
                        key = tuple(row[column] for column in dataset["primaryKey"])
                        self.assertTrue(all(key))
                        self.assertNotIn(key, keys)
                        keys.add(key)

    def test_retail_totals(self):
        payments = load_csv("retail", "payments.csv")
        refunds = load_csv("retail", "refunds.csv")
        self.assertTrue(all(row["currency"] == "CNY" for row in payments + refunds))
        for scenario, store in (("retailA", "A"), ("headquarters", None)):
            selected = [
                row
                for row in payments
                if row["status"] == "succeeded" and (store is None or row["store_id"] == store)
            ]
            payment_ids = {row["payment_id"] for row in selected}
            paid = sum(int(row["amount_minor"]) for row in selected)
            refunded = sum(
                int(row["amount_minor"])
                for row in refunds
                if row["status"] == "succeeded" and row["payment_id"] in payment_ids
            )
            self.assertEqual(
                {
                    "paidAmountMinor": paid,
                    "refundAmountMinor": refunded,
                    "netAmountMinor": paid - refunded,
                    "paidOrderCount": len({row["order_id"] for row in selected}),
                },
                expected("retail")[scenario],
            )

    def test_techops_totals(self):
        tickets = load_csv("techops", "tickets.csv")
        for scenario, team in (("teamX", "X"), ("allTeams", None)):
            selected = [row for row in tickets if team is None or row["team_id"] == team]
            minutes = [
                (
                    datetime.fromisoformat(row["resolved_at"])
                    - datetime.fromisoformat(row["created_at"])
                ).total_seconds() / 60
                for row in selected
                if row["status"] == "resolved"
            ]
            self.assertEqual(
                {
                    "created": len(selected),
                    "resolved": len(minutes),
                    "avgResolutionMinutes": sum(minutes) / len(minutes),
                },
                expected("techops")[scenario],
            )


if __name__ == "__main__":
    unittest.main()
