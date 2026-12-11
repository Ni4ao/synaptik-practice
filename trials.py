"""Поиск повторных активаций с общим идентификатором устройства."""
import argparse
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta

from analyze import rows
from pathlib import Path


def calculate(db):
    trials = {}
    for r in rows(db, "orders"):
        if r["trial"] == "t" and r["status"] == "paid":
            t = datetime.fromisoformat(r["created_at"])
            uid = r["user_id"]
            trials[uid] = min(trials.get(uid, t), t)
    clients = {r["id"] for r in rows(db, "users") if r["role"] == "client" and r["id"] in trials}
    devices = {}
    groups = defaultdict(set)
    pattern = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
    for r in rows(db, "devices"):
        key = r["device_identifier"].lower().strip()
        uid = r["user_id"]
        if uid in clients and pattern.fullmatch(key):
            groups[key].add(uid)
            devices[r["id"]] = (key, uid)
    observed = defaultdict(set)
    for r in rows(db, "sessions"):
        pair = devices.get(r["device_id"])
        if pair and pair[1] == r["user_id"]:
            key, uid = pair
            delta = datetime.fromisoformat(r["created_at"]).date() - trials[uid].date()
            if abs(delta.days) <= 3:
                observed[key].add(uid)
    result = {"trial_accounts": len(clients)}
    for label, grouped in (("linked", groups), ("session_supported", observed)):
        shared = [g for g in grouped.values() if len(g) >= 2]
        sequential = []
        for g in shared:
            dates = sorted(trials[u] for u in g)
            if any(timedelta(days=3) <= b - a <= timedelta(days=7)
                   for a, b in zip(dates, dates[1:])):
                sequential.append(g)
        result[label] = dict(accounts=len(set().union(*grouped.values())),
                             identifiers=len(grouped), shared_identifiers=len(shared),
                             shared_accounts=len(set().union(*shared)),
                             sequential_identifiers=len(sequential))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    print(json.dumps(calculate(parser.parse_args().db), indent=2))
