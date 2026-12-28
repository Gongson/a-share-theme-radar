#!/usr/bin/env python3
"""Export a self-contained static dashboard and a compact daily report."""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / "data" / "dashboard.json"
DEFAULT_PUBLIC = ROOT / "public"
DEFAULT_OUT = ROOT / "dist"
DEFAULT_SITE_URL = "https://gongson.github.io/a-share-theme-radar/"


def compact_json(data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Keep the inline JSON safe inside an HTML <script> element.
    return payload.replace("<", "\\u003c")


def export_site(data, public_dir: Path, out_dir: Path):
    template = (public_dir / "index.html").read_text(encoding="utf-8")
    css = (public_dir / "styles.css").read_text(encoding="utf-8")
    js = (public_dir / "app.js").read_text(encoding="utf-8")
    payload = compact_json(data)

    if "</style" in css.lower() or "</script" in js.lower():
        raise RuntimeError("inline CSS/JS contains a closing tag that would break the static HTML")

    style_tag = '<link rel="stylesheet" href="/styles.css" />'
    script_tag = '<script type="module" src="/app.js"></script>'
    data_tag = "__INITIAL_DATA__"
    for marker in (style_tag, script_tag, data_tag):
        if template.count(marker) != 1:
            raise RuntimeError(f"expected exactly one template marker: {marker}")

    html = template.replace(style_tag, f"<style>\n{css}\n</style>")
    html = html.replace(
        script_tag,
        "<script>window.__THEME_RADAR_STATIC__ = true;</script>\n"
        f"<script type=\"module\">\n{js}\n</script>",
    )
    html = html.replace(data_tag, payload)

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "dashboard.json").write_text(payload, encoding="utf-8")
    (out_dir / ".nojekyll").write_bytes(b"")
    return len(html.encode("utf-8")), len(payload.encode("utf-8"))


def fmt(value, digits=1):
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def fmt_pct(value, digits=1):
    if value is None:
        return "—"
    return f"{float(value):+.{digits}f}%"


def display_time(value):
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return str(value or "—")


