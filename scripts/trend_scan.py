"""趋势扫描：从价格倒推主题时用的原材料。

读数据分支里的 ma_latest.csv，把三组资产按相对大盘的强弱排一遍：
  一、大类资产和主要指数（美股：指数、VIX、利率、商品、汇率；A 股：几只宽基指数）——全部列出，按类别分组；
  二、成交额最大的股票（amt_pct ≥ 95，约为本市场前 5%；A 股排除 ST）——最强、最弱各 N 只；
  三、成交最活跃的 ETF（日均成交额排在本市场 ETF 前 10%，排除杠杆、反向和期权收益类）
      ——最强、最弱各 N 只。
排序（--by）：
  all（默认）  近 13、26、52 周相对强弱各排一次名，取三个名次的平均——三个期限都强的排在最前，
               找的是已经持续一段时间的趋势；
  13w          只按近 13 周相对强弱——找刚刚转向、还没走久的（长期标签多半是“转强”“转弱”）；
  26w、52w     只按这一个期限。
每周两种都跑一遍：默认找持续的，--by 13w 找新的。
每行写方向和强弱标签（三个期限的组合，规则见 common.py 和 README）、三个期限的相对强弱、
近 4 周相对强弱（近况）、10 年区间位置和成交额分位。VIX、利率、商品、汇率不比大盘，写的是自身涨跌
（利率是收益率变动的百分点）。

它只给原材料。同一类资产（同一行业、同一种商品、同一个国家或同一种风格）一起出现在某一头，
说明可能有一股力量在推它们；是不是主题、驱动是什么、能不能持续几个季度，要去找原因、
看结构，按账本规则判断。找不到驱动的只是“现象”。
为什么这样找，见《股票价格理论手册》“驱动”一节的“从价格倒推”。

用法：
  python3 -I trend_scan.py --market us            # 自动下载最新数据，三个期限综合排序
  python3 -I trend_scan.py --market us --by 13w   # 只看近 13 周
  python3 -I trend_scan.py --market cn --top 30
  python3 -I trend_scan.py --market us --csv ma_latest.csv
只依赖标准库和 curl。
"""

import argparse
import csv
import io
import re
import subprocess
import sys

DATA_URL = "https://raw.githubusercontent.com/rory9811/ashare-data/data-{m}/{m}/ma_latest.csv"
BENCH = {"us": "SPY", "cn": "000300.SH"}
# A 股没有商品和利率行，只列宽基指数；美股按 kind 取全部大类资产
CN_INDEXES = ["000001.SH", "000300.SH", "000905.SH", "000852.SH", "399006.SZ", "000688.SH"]
MACRO_KINDS = ["指数", "波动率", "利率", "商品", "汇率"]
ABSOLUTE_KINDS = {"波动率", "利率", "商品", "汇率"}
HORIZONS = ["13w", "26w", "52w"]
BIG_STOCK_PCT = 95
ETF_TOP_SHARE = 0.10
# 杠杆、反向和期权收益类 ETF 放大或改写了标的的走势，不代表一个主题
ETF_EXCLUDE = re.compile(r"2x|3x|1\.5x|ultra|\bbull\b|\bbear\b|inverse|\bshort\b|leveraged|\bdaily\b|"
                         r"option income|yieldmax|covered call|buywrite|buffer", re.I)


def load(market, path):
    if path:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    else:
        out = subprocess.run(["curl", "-sfL", "--retry", "3", DATA_URL.format(m=market)],
                             capture_output=True, text=True)
        if out.returncode != 0 or not out.stdout.startswith("code,"):
            sys.exit(f"读不到 {DATA_URL.format(m=market)}")
        text = out.stdout
    return list(csv.DictReader(io.StringIO(text)))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt(v):
    x = num(v)
    return "   —  " if x is None else f"{x:+6.1f}"


def line(r):
    pct = r.get("amt_pct") or "—"
    pos = r.get("pos_10y") or "—"
    if r["kind"] in ABSOLUTE_KINDS:
        nums = (f"自身 13/26/52周 {fmt(r['chg_13w'])}{fmt(r['chg_26w'])}{fmt(r['chg_52w'])}  "
                f"近4周 {fmt(r['chg_4w'])}")
    else:
        nums = (f"相对 13/26/52周 {fmt(r['rel_13w'])}{fmt(r['rel_26w'])}{fmt(r['rel_52w'])}  "
                f"相对近4周 {fmt(r['rel_4w'])}")
    return (f"{r['code']:<11} {r['name'][:24]:<24} {r['trend']:<5} {r['strength']:<4} {nums}  "
            f"10年位置 {pos:>3}  成交额分位 {pct}")


