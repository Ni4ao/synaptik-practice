"""Переход от наблюдаемого бесплатного подключения к первой обычной покупке."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import median

from analyze import rows


def summarize_free_usage(observed, purchase):
    hours = [(purchase[uid] - first).total_seconds() / 3600 for uid, (first, _) in observed.items()]
    return {
        "buyers": len(hours),
        "median_elapsed_hours": round(median(hours), 2) if hours else None,
        "within_24_hours": sum(h <= 24 for h in hours),
        "over_7_days": sum(h > 168 for h in hours),
        "median_distinct_active_dates": median(len(days) for _, days in observed.values()) if hours else None,
    }


def calculate(db):
    purchase, trials = {}, {}
    for r in rows(db, "orders"):
        if r["status"] != "paid" or r["trial"] not in ("t", "f"):
            continue
        times = trials if r["trial"] == "t" else purchase
        uid = r["user_id"]
        stamp = datetime.fromisoformat(r["created_at"])
        times[uid] = min(stamp, times.get(uid, stamp))

    routes = {}
    registration = {}
    for r in rows(db, "users"):
        uid = r["id"]
        if uid not in purchase or r["role"] != "client":
            continue
        first = purchase[uid]
        marker = datetime.fromisoformat(r["trial_used_at"]).date() if r["trial_used_at"] else None
        trial = trials.get(uid)
        if (trial and trial < first) or (marker and marker < first.date()):
            route = "prior_trial"
        elif trial == first or marker == first.date():
            route = "ambiguous_order"
        else:
            route = "no_prior_record"
        routes[uid] = route
        registration[uid] = datetime.fromisoformat(r["created_at"])

    # Округление до даты исключает пограничные дни с неопределённым часовым поясом.
    intervals = defaultdict(list)
    paid_products = {r["id"] for r in rows(db, "product") if float(r["amount"]) > 0}
    for r in rows(db, "subscribe"):
        if r["user_id"] in routes and r["product_id"] in paid_products:
            ends = [v[:10] for v in (r["disabled_at"], r["expired_time"]) if v]
            intervals[r["user_id"]].append((r["created_at"][:10], min(ends, default="9999-12-31")))

    observed = {}
    log_days = set()
    files = sorted(db.glob("user_connection_logs_*.csv"))
    if not files:
        raise ValueError("Отсутствуют журналы подключений")
    for path in files:
        with path.open(encoding="utf-8-sig", newline="") as src:
            reader = csv.reader(src, delimiter=";")
            assert next(reader) == ["id", "user_id", "node_id", "subscribe_id", "created_at"]
            for _, uid, _, sub, stamp in reader:
                day = stamp[:10]
                log_days.add(day)
                if sub or uid not in routes:
                    continue
                t = datetime.fromisoformat(stamp)
                if not registration[uid] <= t < purchase[uid]:
                    continue
                if any(start <= day <= end for start, end in intervals[uid]):
                    continue
                first, days = observed.setdefault(uid, (t, set()))
                days.add(day)
                if t < first:
                    observed[uid] = (t, days)
    by_route = {route: summarize_free_usage({u: v for u, v in observed.items() if routes[u] == route}, purchase)
                for route in sorted(set(routes.values()))}
    assert sum(group["buyers"] for group in by_route.values()) == len(observed)
    return dict(buyers=len(routes), purchase_routes=Counter(routes.values()),
                negative_registration_intervals=sum(registration[u] > purchase[u] for u in routes),
                log_files=len(files), log_first_day=min(log_days), log_last_day=max(log_days),
                log_distinct_dates=len(log_days), observed_free=summarize_free_usage(observed, purchase),
                observed_free_by_route=by_route, without_eligible_free_event=len(routes)-len(observed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    print(json.dumps(calculate(parser.parse_args().db), indent=2, sort_keys=True))