def basket_table(items):
    rows = [
        "| 排名 | 名称 | Hot | S^R | S^B | S^A | S^P | 拥挤风险 C | 5日超额 | 状态 |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for rank, b in enumerate(items, start=1):
        s = b.get("S", {})
        metrics = b.get("metrics", {})
        name = str(b.get("name", "")).replace("|", "\\|")
        state = str(b.get("state", "")).replace("|", "\\|")
        rows.append(
            f"| {rank} | {name} | {fmt(b.get('Hot'))} | {fmt(s.get('R'))} | "
            f"{fmt(s.get('B'))} | {fmt(s.get('A'))} | {fmt(s.get('P'))} | "
            f"{fmt(b.get('C'))} | {fmt_pct(metrics.get('E5'))} | {state} |"
        )
    return "\n".join(rows)


def build_report(data, site_url):
    asof = data.get("asOf", "—")
    baskets = data.get("baskets", [])
    min_members = data.get("minMembers", 8)

    def eligible(kind, primary=False):
        items = [
            b
            for b in baskets
            if b.get("type") == kind
            and b.get("nEff", 0) >= min_members
            and (not primary or (b.get("cluster") or {}).get("primary"))
        ]
        return sorted(items, key=lambda b: b.get("Hot") if b.get("Hot") is not None else -1, reverse=True)

    concepts = eligible("concept", primary=True)[:10]
    l1 = eligible("industry_l1")[:10]
    l2 = eligible("industry_l2")[:10]
    counts = {t["key"]: t["count"] for t in data.get("types", [])}
    states = {}
    for b in baskets:
        states[b.get("state", "未知")] = states.get(b.get("state", "未知"), 0) + 1
    state_text = "；".join(f"{name} {count}" for name, count in sorted(states.items(), key=lambda x: (-x[1], x[0])))

    lines = [
        f"# 行业热点雷达日报 · {asof}",
        "",
        f"**生成时间：** {display_time(data.get('generatedAt'))}（Asia/Shanghai）  ",
        f"**在线看板：** [{site_url}]({site_url})",
        "",
        "> 自动更新：每天北京时间 07:00。日期截止规则为北京时间 21:00 后取当日，否则取前一自然日；"
        "管线随后回退到最近有日线数据的交易日，因此周末与节假日会沿用上一个交易日快照。",
        "",
        "## 今日概览",
        "",
        f"- 观察池：概念题材 {counts.get('concept', '—')} 个、申万一级 {counts.get('industry_l1', '—')} 个、"
        f"申万二级 {counts.get('industry_l2', '—')} 个；有效成分数下限 {min_members}。",
        f"- 状态分布：{state_text}。",
        f"- 指标口径：V1.1 第 1–6 类共 43 项核心指标；默认权重 "
        + " / ".join(f"{k} {data.get('weights', {}).get(k, 0):.0%}" for k in ("R", "B", "A", "L", "P"))
        + "；Hot 仅用于本系统内部排序。",
        "- 以下榜单采用默认权重与门槛；所有榜单均要求有效成分数达到下限，概念额外仅展示主题簇主。",
        "",
        "## 概念题材 Top 10",
        "",
        basket_table(concepts),
        "",
        "## 申万一级行业 Top 10",
        "",
        basket_table(l1),
        "",
        "## 申万二级行业 Top 10",
        "",
        basket_table(l2),
        "",
        "## 口径与限制",
        "",
        "- 数据源：Tushare Pro；行业使用申万 `index_member_all` 的纳入/剔除日期重建时点成分（PIT）。",
        "- 概念：东方财富 `dc_index` / `dc_member`；最近 25 个交易日使用每日成分快照。",
        "- 概念 `P_vhist` 的更长历史采用当前成分回看，存在成分漂移/前视限制；最近 25 日分项使用每日成分快照。",
        "- 主基准为全 A 等权；`E^adj` 以全 A 自由流通市值加权近似，并非严格行业或风格匹配基准。",
        "- 已剔除非题材的行情筛选器、持仓统计、风格标签与选股事件标签；概念按当前成分 Jaccard ≥ 0.5 聚类。",
        "- 新闻层：V1.1 第 7 类 12 项未接入；Tushare 10000 档不含外部新闻、公告、研报权限。"
        "新闻层不进入 Hot，本报告不展示任何虚构新闻数值。",
        "- 完整指标、参数实验室、热点矩阵与龙头股请在在线看板查看；互动调整仅作用于浏览器端，不修改服务器快照。",
        "",
        "---",
        "",
        "本报告仅用于市场结构与题材热点的量化研究，不构成投资建议、荐股或收益承诺。",
        "",
    ]
    return "\n".join(lines)


def write_report(data, report_path: Path, archive_dir: Path | None, site_url: str):
    text = build_report(data, site_url)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(text, encoding="utf-8")
    if archive_dir is not None:
        archive_dir.mkdir(parents=True, exist_ok=True)
        asof = str(data.get("asOf") or "unknown")
        (archive_dir / f"{asof}.md").write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--public", type=Path, default=DEFAULT_PUBLIC)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--archive-dir", type=Path, default=None)
    parser.add_argument("--site-url", default=DEFAULT_SITE_URL)
    args = parser.parse_args()

    data = json.loads(args.data.read_text(encoding="utf-8"))
    if data.get("mode") != "live" or not data.get("baskets"):
        raise RuntimeError("dashboard.json is not a live snapshot")
    html_size, json_size = export_site(data, args.public, args.out)
    print(f"[static] wrote {args.out / 'index.html'} ({html_size / 1024 / 1024:.2f} MB), "
          f"{args.out / 'dashboard.json'} ({json_size / 1024 / 1024:.2f} MB)")
    if args.report:
        report_size = write_report(data, args.report, args.archive_dir, args.site_url)
        print(f"[report] wrote {args.report} ({report_size} bytes)")
        if args.archive_dir:
            print(f"[report] archived {args.archive_dir / (str(data.get('asOf')) + '.md')}")


if __name__ == "__main__":
    main()
