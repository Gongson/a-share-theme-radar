#!/usr/bin/env python3
"""Fetch the raw Tushare snapshot needed by the theme-radar dashboard.

The raw snapshot is intentionally stored outside public/ and is ignored by git.
It contains only structured market data, never the Tushare token.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import pickle
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = ROOT.parent
CACHE_PATH = ROOT / "data" / "cache" / "raw_snapshot.pkl.gz"
SHANGHAI = ZoneInfo("Asia/Shanghai")


def load_token() -> str:
    candidates = [
        ROOT / ".env",
        WORKSPACE / ".env",
        Path.cwd() / ".env",
    ]
    for path in candidates:
        if path.exists():
            raw = path.read_text(encoding="utf-8-sig")
            match = re.search(r"(?m)^\s*TUSHARE_TOKEN\s*=\s*([^\r\n]+)", raw)
            if match:
                token = match.group(1).strip().strip("'\"")
                if token:
                    return token
    token = os.environ.get("TUSHARE_TOKEN", "").strip()
    if token:
        return token
    raise RuntimeError("TUSHARE_TOKEN not found in project/parent .env or environment")


class RateLimiter:
    def __init__(self, max_per_minute: int):
        self.interval = 60.0 / max_per_minute
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next_at)
            self.next_at = at + self.interval
        if at > now:
            time.sleep(at - now)


class TushareClient:
    def __init__(self, token: str, max_per_minute: int = 420):
        self.token = token
        self.url = "https://api.tushare.pro"
        self.limiter = RateLimiter(max_per_minute)
        self.lock = threading.Lock()
        self.calls = 0
        self.retries = 0

    def api(self, name: str, params: dict | None = None, fields: str = "", retry: int = 4):
        last_err = None
        for attempt in range(retry + 1):
            self.limiter.wait()
            with self.lock:
                self.calls += 1
            try:
                req = urllib.request.Request(
                    self.url,
                    data=json.dumps(
                        {
                            "api_name": name,
                            "token": self.token,
                            "params": params or {},
                            "fields": fields,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("code") == 0:
                    data = payload.get("data") or {}
                    return data.get("fields") or [], data.get("items") or []
                msg = str(payload.get("msg") or "")
                last_err = RuntimeError(f"{name} code={payload.get('code')} msg={msg[:160]}")
                retryable = (
                    re.search(r"每分钟|频率|超过|限流|繁忙|超时|系统|稍后|timeout|rate", msg, re.I)
                    or payload.get("code") in (40203, 40204, 50000)
                )
                if not retryable or attempt == retry:
                    raise last_err
                with self.lock:
                    self.retries += 1
                wait = min(30, 1.5 * 1.8 ** attempt)
                if attempt < 2:
                    print(f"[retry] {name}: {msg[:100]}", flush=True)
                time.sleep(wait)
            except Exception as exc:  # network / HTTP / JSON
                last_err = exc
                if attempt == retry:
                    raise
                with self.lock:
                    self.retries += 1
                time.sleep(min(20, 1.5 * 1.7 ** attempt))
        raise last_err or RuntimeError(f"{name} failed")


def fields_to_index(fields: list[str]) -> dict[str, int]:
    return {name: i for i, name in enumerate(fields)}


def to_float(value) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else math.nan
    except (TypeError, ValueError):
        return math.nan


def to_int(value, fallback=0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return fallback


def fetch_trade_calendar(client: TushareClient) -> list[str]:
    start = (datetime.now(SHANGHAI).date() - timedelta(days=365 * 3)).strftime("%Y%m%d")
    end = (datetime.now(SHANGHAI).date() + timedelta(days=5)).strftime("%Y%m%d")
    fields, items = client.api(
        "trade_cal",
        {"exchange": "SSE", "start_date": start, "end_date": end},
        "cal_date,is_open",
    )
    idx = fields_to_index(fields)
    dates = sorted(
        str(row[idx["cal_date"]])
        for row in items
        if str(row[idx["is_open"]]) == "1"
    )
    if len(dates) < 60:
        raise RuntimeError(f"trade_cal returned too few dates: {len(dates)}")
    return dates


def default_cutoff() -> str:
    now = datetime.now(SHANGHAI)
    cutoff_date = now.date() if now.hour >= 21 else (now.date() - timedelta(days=1))
    return cutoff_date.strftime("%Y%m%d")


def fetch_market_day(client: TushareClient, day: str):
    d_fields, d_items = client.api(
        "daily",
        {"trade_date": day},
        "ts_code,trade_date,close,pre_close,pct_chg,amount",
    )
    b_fields, b_items = client.api(
        "daily_basic",
        {"trade_date": day},
        "ts_code,trade_date,close,turnover_rate,free_share,float_share,total_mv,circ_mv",
    )
    a_fields, a_items = client.api(
        "adj_factor",
        {"trade_date": day},
        "ts_code,trade_date,adj_factor",
    )
    di, bi, ai = (fields_to_index(f) for f in (d_fields, b_fields, a_fields))
    basic = {}
    for row in b_items:
        code = str(row[bi["ts_code"]])
        if not (code.endswith(".SH") or code.endswith(".SZ")):
            continue
        close_b = to_float(row[bi["close"]])
        free = to_float(row[bi["free_share"]])
        float_s = to_float(row[bi["float_share"]])
        ff = free if math.isfinite(free) and free > 0 else float_s
        fmc = close_b * ff * 10 if math.isfinite(close_b) and math.isfinite(ff) and close_b > 0 and ff > 0 else math.nan
        basic[code] = {"free_share": free, "float_share": float_s, "fmc": fmc}
    adj = {}
    for row in a_items:
        code = str(row[ai["ts_code"]])
        if code.endswith(".SH") or code.endswith(".SZ"):
            adj[code] = to_float(row[ai["adj_factor"]])
    codes, close, pct, amount, pre_close, free_share, fmc, adj_factor = [], [], [], [], [], [], [], []
    for row in d_items:
        code = str(row[di["ts_code"]])
        if not (code.endswith(".SH") or code.endswith(".SZ")):
            continue
        c = to_float(row[di["close"]])
        if not (c > 0):
            continue
        codes.append(code)
        close.append(c)
        pre_close.append(to_float(row[di["pre_close"]]))
        pct.append(to_float(row[di["pct_chg"]]))
        amount.append(to_float(row[di["amount"]]))
        b = basic.get(code, {})
        free_share.append(b.get("free_share", math.nan))
        fmc.append(b.get("fmc", math.nan))
        adj_factor.append(adj.get(code, math.nan))
    return day, {
        "codes": codes,
        "close": np.asarray(close, dtype=np.float64),
        "pre_close": np.asarray(pre_close, dtype=np.float64),
        "pct": np.asarray(pct, dtype=np.float64),
        "amount": np.asarray(amount, dtype=np.float64),
        "free_share": np.asarray(free_share, dtype=np.float64),
        "fmc": np.asarray(fmc, dtype=np.float64),
        "adj_factor": np.asarray(adj_factor, dtype=np.float64),
    }


def fetch_industry_records(client: TushareClient):
    rows = []
    for is_new in ("Y", "N"):
        fields, items = client.api(
            "index_member_all",
            {"is_new": is_new},
            "ts_code,l1_name,l2_name,in_date,out_date,is_new",
        )
        idx = fields_to_index(fields)
        for row in items:
            code = str(row[idx["ts_code"]])
            if not (code.endswith(".SH") or code.endswith(".SZ")):
                continue
            rows.append(
                {
                    "ts_code": code,
                    "l1_name": str(row[idx["l1_name"]] or ""),
                    "l2_name": str(row[idx["l2_name"]] or ""),
                    "in_date": str(row[idx["in_date"]] or ""),
                    "out_date": str(row[idx["out_date"]] or ""),
                    "is_new": str(row[idx["is_new"]] or ""),
                }
            )
    return rows


def fetch_stock_basic(client: TushareClient):
    fields, items = client.api(
        "stock_basic",
        {"list_status": "L"},
        "ts_code,name,list_date,market",
    )
    idx = fields_to_index(fields)
    names = {}
    for row in items:
        code = str(row[idx["ts_code"]])
        names[code] = str(row[idx["name"]] or code)
    return names


def fetch_limit_for_date(client: TushareClient, day: str):
    fields, items = client.api(
        "limit_list_d",
        {"trade_date": day},
        "trade_date,ts_code,name,limit,limit_times",
    )
    idx = fields_to_index(fields)
    out = {}
    for row in items:
        code = str(row[idx["ts_code"]])
        if not (code.endswith(".SH") or code.endswith(".SZ")):
            continue
        out[code] = {
            "limit": str(row[idx["limit"]] or ""),
            "limit_times": to_int(row[idx["limit_times"]], 0),
        }
    return day, out


def fetch_moneyflow_for_date(client: TushareClient, day: str):
    fields, items = client.api(
        "moneyflow",
        {"trade_date": day},
        "ts_code,trade_date,buy_elg_amount,sell_elg_amount,buy_lg_amount,sell_lg_amount",
    )
    idx = fields_to_index(fields)
    out = {}
    for row in items:
        code = str(row[idx["ts_code"]])
        if not (code.endswith(".SH") or code.endswith(".SZ")):
            continue
        net = (
            to_float(row[idx["buy_elg_amount"]])
            + to_float(row[idx["buy_lg_amount"]])
            - to_float(row[idx["sell_elg_amount"]])
            - to_float(row[idx["sell_lg_amount"]])
        )
        out[code] = net if math.isfinite(net) else 0.0
    return day, out


def fetch_concept_membership_recent(client: TushareClient, concept: str, start_date: str, end_date: str):
    by_date: dict[str, set[str]] = {}
    offset = 0
    page = 0
    while True:
        fields, items = client.api(
            "dc_member",
            {
                "ts_code": concept,
                "start_date": start_date,
                "end_date": end_date,
                "limit": "8000",
                "offset": str(offset),
            },
            "trade_date,ts_code,con_code,name",
        )
        if not items:
            break
        idx = fields_to_index(fields)
        for row in items:
            day = str(row[idx["trade_date"]])
            code = str(row[idx["con_code"]])
            if not (code.endswith(".SH") or code.endswith(".SZ")):
                continue
            by_date.setdefault(day, set()).add(code)
        page += 1
        if len(items) < 8000 or page >= 20 or offset + 8000 > 100000:
            break
        offset += 8000
    return concept, {day: sorted(codes) for day, codes in by_date.items()}


def main():
    parser = argparse.ArgumentParser(description="Fetch raw Tushare snapshot for theme-radar")
    parser.add_argument("--asof", default=None, help="YYYYMMDD; defaults to latest completed session")
    parser.add_argument("--days", type=int, default=260, help="number of trading days to fetch")
    parser.add_argument("--recent", type=int, default=25, help="recent days of concept memberships to keep")
    parser.add_argument("--max-per-minute", type=int, default=420)
    parser.add_argument("--out", default=str(CACHE_PATH))
    args = parser.parse_args()

    started = time.time()
    client = TushareClient(load_token(), args.max_per_minute)
    print(f"[start] asof={args.asof or 'auto'} days={args.days} recent={args.recent}", flush=True)

    all_open = fetch_trade_calendar(client)
    cutoff = args.asof or default_cutoff()
    candidates = [d for d in all_open if d <= cutoff]
    if not candidates:
        raise RuntimeError("no trade date <= cutoff")
    # Verify the latest candidate actually has daily data; step back if it does not.
    asof = None
    for d in reversed(candidates[-7:]):
        fields, items = client.api("daily", {"trade_date": d}, "ts_code")
        if items:
            asof = d
            break
    if not asof:
        raise RuntimeError("no daily data found in recent candidates")
    dates = [d for d in all_open if d <= asof][-args.days :]
    if asof not in dates:
        dates[-1] = asof
    print(f"[dates] {dates[0]} -> {dates[-1]} ({len(dates)} sessions), cutoff={cutoff}", flush=True)

    names = fetch_stock_basic(client)
    print(f"[stock_basic] names={len(names)}", flush=True)
    industry_records = fetch_industry_records(client)
    print(f"[industry] records={len(industry_records)}", flush=True)

    # Fetch the concept universe on as-of date.
    c_fields, c_items = client.api(
        "dc_index",
        {"trade_date": asof, "idx_type": "概念板块"},
        "ts_code,name,trade_date,idx_type,up_num,down_num,leading,leading_code,pct_change,turnover_rate,total_mv",
    )
    ci = fields_to_index(c_fields)
    concept_list = []
    for row in c_items:
        code = str(row[ci["ts_code"]])
        name = str(row[ci["name"]] or "")
        if code and name:
            concept_list.append({"ts_code": code, "name": name})
    allowed_concepts = {c["ts_code"] for c in concept_list}
    print(f"[dc_index] concepts={len(concept_list)}", flush=True)

    # Fetch stock-level panels. Each date makes three calls.
    market_days = {}
    done = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(fetch_market_day, client, d) for d in dates]
        for fut in as_completed(futures):
            day, data = fut.result()
            market_days[day] = data
            done += 1
            if done % 20 == 0 or done == len(dates):
                print(f"[market] {done}/{len(dates)} elapsed={time.time() - started:.0f}s", flush=True)

    recent_dates = dates[-min(args.recent, len(dates)) :]
    concept_members_recent = {d: {} for d in recent_dates}
    done = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(
                fetch_concept_membership_recent,
                client,
                c["ts_code"],
                recent_dates[0],
                recent_dates[-1],
            )
            for c in concept_list
        ]
        for fut in as_completed(futures):
            concept, by_date = fut.result()
            for d, codes in by_date.items():
                if d in concept_members_recent:
                    concept_members_recent[d][concept] = codes
            done += 1
            if done % 50 == 0 or done == len(futures):
                print(
                    f"[dc_member] {done}/{len(futures)} concepts elapsed={time.time() - started:.0f}s",
                    flush=True,
                )

    # Current and previous-day limit-up / failed-board details.
    limit_by_date = {}
    target_limit_dates = dates[-2:]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for day, data in pool.map(lambda d: fetch_limit_for_date(client, d), target_limit_dates):
            limit_by_date[day] = data
    print(f"[limit] dates={list(limit_by_date)}", flush=True)

    # Large-order flow for the recent window (S_A and LFB5).
    moneyflow_by_date = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for day, data in pool.map(lambda d: fetch_moneyflow_for_date(client, d), recent_dates):
            moneyflow_by_date[day] = data
    print(f"[moneyflow] dates={len(moneyflow_by_date)}", flush=True)

    snapshot = {
        "meta": {
            "asOf": asof,
            "cutoff": cutoff,
            "dates": dates,
            "startDate": dates[0],
            "endDate": dates[-1],
            "historyDays": len(dates),
            "recentDays": len(recent_dates),
            "recentStart": recent_dates[0],
            "generatedAt": datetime.now(SHANGHAI).isoformat(),
            "stats": {"calls": client.calls, "retries": client.retries},
            "elapsedSec": round(time.time() - started, 1),
            "sources": [
                "daily",
                "daily_basic",
                "adj_factor",
                "moneyflow",
                "limit_list_d",
                "index_member_all",
                "dc_index",
                "dc_member",
                "stock_basic",
                "trade_cal",
            ],
        },
        "stockNames": names,
        "marketDays": market_days,
        "industryRecords": industry_records,
        "conceptList": concept_list,
        "conceptMembersRecent": concept_members_recent,
        "limitByDate": limit_by_date,
        "moneyflowByDate": moneyflow_by_date,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wb", compresslevel=5) as f:
        pickle.dump(snapshot, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(
        f"[done] {out_path} size={out_path.stat().st_size / 1024 / 1024:.1f}MB "
        f"calls={client.calls} retries={client.retries} elapsed={time.time() - started:.0f}s",
        flush=True,
    )


if __name__ == "__main__":
    main()
