#!/usr/bin/env python3
"""Compute the industry/concept hotspot dashboard from a raw Tushare snapshot."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import pickle
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RAW = ROOT / "data" / "cache" / "raw_snapshot.pkl.gz"
DEFAULT_OUT = ROOT / "data" / "dashboard.json"
SHANGHAI = ZoneInfo("Asia/Shanghai")

DEFAULT_WEIGHTS = {"R": 0.35, "B": 0.25, "A": 0.20, "L": 0.10, "P": 0.10}
DEFAULT_THRESHOLDS = {"R": 70, "B": 55, "A": 50, "P": 50, "C": 80}
MIN_MEMBERS = 8

# 概念板块里混有行情筛选器、持仓统计和纯市值/风格因子标签；这些不是主题题材。
THEME_EXCLUDE_RE = re.compile(
    r"^昨日|昨日|^最近|^近期|新高|新低|涨停|炸板|首板|连板|多板|触板|"
    r"重仓|新进|独门|增仓|减仓|融资融券|转债标的|"
    r"HS300|上证50|中证500|中证1000|中证2000|中证A50|深证100|深成500|央视50|富时罗素|MSCI|标准普尔|标普|成分股|成份|"
    r"微盘|小盘|大盘|中盘|风格|破净|破发|低价股|ST股|百元股|次新|新股|"
    r"股权激励|员工持股|回购|解禁|减持计划|股权转让|股权分散|股权集中|股东户数|个人持股|"
    r"预增|预减|扭亏|首亏|业绩预|业绩超预期|"
    r"高股息|红利股|价值股|高成长|低市盈率|高市盈率|高市净率|低市净率|高贝塔|高换手|高振幅|高应收|高质押|高商誉|高负债|绩优|微利|亏损股|连续增长|"
    r"成交前十|资金前十|龙虎榜|送转|摘帽|"
    r"基金独门|基金增仓|基金减仓|机构增仓|机构减仓|北向重仓|北上重仓|"
    r"融资融券|机构重仓|基金重仓|私募重仓|社保重仓|QFII重仓|"
    r"控制权变更|久不分红|疑似减持|减持受限|增发|定增|配股"
)

TYPE_META = [
    {"key": "concept", "label": "概念题材", "short": "概念", "en": "CONCEPT THEMES"},
    {"key": "industry_l1", "label": "申万一级", "short": "行业一级", "en": "SW LEVEL 1"},
    {"key": "industry_l2", "label": "申万二级", "short": "行业二级", "en": "SW LEVEL 2"},
]

CAT_META = [
    {"key": "relative", "no": "01", "label": "相对强度", "en": "RELATIVE STRENGTH", "color": "#ffb45c"},
    {"key": "breadth", "no": "02", "label": "参与广度", "en": "BREADTH", "color": "#5ee7d4"},
    {"key": "attention", "no": "03", "label": "成交与关注", "en": "ATTENTION", "color": "#f6cb67"},
    {"key": "leadership", "no": "04", "label": "龙头与接力", "en": "LEADERSHIP", "color": "#ff8f5e"},
    {"key": "persistence", "no": "05", "label": "持续性", "en": "PERSISTENCE", "color": "#8aa8ff"},
    {"key": "risk", "no": "06", "label": "拥挤与风险", "en": "CROWDING & RISK", "color": "#ff6b7c"},
]


def finite(value) -> bool:
    return value is not None and isinstance(value, (int, float, np.floating)) and math.isfinite(float(value))


def clamp(value, lo=0.0, hi=100.0):
    return max(lo, min(hi, value))


def round1(value):
    return round(float(value), 1) if finite(value) else None


def nanmean_safe(values):
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(arr.mean()) if arr.size else math.nan


def rank_scores(values):
    """Average-rank percentile, 0-100. Missing items stay None."""
    pairs = sorted(
        (float(value), idx)
        for idx, value in enumerate(values)
        if finite(value)
    )
    n = len(pairs)
    out = [None] * len(values)
    if n == 0:
        return out
    if n == 1:
        out[pairs[0][1]] = 50.0
        return out
    i = 0
    while i < n:
        j = i
        while j + 1 < n and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + 1 + j + 1) / 2.0
        score = (avg_rank - 1.0) / (n - 1.0) * 100.0
        for k in range(i, j + 1):
            out[pairs[k][1]] = score
        i = j + 1
    return out


def q_values(values, default=50.0):
    scores = rank_scores(values)
    return [default if value is None else value for value in scores]


def q_map_for(group, values):
    scores = q_values(values)
    return {b["id"]: scores[i] for i, b in enumerate(group)}


def fmt_pct(value, digits=1, signed=True):
    if not finite(value):
        return "—"
    value = float(value) * 100.0
    if signed:
        return f"{value:+.{digits}f}%"
    return f"{value:.{digits}f}%"


def fmt_num(value, digits=1, suffix=""):
    if not finite(value):
        return "—"
    return f"{float(value):.{digits}f}{suffix}"


def fmt_ratio_pct(value, digits=1, signed=True):
    """For values already expressed in percent (e.g. 2.5 means 2.5%)."""
    if not finite(value):
        return "—"
    return f"{float(value):+.{digits}f}%" if signed else f"{float(value):.{digits}f}%"


def rank_meta_scores(cat, percentile, risk=False):
    p = float(percentile) if finite(percentile) else 50.0
    if risk:
        if p >= 85:
            tone, signal = "risk", "高位风险"
        elif p >= 70:
            tone, signal = "warn", "偏高风险"
        elif p <= 30:
            tone, signal = "good", "低位"
        else:
            tone, signal = "neutral", "中性"
    else:
        if p >= 80:
            tone, signal = "hot", "显著偏强"
        elif p >= 65:
            tone, signal = "warm", "偏强"
        elif p <= 30:
            tone, signal = "cool", "显著偏弱"
        else:
            tone, signal = "neutral", "中性"
    return tone, signal


def load_snapshot(path: Path):
    with gzip.open(path, "rb") as f:
        return pickle.load(f)


def build_industry_maps(snapshot, dates, code_to_col):
    records = snapshot["industryRecords"]
    l1_by_date = {}
    l2_by_date = {}
    for day in dates:
        l1 = {}
        l2 = {}
        for rec in records:
            code = rec["ts_code"]
            if code not in code_to_col:
                continue
            in_date = rec.get("in_date") or ""
            out_date = rec.get("out_date") or ""
            if in_date and in_date > day:
                continue
            if out_date and out_date <= day:
                continue
            col = code_to_col[code]
            l1_name = rec.get("l1_name") or ""
            l2_name = rec.get("l2_name") or ""
            if l1_name:
                l1.setdefault(l1_name, set()).add(col)
            if l1_name and l2_name:
                l2.setdefault((l1_name, l2_name), set()).add(col)
        l1_by_date[day] = l1
        l2_by_date[day] = l2
    return l1_by_date, l2_by_date


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", default=str(DEFAULT_RAW))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    raw_path = Path(args.raw)
    out_path = Path(args.out)
    snapshot = load_snapshot(raw_path)
    meta = snapshot["meta"]
    dates = meta["dates"]
    T = len(dates)
    asof = dates[-1]
    recent_dates = dates[-min(meta.get("recentDays", 25), T) :]
    R = len(recent_dates)
    recent_start = T - R
    t = T - 1
    stock_names = snapshot.get("stockNames", {})

    # Build dense stock panels from the per-day arrays.
    all_codes = set()
    for day in dates:
        all_codes.update(snapshot["marketDays"][day]["codes"])
    codes = sorted(all_codes)
    code_to_col = {code: i for i, code in enumerate(codes)}
    N = len(codes)
    pct = np.full((T, N), np.nan, dtype=np.float64)
    amount = np.zeros((T, N), dtype=np.float64)
    adj_px = np.full((T, N), np.nan, dtype=np.float64)
    fmc = np.zeros((T, N), dtype=np.float64)
    for i, day in enumerate(dates):
        m = snapshot["marketDays"][day]
        if not m["codes"]:
            continue
        idx = np.asarray([code_to_col[c] for c in m["codes"]], dtype=np.int64)
        pct[i, idx] = m["pct"]
        amount[i, idx] = np.nan_to_num(m["amount"], nan=0.0)
        fmc[i, idx] = np.nan_to_num(m["fmc"], nan=0.0)
        adj_px[i, idx] = m["close"] * m["adj_factor"]
    market_amount = np.nansum(amount, axis=1)
    bench_ret = np.nanmean(pct, axis=1) / 100.0
    bench_cw = np.full(T, np.nan)
    for i in range(T):
        mask = np.isfinite(pct[i]) & np.isfinite(fmc[i]) & (fmc[i] > 0)
        if mask.any():
            bench_cw[i] = float(np.sum(fmc[i, mask] * pct[i, mask]) / np.sum(fmc[i, mask])) / 100.0
    bench_recent = bench_ret[recent_start:]
    bench_cw_recent = bench_cw[recent_start:]

    l1_by_date, l2_by_date = build_industry_maps(snapshot, dates, code_to_col)
    base_recent_members = dates[-min(25, T) :]
    # Recent concept membership: convert codes to column indices.
    concept_recent = {}
    for day in recent_dates:
        by = {}
        for c in snapshot["conceptList"]:
            raw_codes = snapshot.get("conceptMembersRecent", {}).get(day, {}).get(c["ts_code"], [])
            by[c["ts_code"]] = {code_to_col[code] for code in raw_codes if code in code_to_col}
        concept_recent[day] = by

    valid_now = np.isfinite(pct[t])
    baskets = []

    def make_member_sets_for_industry(type_key, key, recent):
        source = l1_by_date if type_key == "industry_l1" else l2_by_date
        return [set(source[d].get(key, set())) for d in recent]

    def make_member_sets_for_concept(concept_code):
        return [set(concept_recent[d].get(concept_code, set())) for d in recent_dates]

    # Industry baskets.
    for type_key, by_date, id_prefix in (
        ("industry_l1", l1_by_date, "l1:"),
        ("industry_l2", l2_by_date, "l2:"),
    ):
        current_map = by_date[asof]
        for key, cols in current_map.items():
            valid = {c for c in cols if valid_now[c]}
            if len(valid) < 2:
                continue
            if type_key == "industry_l1":
                name = str(key)
                group_label = "申万一级"
                id_ = id_prefix + name
                full_name = name
            else:
                l1_name, l2_name = key
                name = str(l2_name)
                group_label = str(l1_name)
                id_ = id_prefix + l1_name + "|" + l2_name
                full_name = f"{l1_name} / {l2_name}"
            baskets.append(
                {
                    "id": id_,
                    "name": name,
                    "fullName": full_name,
                    "type": type_key,
                    "typeLabel": "申万一级" if type_key == "industry_l1" else "申万二级",
                    "groupLabel": group_label,
                    "code": None,
                    "members": set(cols),
                    "membersRecent": make_member_sets_for_industry(type_key, key, recent_dates),
                }
            )

    # Concept baskets.
    for c in snapshot["conceptList"]:
        if THEME_EXCLUDE_RE.search(c["name"]):
            continue
        members_recent = make_member_sets_for_concept(c["ts_code"])
        members = members_recent[-1] if members_recent else set()
        valid = {idx for idx in members if valid_now[idx]}
        if len(valid) < MIN_MEMBERS:
            continue
        baskets.append(
            {
                "id": c["ts_code"],
                "name": c["name"],
                "fullName": c["name"],
                "type": "concept",
                "typeLabel": "概念题材",
                "groupLabel": "东方财富概念",
                "code": c["ts_code"],
                "members": members,
                "membersRecent": members_recent,
            }
        )

    def valid_cols(member_set, row):
        return [idx for idx in member_set if np.isfinite(pct[row, idx])]

    def window_cum(arr, end, h):
        start = end - h + 1
        if start < 0 or end >= len(arr):
            return math.nan
        seg = np.asarray(arr[start : end + 1], dtype=float)
        if np.sum(np.isfinite(seg)) < h:
            return math.nan
        return float(np.prod(1.0 + seg) - 1.0)

    def stock_return(end, h):
        if end - h + 1 < 0:
            return np.full(N, np.nan)
        seg = pct[end - h + 1 : end + 1, :] / 100.0
        valid = np.isfinite(seg)
        count = valid.sum(axis=0)
        prod = np.prod(np.where(valid, 1.0 + seg, 1.0), axis=0) - 1.0
        return np.where(count == h, prod, np.nan)

    stock_r5 = stock_return(t, 5)
    stock_r20 = stock_return(t, 20)
    stock_r5_prev = stock_return(t - 5, 5)
    bench_r5 = window_cum(bench_recent, R - 1, 5)
    bench_r10 = window_cum(bench_recent, R - 1, 10)
    bench_r20 = window_cum(bench_recent, R - 1, 20)
    bench_cw_r5 = window_cum(bench_cw_recent, R - 1, 5)
    bench_r5_prev = window_cum(bench_recent, R - 1 - 5, 5)

    # Recent moneyflow: dense matrix for LFB5.
    big_net = np.zeros((R, N), dtype=np.float64)
    for j, day in enumerate(recent_dates):
        for code, net in snapshot.get("moneyflowByDate", {}).get(day, {}).items():
            if code in code_to_col:
                big_net[j, code_to_col[code]] = net

    limit_cur = snapshot.get("limitByDate", {}).get(asof, {})
    limit_prev = snapshot.get("limitByDate", {}).get(dates[-2], {}) if T >= 2 else {}
    u_cur = {code for code, row in limit_cur.items() if row.get("limit") == "U"}
    z_cur = {code for code, row in limit_cur.items() if row.get("limit") == "Z"}
    u_prev = {code for code, row in limit_prev.items() if row.get("limit") == "U"}

    # ---- Base calculations per basket -------------------------------------
    for b in baskets:
        members = b["members"]
        valid_members = [idx for idx in members if valid_now[idx]]
        n_eff = len(valid_members)
        b["nEff"] = n_eff
        b["nTotal"] = len(members)
        b["reliable"] = n_eff >= MIN_MEMBERS
        b["narrow"] = n_eff < 10
        sets_recent = b["membersRecent"]
        daily_ret = np.full(R, np.nan)
        for j, member_set in enumerate(sets_recent):
            row = recent_start + j
            cols = valid_cols(member_set, row)
            if cols:
                daily_ret[j] = float(np.nanmean(pct[row, cols])) / 100.0
        b["dailyRet"] = daily_ret
        b["R5"] = window_cum(daily_ret, R - 1, 5)
        b["R10"] = window_cum(daily_ret, R - 1, 10)
        b["R20"] = window_cum(daily_ret, R - 1, 20)
        b["E5"] = b["R5"] - bench_r5 if finite(b["R5"]) and finite(bench_r5) else math.nan
        b["E10"] = b["R10"] - bench_r10 if finite(b["R10"]) and finite(bench_r10) else math.nan
        b["E20"] = b["R20"] - bench_r20 if finite(b["R20"]) and finite(bench_r20) else math.nan
        b["Eadj5"] = b["R5"] - bench_cw_r5 if finite(b["R5"]) and finite(bench_cw_r5) else math.nan
        b["e5_hist"] = np.asarray(
            [
                (window_cum(daily_ret, j, 5) - window_cum(bench_recent, j, 5))
                if finite(window_cum(daily_ret, j, 5)) and finite(window_cum(bench_recent, j, 5))
                else math.nan
                for j in range(5, R)
            ],
            dtype=float,
        )
        # relative-strength wealth curve, starting from the first recent session
        rsw = np.empty(R, dtype=float)
        cur = 1.0
        for j in range(R):
            if finite(daily_ret[j]) and finite(bench_recent[j]):
                cur *= (1.0 + daily_ret[j]) / (1.0 + bench_recent[j])
            rsw[j] = cur
        b["RSW"] = float(rsw[-1])
        b["DEV"] = float(rsw[-1] / nanmean_safe(rsw[-20:]) - 1.0) if R >= 20 else math.nan
        # Current stock-level values for breadth.
        member_cols = valid_members
        r5_members = stock_r5[member_cols]
        r20_members = stock_r20[member_cols]
        cal5 = np.isfinite(r5_members)
        cal20 = np.isfinite(r20_members)
        b["Brel5"] = float(np.mean(r5_members[cal5] > bench_r5)) if cal5.any() and finite(bench_r5) else math.nan
        b["Brel20"] = float(np.mean(r20_members[cal20] > bench_r20)) if cal20.any() and finite(bench_r20) else math.nan
        b["Babs5"] = float(np.mean(r5_members[cal5] > 0.0)) if cal5.any() else math.nan
        b["Babs20"] = float(np.mean(r20_members[cal20] > 0.0)) if cal20.any() else math.nan
        # 20-day moving-average / new-high-new-low breadth
        if T >= 20:
            win_adj = adj_px[t - 19 : t + 1, member_cols]
            counts = np.isfinite(win_adj).sum(axis=0)
            mean20 = np.full(len(member_cols), np.nan)
            okay = counts == 20
            if okay.any():
                mean20[okay] = np.mean(win_adj[:, okay], axis=0)
            valid_ma = np.isfinite(adj_px[t, member_cols]) & np.isfinite(mean20)
            b["BMA20"] = float(np.mean(adj_px[t, member_cols][valid_ma] > mean20[valid_ma])) if valid_ma.any() else math.nan
            valid_high = np.isfinite(adj_px[t, member_cols]) & okay
            if valid_high.any():
                current = adj_px[t, member_cols]
                high = current >= np.max(win_adj, axis=0)
                low = current <= np.min(win_adj, axis=0)
                b["BNHL20"] = float(
                    np.mean(high[valid_high].astype(np.int8) - low[valid_high].astype(np.int8))
                )
            else:
                b["BNHL20"] = math.nan
        else:
            b["BMA20"] = math.nan
            b["BNHL20"] = math.nan
        # Ex-top-k residual and leader strength.
        e5_stock = r5_members - bench_r5
        ok_e5 = np.isfinite(e5_stock)
        if ok_e5.any():
            values = e5_stock[ok_e5]
            order = np.argsort(-values)
            k = max(1, min(3, int(len(values) * 0.1)))
            top = order[:k]
            b["Ltop3"] = float(np.mean(values[order[: min(3, len(values))]]))
            rest = np.delete(values, top)
            b["EexK"] = float(np.mean(rest) if len(rest) else math.nan)
            # Top leaders for the focus panel.
            leader_indices = [member_cols[i] for i in np.where(ok_e5)[0][order[:5]]]
            leaders = []
            for idx in leader_indices:
                code = codes[idx]
                leaders.append(
                    {
                        "code": code,
                        "name": stock_names.get(code, code),
                        "ret5": round1(r5_members[member_cols.index(idx)] * 100.0),
                        "excess5": round1((r5_members[member_cols.index(idx)] - bench_r5) * 100.0),
                        "pct1d": round1(pct[t, idx]),
                        "amount": round1(amount[t, idx] / 1e5),
                        "limitTimes": int(limit_cur.get(code, {}).get("limit_times", 0)),
                    }
                )
            b["leaders"] = leaders
        else:
            b["Ltop3"] = math.nan
            b["EexK"] = math.nan
            b["leaders"] = []
        # Equal-weight vs free-float cap-weight five-day return (current membership).
        ff_daily = []
        for j in range(R - 5, R):
            row = recent_start + j
            cols = [idx for idx in member_cols if fmc[row, idx] > 0 and np.isfinite(pct[row, idx])]
            if cols:
                w = fmc[row, cols]
                ff_daily.append(float(np.sum(w * pct[row, cols]) / np.sum(w)) / 100.0)
            else:
                ff_daily.append(math.nan)
        ff5 = float(np.prod(1.0 + np.asarray(ff_daily)) - 1.0) if all(finite(x) for x in ff_daily) else math.nan
        b["Dw5"] = (b["R5"] - ff5) if finite(b["R5"]) and finite(ff5) else math.nan
        # Large-order flow ratio.
        denom = float(np.sum(amount[recent_start + R - 5 : recent_start + R, :][:, member_cols])) if member_cols else 0.0
        numer = float(np.sum(big_net[R - 5 : R, :][:, member_cols])) if member_cols else 0.0
        # moneyflow is in 万元, daily.amount is in 千元: multiply net by 10 before dividing.
        b["LFB5"] = numer * 10.0 / denom if denom > 0 else math.nan
        # Share history: recent PIT and 250-day (industry PIT; concept current-basket backfill).
        share_recent = np.full(R, np.nan)
        for j, member_set in enumerate(sets_recent):
            row = recent_start + j
            cols = list(member_set)
            if cols and market_amount[row] > 0:
                share_recent[j] = float(np.sum(amount[row, cols]) / market_amount[row])
        b["shareRecent"] = share_recent
        b["v"] = float(share_recent[-1]) if finite(share_recent[-1]) else math.nan
        b["dv"] = (
            float(nanmean_safe(share_recent[-5:]) / nanmean_safe(share_recent[-20:]) - 1.0)
            if R >= 20 and nanmean_safe(share_recent[-20:]) > 0
            else math.nan
        )
        b["dv1"] = (
            float(b["v"] / nanmean_safe(share_recent[-21:-1]) - 1.0)
            if R >= 21 and nanmean_safe(share_recent[-21:-1]) > 0
            else math.nan
        )
        share_hist = np.full(T, np.nan)
        if b["type"] == "concept":
            use_cols = sorted(members)
            if use_cols:
                amt_series = np.sum(amount[:, use_cols], axis=1)
                for i in range(T):
                    if market_amount[i] > 0:
                        share_hist[i] = float(amt_series[i] / market_amount[i])
        else:
            type_key = b["type"]
            key = b["name"] if type_key == "industry_l1" else tuple([b["groupLabel"], b["name"]])
            source = l1_by_date if type_key == "industry_l1" else l2_by_date
            for i, day in enumerate(dates):
                cols = list(source[day].get(key, set()))
                if cols and market_amount[i] > 0:
                    share_hist[i] = float(np.sum(amount[i, cols]) / market_amount[i])
        b["shareHist"] = share_hist
        hist_valid = share_hist[-250:]
        hist_valid = hist_valid[np.isfinite(hist_valid)]
        if finite(b["v"]) and hist_valid.size >= 10:
            b["Pvhist"] = float(np.mean(hist_valid <= b["v"]) * 100.0)
        else:
            b["Pvhist"] = 50.0
        b["VP"] = 1 if finite(b["E5"]) and finite(b["dv"]) and b["E5"] > 0 and b["dv"] > 0 else 0
        # Limit-up/relay metrics.
        mem_codes = {codes[idx] for idx in members}
        u_cnt = len(mem_codes & u_cur)
        z_cnt = len(mem_codes & z_cur)
        prev_cnt = len(mem_codes & u_prev)
        prev_today = len(mem_codes & u_prev & u_cur)
        b["ZTShare"] = u_cnt / n_eff if n_eff else math.nan
        b["ZB"] = z_cnt / (u_cnt + z_cnt) if u_cnt + z_cnt > 0 else None
        b["invZB"] = (1.0 - b["ZB"]) if b["ZB"] is not None else None
        b["PR"] = prev_today / prev_cnt if prev_cnt > 0 else None
        prem_vals = []
        for code in mem_codes & u_prev:
            idx = code_to_col.get(code)
            if idx is not None and np.isfinite(pct[t, idx]):
                prem_vals.append(float(pct[t, idx]))
        b["Premium"] = float(np.mean(prem_vals)) if prem_vals else None
        b["NegPremium"] = (-b["Premium"]) if b["Premium"] is not None else None
        b["PRinv"] = (1.0 - b["PR"]) if b["PR"] is not None else None
        b["H"] = max((int(limit_cur.get(code, {}).get("limit_times", 0)) for code in mem_codes & u_cur), default=0)
        b["relayActive"] = (u_cnt + z_cnt + prev_cnt) > 0
        b["DPV"] = 1 if finite(b["E5"]) and finite(b["dv"]) and b["E5"] < 0 and b["dv"] > 0 else 0
        # Five-day-ago relative breadth for DIV.
        prev5_j = R - 1 - 5
        prev5_cols = valid_cols(sets_recent[prev5_j], recent_start + prev5_j) if prev5_j >= 0 else []
        b["Brel5Prev"] = (
            float(np.mean(stock_r5_prev[prev5_cols] > bench_r5_prev))
            if prev5_cols and finite(bench_r5_prev)
            else math.nan
        )
        b["DIV"] = (
            max(0.0, b["Brel5Prev"] - b["Brel5"])
            if finite(b["E20"]) and b["E20"] > 0 and finite(b["Brel5Prev"]) and finite(b["Brel5"])
            else 0.0
        )
        b["Nplus"] = int(finite(b["E5"]) and b["E5"] > 0) + int(finite(b["E10"]) and b["E10"] > 0) + int(finite(b["E20"]) and b["E20"] > 0)
        b["AE5"] = b["E5"] - b["e5_hist"][-6] if finite(b["E5"]) and len(b["e5_hist"]) >= 6 and finite(b["e5_hist"][-6]) else math.nan
        b["Rb5"] = b["R5"]
        b["EcoRisk"] = None

    groups = {tmeta["key"]: [b for b in baskets if b["type"] == tmeta["key"]] for tmeta in TYPE_META}

    # ---- Type-specific rank scores, dimension scores, confirmation, states --
    for type_key, group in groups.items():
        if not group:
            continue
        # Daily E5 rank history -> persistence.
        hist_len = len(group[0]["e5_hist"])
        for b in group:
            b["rsHist"] = np.full(hist_len, np.nan)
        for j in range(hist_len):
            scores = rank_scores([b["e5_hist"][j] for b in group])
            for i, b in enumerate(group):
                if scores[i] is not None:
                    b["rsHist"][j] = scores[i]
        for b in group:
            rs = b["rsHist"]
            cur_rs = rs[-1] if len(rs) and finite(rs[-1]) else 50.0
            b["RS_cs"] = float(cur_rs)
            last10 = rs[-10:]
            last20 = rs[-20:]
            valid10 = last10[np.isfinite(last10)]
            valid20 = last20[np.isfinite(last20)]
            b["TopFreq10"] = float(np.mean(valid10 >= 80) * 100.0) if valid10.size else 0.0
            b["TopFreq20"] = float(np.mean(valid20 >= 80) * 100.0) if valid20.size else 0.0
            run = 0
            for value in rs[::-1]:
                if finite(value) and value >= 80:
                    run += 1
                else:
                    break
            b["RunLen"] = int(run)
            b["Consist"] = (
                int(finite(b["E5"]) and b["E5"] > 0)
                + int(finite(b["E10"]) and b["E10"] > 0)
                + int(finite(b["E20"]) and b["E20"] > 0)
            ) / 3.0
            t5 = rs[-6] if len(rs) >= 6 else math.nan
            b["Slope"] = float(rs[-1] - t5) if finite(rs[-1]) and finite(t5) else math.nan
            b["S_P"] = clamp(
                0.40 * b["TopFreq10"]
                + 0.30 * b["TopFreq20"]
                + 0.15 * 100.0 * min(b["RunLen"] / 5.0, 1.0)
                + 0.15 * 100.0 * b["Consist"]
            )
        # Q values for base components.
        q_fields = {
            "E5": "E5", "E10": "E10", "E20": "E20", "Eadj5": "Eadj5", "AE5": "AE5",
            "Brel5": "Brel5", "Brel20": "Brel20", "Babs5": "Babs5", "Babs20": "Babs20",
            "BMA20": "BMA20", "BNHL20": "BNHL20", "Dw5": "Dw5", "EexK": "EexK",
            "Ltop3": "Ltop3", "v": "v", "dv": "dv", "dv1": "dv1", "LFB5": "LFB5",
            "Pvhist": "Pvhist", "ZTShare": "ZTShare", "PR": "PR", "ZB": "ZB",
            "invZB": "invZB", "Premium": "Premium", "PRinv": "PRinv", "NegPremium": "NegPremium",
            "H": "H", "DIV": "DIV", "DEV": "DEV", "RSW": "RSW", "RunLen": "RunLen",
            "Slope": "Slope", "TopFreq10": "TopFreq10", "TopFreq20": "TopFreq20",
        }
        for b in group:
            b["q"] = {}
        for qkey, field in q_fields.items():
            qs = q_values([b.get(field) for b in group])
            for i, b in enumerate(group):
                b["q"][qkey] = float(qs[i])
        for b in group:
            q = b["q"]
            b["S_R"] = clamp(0.40 * q["E5"] + 0.35 * q["E10"] + 0.25 * q["E20"])
            b["S_B"] = clamp(
                0.30 * q["Brel5"] + 0.20 * q["Brel20"] + 0.25 * q["BMA20"]
                + 0.15 * q["EexK"] + 0.10 * q["BNHL20"]
            )
            b["S_A"] = clamp(0.50 * q["dv"] + 0.30 * q["v"] + 0.20 * q["LFB5"])
            b["S_Lgen"] = clamp(q["Ltop3"])
        if type_key == "concept":
            for b in group:
                q = b["q"]
                relay = 0.30 * q["ZTShare"] + 0.30 * q["PR"] + 0.20 * q["invZB"] + 0.20 * q["Premium"]
                b["Relay"] = clamp(relay) if b["relayActive"] else None
                b["S_L"] = clamp(0.5 * b["S_Lgen"] + 0.5 * b["Relay"]) if b["relayActive"] else b["S_Lgen"]
                b["EcoRisk"] = clamp(0.30 * q["H"] + 0.30 * q["ZB"] + 0.20 * q["PRinv"] + 0.20 * q["NegPremium"])
        else:
            for b in group:
                b["Relay"] = None
                b["S_L"] = b["S_Lgen"]
                b["EcoRisk"] = None
        # Crowding risk C.
        q_a = q_values([b["AE5"] for b in group])
        q_dev = q_values([b["DEV"] for b in group])
        q_div = q_values([b["DIV"] for b in group])
        for i, b in enumerate(group):
            b["q"]["AE5"] = float(q_a[i])
            b["q"]["DEV"] = float(q_dev[i])
            b["q"]["DIV"] = float(q_div[i])
            if type_key == "concept":
                c_value = (
                    0.30 * b["Pvhist"]
                    + 0.20 * b["q"]["AE5"]
                    + 0.20 * b["q"]["DEV"]
                    + 0.15 * b["EcoRisk"]
                    + 0.15 * b["q"]["DIV"]
                )
            else:
                c_value = (
                    0.30 * b["Pvhist"] + 0.20 * b["q"]["AE5"] + 0.20 * b["q"]["DEV"] + 0.15 * b["q"]["DIV"]
                ) / 0.85
            b["C"] = clamp(c_value)
        # Default Hot and confirmation/state.
        hot_values = []
        for b in group:
            b["Hot"] = clamp(
                DEFAULT_WEIGHTS["R"] * b["S_R"]
                + DEFAULT_WEIGHTS["B"] * b["S_B"]
                + DEFAULT_WEIGHTS["A"] * b["S_A"]
                + DEFAULT_WEIGHTS["L"] * b["S_L"]
                + DEFAULT_WEIGHTS["P"] * b["S_P"]
            )
            hot_values.append(b["Hot"])
        hot_q = q_values(hot_values)
        for i, b in enumerate(group):
            b["hotPct"] = float(hot_q[i])
            b["confirm"] = bool(
                b["S_R"] >= DEFAULT_THRESHOLDS["R"]
                and b["S_B"] >= DEFAULT_THRESHOLDS["B"]
                and b["S_A"] >= DEFAULT_THRESHOLDS["A"]
                and b["S_P"] >= DEFAULT_THRESHOLDS["P"]
                and finite(b["EexK"]) and b["EexK"] > 0
                and b["Nplus"] >= 2
                and b["VP"] == 1
            )
            b["state"], b["stateTone"] = derive_state(b, DEFAULT_THRESHOLDS)

    # ---- Concept overlap clusters: only current members, Jaccard >= 0.5 -----
    concept_group = groups["concept"]
    parent = {b["id"]: b["id"] for b in concept_group}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    masks = {}
    for b in concept_group:
        mask = 0
        for idx in b["members"]:
            mask |= 1 << idx
        masks[b["id"]] = mask
    ids = [b["id"] for b in concept_group]
    for i in range(len(ids)):
        mi = masks[ids[i]]
        for j in range(i + 1, len(ids)):
            mj = masks[ids[j]]
            inter = (mi & mj).bit_count()
            if inter == 0:
                continue
            union_size = mi.bit_count() + mj.bit_count() - inter
            if inter / union_size >= 0.5:
                union(ids[i], ids[j])
    clusters = {}
    for b in concept_group:
        root = find(b["id"])
        clusters.setdefault(root, []).append(b)
    for root, members in clusters.items():
        primary = max(members, key=lambda x: (x["Hot"], x["nEff"]))
        for b in members:
            b["cluster"] = {
                "id": root,
                "size": len(members),
                "primary": b["id"] == primary["id"],
                "primaryName": primary["name"],
                "primaryId": primary["id"],
            }
    for b in baskets:
        if b["type"] != "concept":
            b["cluster"] = None

    # ---- Indicator cards ---------------------------------------------------
    for b in baskets:
        b["indicators"] = build_indicators(b)

    # ---- Serialise ---------------------------------------------------------
    type_counts = []
    for tm in TYPE_META:
        group = groups[tm["key"]]
        type_counts.append(
            {
                **tm,
                "count": len(group),
                "reliableCount": sum(1 for b in group if b["reliable"]),
                "confirmedCount": sum(1 for b in group if b["confirm"]),
                "clusterPrimaryCount": sum(1 for b in group if b["type"] != "concept" or (b["cluster"] and b["cluster"]["primary"])),
            }
        )

    baskets_out = []
    for b in baskets:
        o = {
            "id": b["id"],
            "name": b["name"],
            "fullName": b["fullName"],
            "type": b["type"],
            "typeLabel": b["typeLabel"],
            "groupLabel": b["groupLabel"],
            "code": b["code"],
            "nEff": b["nEff"],
            "nTotal": b["nTotal"],
            "reliable": b["reliable"],
            "narrow": b["narrow"],
            "S": {"R": round1(b["S_R"]), "B": round1(b["S_B"]), "A": round1(b["S_A"]), "L": round1(b["S_L"]), "P": round1(b["S_P"])},
            "Hot": round1(b["Hot"]),
            "C": round1(b["C"]),
            "confirm": b["confirm"],
            "hotPct": round1(b["hotPct"]),
            "state": b["state"],
            "stateTone": b["stateTone"],
            "cluster": (
                {**b["cluster"], "primaryId": b["cluster"]["primaryId"]} if b["cluster"] else None
            ),
            "metrics": {
                "R5": round1(b["R5"] * 100),
                "R10": round1(b["R10"] * 100),
                "R20": round1(b["R20"] * 100),
                "E5": round1(b["E5"] * 100),
                "E10": round1(b["E10"] * 100),
                "E20": round1(b["E20"] * 100),
                "Eadj5": round1(b["Eadj5"] * 100),
                "AE5": round1(b["AE5"] * 100),
                "Nplus": b["Nplus"],
                "VP": b["VP"],
                "Brel5": round1(b["Brel5"] * 100),
                "Brel20": round1(b["Brel20"] * 100),
                "Babs5": round1(b["Babs5"] * 100),
                "Babs20": round1(b["Babs20"] * 100),
                "BMA20": round1(b["BMA20"] * 100),
                "BNHL20": round1(b["BNHL20"] * 100),
                "Dw5": round1(b["Dw5"] * 100),
                "EexK": round1(b["EexK"] * 100),
                "Ltop3": round1(b["Ltop3"] * 100),
                "v": round1(b["v"] * 100),
                "dv": round1(b["dv"] * 100),
                "dv1": round1(b["dv1"] * 100),
                "Pvhist": round1(b["Pvhist"]),
                "LFB5": round1(b["LFB5"] * 100),
                "ZTShare": round1(b["ZTShare"] * 100) if finite(b["ZTShare"]) else None,
                "PR": round1(b["PR"] * 100) if finite(b["PR"]) else None,
                "ZB": round1(b["ZB"] * 100) if finite(b["ZB"]) else None,
                "Premium": round1(b["Premium"]) if finite(b["Premium"]) else None,
                "H": b["H"],
                "Relay": round1(b["Relay"]) if finite(b["Relay"]) else None,
                "S_Lgen": round1(b["S_Lgen"]),
                "RS_cs": round1(b["RS_cs"]),
                "TopFreq10": round1(b["TopFreq10"]),
                "TopFreq20": round1(b["TopFreq20"]),
                "RunLen": b["RunLen"],
                "Consist": round1(b["Consist"] * 100),
                "Slope": round1(b["Slope"]) if finite(b["Slope"]) else None,
                "RSW": round1(b["RSW"]),
                "DEV": round1(b["DEV"] * 100),
                "EcoRisk": round1(b["EcoRisk"]) if finite(b["EcoRisk"]) else None,
                "DIV": round1(b["DIV"] * 100),
                "DPV": b["DPV"],
                "Rb5": round1(b["Rb5"] * 100),
                "rsw": round1(b["RSW"]),
                "AE5_rank": round1(b["AE5"]),
                "A_E5": round1(b["AE5"] * 100),
                "EexK_raw": round1(b["EexK"] * 100),
                "PR_raw": round1(b["PR"] * 100) if finite(b["PR"]) else None,
                "Premium_raw": round1(b["Premium"]) if finite(b["Premium"]) else None,
                "Nplus_raw": b["Nplus"],
                "DPV_raw": b["DPV"],
                "S_P": round1(b["S_P"]),
                "S_C": round1(b["C"]),
                "S_L": round1(b["S_L"]),
            },
            "leaders": b["leaders"],
            "e5History": [round1(x * 100) if finite(x) else None for x in b["e5_hist"][-20:]],
            "news": {"status": "pending", "tone": None, "attention": None, "breadth": None},
            "indicators": b["indicators"],
        }
        baskets_out.append(o)

    notes = [
        "数据源：Tushare Pro；行业采用申万一级/二级（index_member_all，按纳入/剔除日期重建时点成分）；概念采用东方财富概念（dc_index / dc_member）。",
        "样本：沪深 A 股（不含北交所）；涨跌停/炸板使用 limit_list_d，其他指标包含 ST；未单独剔除上市首日。",
        "基准：全 A 等权为主基准；E^adj 使用全 A 自由流通市值加权基准近似，并非严格行业/风格匹配。",
        f"历史：{len(dates)} 个交易日；概念最近 {len(recent_dates)} 个交易日使用每日成分快照；P_vhist 的 250 日历史对概念采用当前成分回看，存在成分漂移/前视限制；行业使用 PIT。",
        f"概念池：已剔除明显的行情筛选器、持仓统计与纯风格标签；剩余 {len(groups['concept'])} 个题材按成分交并比 ≥0.5 聚类，默认只显示簇主。",
        "新闻层：V1.1 第 7 类 12 项未接入；Tushare 10000 档不含外部新闻、公告、研报权限；本看板仅计算第 1–6 类核心指标。",
        "互动调整：权重、阈值、成员数、主题簇主显示与筛选只影响浏览器端排序与状态，不回写服务器，也不改变原始分项得分。",
        f"抓取统计：{meta.get('stats', {}).get('calls', '—')} 次 Tushare 调用、{meta.get('stats', {}).get('retries', '—')} 次重试；原始快照保存在本地 data/cache/，不进入前端。",
    ]
    payload = {
        "version": "V1.1-core43",
        "mode": "live",
        "asOf": f"{asof[:4]}-{asof[4:6]}-{asof[6:8]}",
        "horizon": "5–20个交易日",
        "generatedAt": datetime.now(SHANGHAI).isoformat(),
        "heroNote": f"Tushare Pro 日频数据 · 数据截至 {asof[:4]}-{asof[4:6]}-{asof[6:8]} · 核心 43 项 · 5–20 日窗口 · 第 7 类新闻层预留",
        "weights": DEFAULT_WEIGHTS,
        "thresholds": DEFAULT_THRESHOLDS,
        "minMembers": MIN_MEMBERS,
        "defaultType": "concept",
        "types": type_counts,
        "categoryMeta": CAT_META,
        "baskets": baskets_out,
        "newsStatus": {
            "status": "pending_external",
            "title": "7日新闻冲击",
            "items": 12,
            "note": "需外部新闻/公告/研报与标注管线；当前仅预留展示位，不计入 Hot。",
        },
        "dataStatus": {
            "source": "Tushare Pro",
            "modeLabel": "Tushare 实盘",
            "version": "V1.1-core43",
            "notes": notes,
            "universeCounts": {tm["key"]: tm["count"] for tm in type_counts},
            "rawStats": meta.get("stats", {}),
            "historyDays": len(dates),
            "recentDays": len(recent_dates),
            "startDate": f"{dates[0][:4]}-{dates[0][4:6]}-{dates[0][6:8]}",
            "endDate": f"{asof[:4]}-{asof[4:6]}-{asof[6:8]}",
            "newsLayerConnected": False,
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[compute] wrote {out_path} size={out_path.stat().st_size/1024/1024:.2f}MB")
    print(f"[compute] baskets={len(baskets_out)} types={[(t['key'], t['count']) for t in type_counts]}")
    print(f"[compute] asOf={asof} start={dates[0]} history={len(dates)} recent={len(recent_dates)}")


def derive_state(b, thresholds):
    if b["confirm"] and b["C"] >= thresholds["C"]:
        return "高潮 / 拥挤", "risk"
    if b["confirm"]:
        return "确认热点", "good"
    if b["DPV"] == 1 and finite(b["E5"]) and b["E5"] < 0 and b["S_R"] < 50 and b["S_B"] < 40:
        return "退潮观察", "risk"
    if b["S_R"] >= thresholds["R"] and (b["S_B"] < thresholds["B"] or not finite(b["EexK"]) or b["EexK"] <= 0):
        return "龙头 / 单票拉动", "warn"
    if finite(b["E5"]) and b["E5"] > 0 and finite(b["Rb5"]) and b["Rb5"] <= 0:
        return "防御型相对强势", "cool"
    if b["hotPct"] >= 80 or b["S_R"] >= thresholds["R"]:
        return "观察 / 升温", "warm"
    return "落后 / 非热点", "neutral"


def build_indicators(b):
    q = b.get("q", {})
    out = []

    def add(id_, cat, name, value, pct, signal, tone, note, theme_only=False):
        if theme_only and b["type"] != "concept":
            out.append(
                {
                    "id": id_,
                    "cat": cat,
                    "name": name,
                    "value": "—",
                    "pct": 50,
                    "signal": "仅题材",
                    "tone": "neutral",
                    "note": note,
                    "themeOnly": True,
                    "applicable": False,
                }
            )
            return
        p = clamp(float(pct)) if finite(pct) else 50.0
        out.append(
            {
                "id": id_,
                "cat": cat,
                "name": name,
                "value": value,
                "pct": round(p),
                "signal": signal,
                "tone": tone,
                "note": note,
                "themeOnly": theme_only,
                "applicable": True,
            }
        )

    def positive(p, high, low, mid="中性", high_tone="warm", mid_tone="neutral", low_tone="cool"):
        p = clamp(p)
        if p >= 70:
            return high_tone, high
        if p >= 45:
            return mid_tone, mid
        return low_tone, low

    def risk(p, high="高位风险", low="低位", mid="中性"):
        p = clamp(p)
        if p >= 80:
            return "risk", high
        if p >= 60:
            return "warn", "偏高"
        if p <= 30:
            return "good", low
        return "neutral", mid

    # 1 相对强度
    p = q.get("E20", 50)
    tone, sig = positive(p, "偏强", "偏弱")
    add("1.1", "relative", "多周期累计收益", f"5日 {fmt_pct(b['R5'],1)} · 20日 {fmt_pct(b['R20'],1)}", p, sig, tone, "相对基准的原始收益底色；用于判断进攻/防御，不单独决定热度。")
    p = (q.get("E5", 50) + q.get("E10", 50) + q.get("E20", 50)) / 3.0
    tone, sig = positive(p, "超额占优", "相对落后", high_tone="hot")
    add("1.2", "relative", "相对基准超额收益", f"5日 {fmt_pct(b['E5'],1)} · 20日 {fmt_pct(b['E20'],1)}", p, sig, tone, "相对全A等权基准的超额；正超额窗口数进入确认条件。")
    p = q.get("Eadj5", 50)
    tone, sig = positive(p, "超额仍在", "更像市值基准", high_tone="good")
    add("1.3", "relative", "风格/行业匹配超额", f"5日 {fmt_pct(b['Eadj5'],1)}", p, sig, tone, "用全A自由流通市值加权基准近似；并非严格行业/风格匹配，作为稳健性参考。")
    p = q.get("AE5", 50)
    tone, sig = ("warm", "超额升温") if finite(b["AE5"]) and b["AE5"] > 0 else ("cool", "超额放缓")
    add("1.4", "relative", "超额收益加速度", f"5日变化 {fmt_pct(b['AE5'],1)}", p, sig, tone, "当前5日超额相对5日前的变化；升温与短线过热共用同一观察值。")
    p = float(b.get("Nplus", 0)) / 3.0 * 100.0
    tone = "warm" if b["Nplus"] >= 2 else "cool"
    add("1.5", "relative", "正超额窗口数", f"{b['Nplus']} / 3", p, "多窗口同向" if b["Nplus"] >= 2 else "同向性不足", tone, "5/10/20日窗口中有几个取得正超额；至少2个才满足确认条件。")
    p = b["S_R"]
    tone, sig = positive(p, "显著偏强", "显著偏弱", high_tone="hot")
    add("1.6", "relative", "相对强度综合分", fmt_num(p,1), p, sig, tone, "0.40·Q(E5)+0.35·Q(E10)+0.25·Q(E20)，同类横截面分位。")
    if b["E5"] > 0 and b["R5"] > 0:
        value, tone, sig = "进攻型强势", "warm", "绝对收益 + 超额为正"
    elif b["E5"] > 0:
        value, tone, sig = "防御型相对强势", "cool", "相对抗跌 / 绝对收益非正"
    else:
        value, tone, sig = "落后 / 非进攻", "neutral", "未取得正超额"
    add("1.7", "relative", "进攻/防御标记", value, 50, sig, tone, "区分绝对上涨下的进攻型热点与下跌市场中的相对抗跌。")

    # 2 参与广度
    p = (q.get("Brel5", 50) + q.get("Brel20", 50)) / 2.0
    tone, sig = positive(p, "扩散", "收缩", high_tone="good", low_tone="cool")
    add("2.1", "breadth", "相对上涨广度", f"5日 {fmt_ratio_pct(b['Brel5']*100,0,False)} · 20日 {fmt_ratio_pct(b['Brel20']*100,0,False)}", p, sig, tone, "近5/20日中跑赢市场的成分股占比。")
    p = (q.get("Babs5", 50) + q.get("Babs20", 50)) / 2.0
    tone, sig = positive(p, "赚钱面广", "赚钱面窄", high_tone="good")
    add("2.2", "breadth", "绝对上涨广度", f"5日 {fmt_ratio_pct(b['Babs5']*100,0,False)} · 20日 {fmt_ratio_pct(b['Babs20']*100,0,False)}", p, sig, tone, "近5/20日取得正收益的成分股占比；与相对广度联读可区分普涨与抗跌。")
    p = q.get("BMA20", 50)
    tone, sig = positive(p, "均线扩散", "均线收缩", high_tone="good")
    add("2.3", "breadth", "均线之上广度", fmt_ratio_pct(b["BMA20"]*100,0,False), p, sig, tone, "复权收盘价高于20日均线的成分股占比。")
    p = q.get("BNHL20", 50)
    tone, sig = positive(p, "新高占优", "新低占优", high_tone="warm")
    add("2.4", "breadth", "新高新低净广度", fmt_pct(b["BNHL20"],0), p, sig, tone, "20日创新高占比 − 创新低占比；正值表示趋势领导力占优。")
    p = q.get("Dw5", 50)
    tone, sig = positive(p, "等权更强", "市值权重更强", mid="均衡", high_tone="warm")
    add("2.5", "breadth", "等权与市值加权收益差", fmt_pct(b["Dw5"],1), p, sig, tone, "5日等权收益 − 自由流通市值加权收益；识别中小盘扩散或权重股拉动。")
    p = q.get("EexK", 50)
    tone, sig = positive(p, "头部剔除后仍正", "依赖头部", high_tone="good")
    add("2.6", "breadth", "剔除头部贡献后的残余超额", fmt_pct(b["EexK"],1), p, sig, tone, "剔除贡献最大1–3只后的5日等权超额；>0才说明不只是单票行情。")
    p = b["S_B"]
    tone, sig = positive(p, "扩散健康", "扩散收缩", high_tone="good")
    add("2.7", "breadth", "广度综合分（扩散健康）", fmt_num(p,1), p, sig, tone, "相对广度、均线之上、残余超额、新高新低合成的扩散健康度。")

    # 3 成交与关注
    p = q.get("v", 50)
    tone, sig = positive(p, "关注度高", "关注度低", high_tone="warm")
    add("3.1", "attention", "成交额占比", fmt_ratio_pct(b["v"]*100,2,False), p, sig, tone, "该板块成交额 / 全市场A股成交额；概念按唯一成分股计算。")
    p = q.get("dv", 50)
    tone, sig = positive(p, "成交升温", "成交降温", high_tone="warm")
    add("3.2", "attention", "成交占比变化（5日对20日）", fmt_pct(b["dv"],1), p, sig, tone, "近5日平均成交占比相对近20日的抬升幅度；配合E>0才是量价同向。")
    p = q.get("dv1", 50)
    tone, sig = positive(p, "单日脉冲", "单日降温", high_tone="warm")
    add("3.3", "attention", "单日成交占比冲击", fmt_pct(b["dv1"],1), p, sig, tone, "当日成交占比相对前20日均值的变化；单日冲击只作脉冲观察。")
    p = b["Pvhist"]
    tone, sig = risk(p, "历史高拥挤", "历史低位")
    add("3.4", "attention", "成交占比历史分位", fmt_num(p,0), p, sig, tone, "当前成交占比在过去250个交易日自身分布中的分位；越高越接近历史高关注/高拥挤。")
    p = 100 if b["VP"] == 1 else 0
    add("3.5", "attention", "量价配合标记", "量价共振" if b["VP"] else "未共振", p, "E(5)>0 且成交占比上升" if b["VP"] else "价格或成交未同向", "good" if b["VP"] else "neutral", "二元条件：5日正超额 + 5/20日成交占比上升。")
    p = q.get("LFB5", 50)
    tone, sig = positive(p, "大单净流入", "大单净流出", high_tone="warm")
    add("3.6", "attention", "大单净流入占比", fmt_pct(b["LFB5"],1), p, sig, tone, "近5日超大单+大单净额 / 成交额；数据商分类，仅作辅助。")
    p = b["S_A"]
    tone, sig = positive(p, "关注度高", "关注度低", high_tone="warm")
    add("3.7", "attention", "成交关注度得分", fmt_num(p,1), p, sig, tone, "0.50·Q(Δv)+0.30·Q(v)+0.20·Q(LFB5) 的同类横截面分位。")

    # 4 龙头与接力
    p = q.get("Ltop3", 50)
    tone, sig = positive(p, "头部强势", "头部不强", high_tone="warm")
    add("4.1", "leadership", "个股相对超额", f"Top3均值 {fmt_pct(b['Ltop3'],1)}", p, sig, tone, "成分股相对市场的5日超额；龙头按事前规则观察，不以当日涨幅反推。")
    p = q.get("Ltop3", 50)
    tone, sig = positive(p, "龙头突出", "龙头不强", high_tone="warm")
    add("4.2", "leadership", "龙头强度", fmt_pct(b["Ltop3"],1), p, sig, tone, "头部1–3只成分股相对基准的5日超额均值；需有跟随才有意义。")
    p = b["S_Lgen"]
    tone, sig = positive(p, "龙头突出", "龙头不强", high_tone="warm")
    add("4.3", "leadership", "通用龙头得分", fmt_num(p,1), p, sig, tone, "龙头强度在同类中的横截面分位；只衡量存在度。")
    for id_, name, raw_key, pct_key, fmt_, note_ in (
        ("4.4", "涨停覆盖率", "ZTShare", "ZTShare", lambda v: fmt_ratio_pct(v*100,1,False), "板块内涨停家数 / 有效成分数；仅短线题材模块启用。"),
        ("4.5", "晋级率", "PR", "PR", lambda v: fmt_ratio_pct(v*100,1,False), "昨日涨停成分中今日继续涨停的比例；无昨日涨停则缺失。"),
        ("4.6", "炸板率", "ZB", "invZB", lambda v: fmt_ratio_pct(v*100,1,False), "炸板家数 / (涨停+炸板)；越高分歧越大，方向为反向。"),
        ("4.7", "昨日涨停溢价", "Premium", "Premium", lambda v: fmt_pct(v/100,2), "昨日涨停成分股今日平均涨跌幅；<0代表接力亏钱。"),
    ):
        raw_value = b.get(raw_key)
        if raw_value is None or not finite(raw_value):
            if b["type"] == "concept":
                add(id_, "leadership", name, "—", 50, "无样本", "neutral", note_, theme_only=True)
            else:
                add(id_, "leadership", name, "—", 50, "仅题材", "neutral", note_, theme_only=True)
            continue
        p = q.get(pct_key, 50)
        if id_ == "4.6":
            tone, sig = positive(p, "封板环境好", "炸板偏高", high_tone="good")
        elif id_ == "4.7":
            tone, sig = positive(p, "正溢价", "负溢价", high_tone="warm")
        else:
            tone, sig = positive(p, "接力活跃", "接力偏弱", high_tone="warm")
        add(id_, "leadership", name, fmt_(raw_value), p, sig, tone, note_, theme_only=True)
    relay = b.get("Relay")
    if relay is not None and finite(relay):
        tone, sig = positive(relay, "接力健康", "接力偏弱", high_tone="warm")
        add("4.8", "leadership", "题材接力得分", fmt_num(relay,1), relay, sig, tone, "涨停覆盖、晋级、封板、昨日溢价的横截面分位合成；仅题材启用。", theme_only=True)
    else:
        add("4.8", "leadership", "题材接力得分", "—", 50, "无涨停生态", "neutral", "当前无涨停相关样本，S^L 退化使用通用龙头得分。", theme_only=True)
    p = b["S_L"]
    tone, sig = positive(p, "龙头活跃", "龙头偏弱", high_tone="warm")
    add("4.9", "leadership", "龙头综合得分", fmt_num(p,1), p, sig, tone, "行业：通用龙头；题材：通用龙头与接力得分等权混合。")

    # 5 持续性
    p = b["RS_cs"]
    tone, sig = positive(p, "当前强势", "当前不强", high_tone="warm")
    add("5.1", "persistence", "相对强度横截面分位序列", fmt_num(p,1), p, sig, tone, "由当前及历史5日超额逐日横截面排序得到的相对强度分位；当前值展示。")
    p = (b["TopFreq10"] + b["TopFreq20"]) / 2.0
    tone, sig = positive(p, "频繁强势", "强势较少", high_tone="good")
    add("5.2", "persistence", "强势出现频率", f"10日 {fmt_num(b['TopFreq10'],0, '%')} · 20日 {fmt_num(b['TopFreq20'],0,'%')}", p, sig, tone, "过去10/20日中处于同类前20%的交易日占比（按有效交易日）。")
    p = q.get("RunLen", 50)
    tone, sig = positive(p, "连续强势", "连续不足", high_tone="good")
    add("5.3", "persistence", "连续强势天数", f"{b['RunLen']}日", p, sig, tone, "截至当前的连续同类前20%交易日数。")
    p = b["Consist"] * 100
    tone, sig = positive(p, "多窗口同向", "同向不足", high_tone="good")
    add("5.4", "persistence", "多窗口同向性", f"{int(round(b['Consist']*3))} / 3", p, sig, tone, "5/10/20日中取得正超额的窗口比例。")
    p = q.get("Slope", 50)
    if finite(b["Slope"]):
        tone, sig = ("warm", "排名升温") if b["Slope"] > 0 else ("cool", "排名降温")
    else:
        tone, sig = "neutral", "历史不足"
    add("5.5", "persistence", "相对强度排名变化", fmt_num(b["Slope"],1) if finite(b["Slope"]) else "—", p, sig, tone, "当前相对强度分位 − 5个交易日前的分位。")
    p = b["S_P"]
    tone, sig = positive(p, "持续性强", "持续性弱", high_tone="good")
    add("5.6", "persistence", "持续性得分", fmt_num(p,1), p, sig, tone, "强势出现频率、连续强势、多窗口同向性的加权合成。")

    # 6 拥挤与风险
    p = q.get("RSW", 50)
    tone, sig = positive(p, "相对强", "相对弱", high_tone="warm")
    add("6.1", "risk", "相对强弱曲线", fmt_num(b["RSW"],3), p, sig, tone, "近期相对基准的累计财富比；用于计算相对强度偏离度。")
    p = q.get("DEV", 50)
    tone, sig = risk(p, "短线拉伸", "回归中枢")
    add("6.2", "risk", "相对强度偏离度", fmt_pct(b["DEV"],1), p, sig, tone, "RSW 相对自身20日均值的偏离；越高短期越拉伸。")
    add("6.3", "risk", "最高连板高度", f"{b['H']}板" if b["H"] else "—", q.get("H", 50), "情绪高潮观察" if b["H"] else "无涨停", "risk" if b["H"] >= 4 else "neutral", "仅题材短线：最高连板数、炸板/晋级/溢价共同判断情绪高潮。", theme_only=True)
    if b["type"] == "concept":
        p = b["EcoRisk"]
        tone, sig = risk(p, "生态恶化", "生态健康")
        add("6.4", "risk", "短线生态恶化得分", fmt_num(p,1), p, sig, tone, "连板高度、炸板率、低晋级率、负溢价的分位合成；仅题材启用。", theme_only=True)
    else:
        add("6.4", "risk", "短线生态恶化得分", "—", 50, "仅题材", "neutral", "仅题材短线模块启用；行业拥挤风险 C 已自动剔除该分量。", theme_only=True)
    p = q.get("DIV", 50)
    tone, sig = risk(p, "价格强、广度弱", "未见背离")
    add("6.5", "risk", "价格—广度背离", fmt_pct(b["DIV"],1), p, sig, tone, "20日超额仍为正但近5日相对广度回落；只是风险提示，不是卖出信号。")
    add("6.6", "risk", "放量滞涨/下跌标记", "放量弱化" if b["DPV"] else "未触发", 100 if b["DPV"] else 0, "E5<0 且成交占比上升" if b["DPV"] else "量价未背离", "risk" if b["DPV"] else "neutral", "成交占比上升而5日相对价格走弱；可能是分歧或派发。")
    p = b["C"]
    tone, sig = risk(p, "拥挤警戒", "拥挤低位")
    add("6.7", "risk", "拥挤风险综合分", fmt_num(p,1), p, sig, tone, "成交占比历史分位、加速度、偏离度、生态/背离风险的分位合成；不是下跌概率。")
    return out


if __name__ == "__main__":
    main()