def score(rows, by):
    """返回 {代码: 分数}，越大越强。all = 三个期限名次（0–1）的平均；缺某个期限的只用有的期限。"""
    keys = HORIZONS if by == "all" else [by]
    ranks = {r["code"]: [] for r in rows}
    for k in keys:
        have = sorted((r for r in rows if num(r[f"rel_{k}"]) is not None), key=lambda r: num(r[f"rel_{k}"]))
        n = len(have)
        for i, r in enumerate(have):
            ranks[r["code"]].append(i / (n - 1) if n > 1 else 0.5)
    return {c: sum(v) / len(v) for c, v in ranks.items() if v}


def ends(rows, n, by):
    s = score(rows, by)
    ranked = sorted((r for r in rows if r["code"] in s), key=lambda r: s[r["code"]])
    return ranked[::-1][:n], ranked[:n], len(ranked)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", choices=sorted(BENCH), required=True)
    ap.add_argument("--top", type=int, default=25, help="股票和 ETF 每头列几只，默认 25")
    ap.add_argument("--by", choices=["all"] + HORIZONS, default="all",
                    help="排序依据：all = 三个期限综合（默认），或只看一个期限")
    ap.add_argument("--csv", help="本地 ma_latest.csv；不给就下载")
    args = ap.parse_args()

    rows = load(args.market, args.csv)
    if "strength" not in rows[0] or "amt_pct" not in rows[0]:
        sys.exit("ma_latest.csv 还是旧格式（没有 strength 或 amt_pct 列），等数据仓库下一次计算完成后再扫描")
    # 数据日期取最多代码所在的那一天（个别停牌或数据滞后的代码日期更早）
    counts = {}
    for r in rows:
        if r["date"]:
            counts[r["date"]] = counts.get(r["date"], 0) + 1
    day = max(counts, key=counts.get) if counts else "未知"
    by_word = "近 13、26、52 周相对强弱的综合名次" if args.by == "all" else f"近 {args.by[:-1]} 周相对强弱"
    print(f"数据日期 {day}；基准 {BENCH[args.market]}；排序按{by_word}。\n"
          "相对 = 同期涨跌减去基准涨跌（百分点）。方向和强弱是三个期限的组合标签；"
          "近 4 周只是近况；10 年位置 0 = 十年最低，100 = 十年最高。")

    if args.market == "us":
        macro = [r for r in rows if r["kind"] in MACRO_KINDS]
    else:
        by_code = {r["code"]: r for r in rows}
        macro = [by_code[c] for c in CN_INDEXES if c in by_code]
    print("\n一、大类资产和主要指数（按类别；指数按相对强弱，VIX、利率、商品、汇率按自身 26 周涨跌从强到弱）")
    for kind in MACRO_KINDS:
        group = [r for r in macro if r["kind"] == kind]
        key = (lambda r: -(num(r["chg_26w"]) or 0)) if kind in ABSOLUTE_KINDS else \
              (lambda r: -score(group, args.by).get(r["code"], 0))
        for r in sorted(group, key=key):
            print("  " + line(r))

    stocks = [r for r in rows if r["kind"] == "股票" and (num(r["amt_pct"]) or 0) >= BIG_STOCK_PCT
              and not (args.market == "cn" and "ST" in r["name"].upper())]
    top, bottom, n = ends(stocks, args.top, args.by)
    print(f"\n二、成交额最大的股票（成交额分位 ≥ {BIG_STOCK_PCT}，共 {n} 只）")
    print("  最强：")
    for r in top:
        print("    " + line(r))
    print("  最弱：")
    for r in bottom:
        print("    " + line(r))

    etfs = [r for r in rows if r["kind"] == "ETF" and num(r["amt_20d"])]
    etfs.sort(key=lambda r: -num(r["amt_20d"]))
    active = [r for r in etfs[:max(1, round(len(etfs) * ETF_TOP_SHARE))] if not ETF_EXCLUDE.search(r["name"])]
    top, bottom, n = ends(active, args.top, args.by)
    print(f"\n三、成交最活跃的 ETF（日均成交额排在本市场 ETF 前 {round(ETF_TOP_SHARE * 100)}%，"
          f"去掉杠杆、反向和期权收益类后共 {n} 只；跟踪债券、商品的 ETF 和股票 ETF 一起比大盘，"
          "排在“最强”只说明比股市好）")
    print("  最强：")
    for r in top:
        print("    " + line(r))
    print("  最弱：")
    for r in bottom:
        print("    " + line(r))


if __name__ == "__main__":
    main()
