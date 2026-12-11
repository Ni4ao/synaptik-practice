"""Агрегаты по регистрации, пробному периоду и оплате. Python 3.9+."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median


def rows(db, table):
    with (db / "db_structure" / f"{table}.csv").open(encoding="utf-8-sig") as schema:
        fields = schema.readline().strip().split(";")
    with (db / f"{table}.csv").open(encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source, fieldnames=fields, delimiter=";")


def analyze(db):
    history = defaultdict(list)
    statuses = Counter()
    seen = set()
    for row in rows(db, "orders"):
        assert row["id"] not in seen, "Повтор id заказа"
        seen.add(row["id"])
        created = datetime.fromisoformat(row["created_at"])
        statuses[row["status"]] += 1
        history[row["user_id"]].append((created, row["status"], row["trial"]))
    cutoff = max(event[0] for events in history.values() for event in events)
    start = min(event[0] for events in history.values() for event in events)
    routes = Counter()
    ages = []
    excluded_age = 0
    failed = recovered = matched = 0
    for user in rows(db, "users"):
        events = history.pop(user["id"], [])
        if not events or user["role"] != "client":
            continue
        matched += 1
        paid = [t for t, status, trial in events if status == "paid" and trial == "f"]
        trials = [t for t, status, trial in events if status == "paid" and trial == "t"]
        marker_day = (datetime.fromisoformat(user["trial_used_at"]).date()
                      if user["trial_used_at"] else None)
        if paid:
            first = min(paid)
            if (trials and min(trials) < first) or (marker_day and marker_day < first.date()):
                routes["prior_trial"] += 1
            elif first in trials or marker_day == first.date():
                routes["ambiguous_order"] += 1
            else:
                routes["no_prior_trial_record"] += 1
            age = (first - datetime.fromisoformat(user["created_at"])).total_seconds() / 3600
            if age >= 0:
                ages.append(age)
            else:
                excluded_age += 1
        failures = [t for t, status, trial in events if status == "failed" and trial == "f"]
        if failures:
            failure = min(failures)
            end = failure + timedelta(days=7)
            if end <= cutoff and not any(t <= failure for t in paid):
                failed += 1
                recovered += any(failure < t <= end for t in paid)
    assert sum(routes.values()) == len(ages) + excluded_age
    return dict(order_statuses=statuses, order_created_range=[start.isoformat(), cutoff.isoformat()],
                clients_with_orders=matched, unmatched_account_ids=len(history), buyers=sum(routes.values()),
                routes=routes, valid_registration_intervals=len(ages), negative_intervals=excluded_age,
                median_hours=round(median(ages), 2), within_24h=sum(v <= 24 for v in ages),
                after_7d=sum(v > 168 for v in ages), eligible_first_failures=failed, recovered_7d=recovered)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="Каталог с CSV и папкой db_structure")
    print(json.dumps(analyze(parser.parse_args().db), ensure_ascii=False, indent=2, sort_keys=True))
