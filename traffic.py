"""Сводка снимков счётчика из диагностических архивов без распаковки путей."""
import argparse
import calendar
import json
import math
import re
import shutil
import tempfile
import zipfile
from collections import defaultdict
from pathlib import Path

from analyze import rows

MIB = 1024 ** 2
SNAPSHOT = re.compile(rb"(\d{4}-\d\d-\d\d)T[^\r\n]{0,180}?Traffic info changed:\s*(\d+) bytes limit,\s*(\d+) bytes used")


def calculate(db):
    paid_products = {r["id"] for r in rows(db, "product") if float(r["amount"]) > 0}
    paid = defaultdict(list)
    for r in rows(db, "subscribe"):
        if r["product_id"] in paid_products:
            ends = [v[:10] for v in (r["expired_time"], r["disabled_at"]) if v]
            paid[r["user_id"]].append((r["created_at"][:10], min(ends, default="9999-12-31")))
    daily = {}
    seen = set()
    reports = 0
    reporters = set()
    with zipfile.ZipFile(db / "logs.zip") as outer:
        for report in outer.infolist():
            if not report.filename.endswith(".zip"):
                continue
            uid = Path(report.filename).parent.name
            reports += 1
            reporters.add(uid)
            with tempfile.SpooledTemporaryFile(max_size=32 * MIB) as buffer:
                with outer.open(report) as source:
                    shutil.copyfileobj(source, buffer)
                with zipfile.ZipFile(buffer) as archive:
                    for member in archive.infolist():
                        if not member.filename.lower().endswith((".log", ".txt")):
                            continue
                        if Path(member.filename).name in ("vpn_access_log.txt", "vpn_error_log.txt"):
                            continue
                        signature = (uid, member.CRC, member.file_size)
                        if signature in seen:
                            continue
                        seen.add(signature)
                        with archive.open(member) as f:
                            for line in f:
                                if b"Traffic info changed:" not in line:
                                    continue
                                for date, limit, used in SNAPSHOT.findall(line):
                                    if int(limit) == 500 * MIB:
                                        key = (uid, date.decode())
                                        daily[key] = max(daily.get(key, 0), int(used))
    clients = {r["id"] for r in rows(db, "users") if r["id"] in reporters and r["role"] == "client"}
    eligible = {k: v for k, v in daily.items() if k[0] in clients and
                not any(start <= k[1] <= end for start, end in paid[k[0]])}
    month_days = defaultdict(int)
    for uid, day in eligible:
        month_days[(uid, day[:7])] += 1
    full_months = sum(count == calendar.monthrange(int(month[:4]), int(month[5:]))[1]
                      for (_, month), count in month_days.items())
    values = sorted(eligible.values())
    def percentile(p):
        return round(values[math.ceil(p * len(values)) - 1] / MIB, 2) if values else None
    return dict(observed_account_months=len(month_days), fully_observed_months=full_months,
                max_observed_days_per_month=max(month_days.values(), default=0), reports=reports, report_accounts=len(reporters), base_counter_days=len(daily),
                retained_days=len(values), retained_accounts=len({uid for uid, day in eligible}),
                first_day=min((day for uid, day in eligible), default=None),
                last_day=max((day for uid, day in eligible), default=None),
                median_mib=percentile(.5), p90_mib=percentile(.9), p95_mib=percentile(.95),
                zero_days=values.count(0), at_or_above_500=sum(v >= 500*MIB for v in values),
                at_or_above_750=sum(v >= 750*MIB for v in values))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    print(json.dumps(calculate(parser.parse_args().db), indent=2))
