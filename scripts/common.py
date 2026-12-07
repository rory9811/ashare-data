"""两个市场共用的计算和输出。

每只证券一行，列的含义见 README。所有数字都由这里的代码从复权收盘价算出，
账本只引用，不手算。

三个期限（判断方向和强弱用）：
  短期 = 近 13 周（约一个季度），中期 = 近 26 周（约半年），长期 = 近 52 周（约一年）。
  每个期限看两件事：自身涨还是跌（方向），涨跌比大盘多还是少（强弱）。
  再按三个期限的组合给一个标签，方向和强弱用同一套规则：
    三个期限一致                        上涨／下跌        强／弱
    长期和中期一致，只有短期反向          上涨中回调／下跌中反弹  强中回落／弱中反弹
    中期和短期一致，和长期相反（刚转向）  转跌／转涨        转弱／转强
    长期和短期一致，中期相反              震荡              反复
    任一期限数据不够                      数据不足          数据不足
  "上涨、上涨中回调、转涨"三种的中期都在涨，而且三个期限里至少两个在涨；"下跌、下跌中反弹、转跌"反之。
  近 1 周、近 4 周只是近况，不进标签：几周的走势常被一次事件左右（A 股的一个月反转效应尤其强）。
  强弱只对股票类资产有意义（比大盘是为了去掉整个股市的涨跌）。利率、商品、汇率、波动率（美股 ^VIX）
  这几类行的强弱写"不适用"；跟踪债券、商品、汇率的 ETF 程序分不出来，由账本规则处理。
  利率行（美股 ^TNX，数值就是收益率，单位 %）的涨跌是收益率变动的百分点（+0.25 = 上升 25 个基点），
  不是百分比，也不算相对大盘。
涨跌幅按日历日算，以数据集的最新交易日为终点：1 周 = 7 天、4 周 = 28 天、13 周 = 91 天、
26 周 = 182 天、52 周 = 364 天，起点取那一天或之前最后一个收盘价。停牌的股票用停牌前的收盘价当现价。
相对大盘 = 同期涨跌幅 − 基准（美股 SPY，A 股沪深 300）的同期涨跌幅，单位是百分点。

多年位置（背景，不进标签）：用约十年的月收盘价——
  chg_3y、chg_5y    近 3 年、5 年涨跌（%），rel_3y、rel_5y 是相对大盘（百分点）；
  pos_5y、pos_10y   现价在近 5 年、10 年月收盘区间里的位置（0 = 最低，100 = 最高）；
  from_high_10y     距近 10 年最高月收盘（%）；
  months            近 10 年里有多少个完整月份的数据（不足 120 说明上市不满十年，以上几项只覆盖这么长）。
  少于 36 个月的不算这几项。

流动性：amt_20d 是近 20 个交易日的日均成交额（当地货币）；amt_pct 是它在本市场全部股票里的
分位（0–100，越大越活跃，只给股票算，ETF、指数、期货留空）。账本用它给代表股设门槛（门槛
写在账本规则里）：成交稀少的股票价格噪音大、数据也最容易缺失；用分位而不用固定金额，是为了不随市场冷热失效。
ma50、ma200 是 50 日和 200 日均线，留作参考（画图程序的 10 周、40 周均线与它们大致对应）。

另出两年周线和十年月线，供画图和读价格结构：
  history_w.csv       每行一个代码，每列一周，值是那一周最后一个交易日的复权收盘价，
                      列名写那一周的周五日期（一次取很多代码时用）；
  ohlcv/<代码>.csv    每个代码一个文件，每周一行：开、高、低、收（复权）和成交额
                      （A 股是成交额，美股是每日收盘价×成交量之和，单位都是当地货币）；
  monthly/<代码>.csv  每个代码一个文件，每月一行：月份和复权月收盘价，约十年；最后一行是本月至今
                      （收盘取最新交易日）。
  文件名里除字母、数字、点、横线以外的字符换成下划线（^GSPC → _GSPC）。
成交额不受拆股、送转影响，前后可比；成交量（股数）会被拆股改变，所以不用。
"""

import bisect
import calendar
import csv
import datetime as dt
import json
import os
import re
import shutil

FIELDS = ["code", "name", "kind", "date", "close", "ma50", "ma200", "trend", "strength",
          "chg_1w", "chg_4w", "chg_13w", "chg_26w", "chg_52w",
          "rel_1w", "rel_4w", "rel_13w", "rel_26w", "rel_52w",
          "high_250", "pct_from_high",
          "chg_3y", "chg_5y", "rel_3y", "rel_5y", "pos_5y", "pos_10y", "from_high_10y", "months",
          "amt_20d", "amt_pct"]
RECENT = {"1w": 7, "4w": 28}                       # 近况：不进标签
HORIZONS = {"13w": 91, "26w": 182, "52w": 364}     # 短期、中期、长期（日历日）
YEARS = {"3y": 3, "5y": 5}
WINDOW_KEYS = list(RECENT) + list(HORIZONS) + list(YEARS)
DIRECTION_WORDS = ("上涨", "上涨中回调", "转跌", "下跌", "下跌中反弹", "转涨", "震荡")
STRENGTH_WORDS = ("强", "强中回落", "转弱", "弱", "弱中反弹", "转强", "反复")
NO_STRENGTH_KINDS = {"利率", "商品", "汇率", "波动率"}
RATE_KINDS = {"利率"}
MIN_MONTHS = 36
HISTORY_WEEKS = 104
HISTORY_MONTHS = 120


def combine(long, mid, short, words):
    """按长期、中期、短期的正负给标签（words 见 DIRECTION_WORDS、STRENGTH_WORDS）。0 算正。"""
    if long is None or mid is None or short is None:
        return "数据不足"
    lo, md, sh = long >= 0, mid >= 0, short >= 0
    if lo == md == sh:
        return words[0] if lo else words[3]
    if lo == md:
        return words[1] if lo else words[4]
    if md == sh:
        return words[2] if lo else words[5]
    return words[6]


def _day(s):
    return dt.date.fromisoformat(s)


def years_before(day, n):
    try:
        return day.replace(year=day.year - n)
    except ValueError:  # 2 月 29 日
        return day.replace(year=day.year - n, day=28)


def close_on_or_before(dates, closes, day):
    """day 那天或之前最后一个收盘价；数据从 day 之后才开始时返回 None。"""
    i = bisect.bisect_right(dates, day.isoformat()) - 1
    return closes[i] if i >= 0 else None


def move(now, base, is_rate):
    """涨跌：价格用百分比，利率用百分点差。"""
    if now is None or not base:
        return None
    return now - base if is_rate else (now / base - 1) * 100


def month_end(key):
    y, m = int(key[:4]), int(key[5:7])
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def monthly_closes(dates, closes):
    """日线压成月收盘：[(YYYY-MM, 收盘)]，按月份升序。"""
    out = {}
    for d, c in zip(dates, closes):
        if c:
            out[d[:7]] = c
    return sorted(out.items())


def completed_months(months, asof):
    """只留 asof 所在月份之前的完整月份，最多十年（120 个月，从十年前的同一个月起）。"""
    cur = asof.isoformat()[:7]
    start = years_before(asof, 10).isoformat()[:7]
    return [(k, c) for k, c in months if start <= k < cur and c]


def _r(x, nd=2):
    return "" if x is None else round(x, nd)


def long_view(close, months, asof, is_rate):
    """多年位置：近 3、5 年涨跌，近 5、10 年区间位置，距 10 年最高。months 是完整月份的月收盘。"""
    out = {"chg_3y": None, "chg_5y": None, "pos_5y": None, "pos_10y": None, "from_high_10y": None,
           "months": len(months)}
    if len(months) < MIN_MONTHS or close is None:
        return out
    for key, n in YEARS.items():
        target = years_before(asof, n)
        base = [c for k, c in months if month_end(k) <= target]
        if base:
            out["chg_" + key] = move(close, base[-1], is_rate)
    for key, n in (("pos_5y", 5), ("pos_10y", 10)):
        start = years_before(asof, n)
        vals = [c for k, c in months if month_end(k) > start] + [close]
        lo, hi = min(vals), max(vals)
        out[key] = (close - lo) / (hi - lo) * 100 if hi > lo else None
    top = max([c for _, c in months] + [close])
    out["from_high_10y"] = move(close, top, is_rate)
    return out


def summarize(code, name, kind, dates, closes, amounts=None, asof=None, months=None):
    """dates、closes、amounts（每日成交额）按日期升序；asof 是数据集的最新交易日（字符串）；
    months 是月收盘 [(YYYY-MM, 收盘)]。返回一行（dict），相对大盘、强弱和流动性分位先留空。"""
    asof = _day(asof or dates[-1])
    is_rate = kind in RATE_KINDS
    close = closes[-1]
    recent = [a for a in (amounts or [])[-20:] if a]
    ma50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else None
    ma200 = sum(closes[-200:]) / 200 if len(closes) >= 200 else None
    high = max(closes[-250:])
    row = {
        "code": code, "name": name, "kind": kind, "date": dates[-1],
        "close": _r(close, 4), "ma50": _r(ma50, 4), "ma200": _r(ma200, 4),
        "high_250": _r(high, 4),
        "pct_from_high": _r(move(close, high, is_rate)),
        "amt_20d": round(sum(recent) / len(recent)) if recent else "",
        "amt_pct": "", "strength": "",
    }
    chg = {}
    for key, days in list(RECENT.items()) + list(HORIZONS.items()):
        chg[key] = move(close, close_on_or_before(dates, closes, asof - dt.timedelta(days=days)), is_rate)
    lv = long_view(close, completed_months(months or [], asof), asof, is_rate)
    chg["3y"], chg["5y"] = lv["chg_3y"], lv["chg_5y"]
    for key in WINDOW_KEYS:
        row[f"chg_{key}"] = _r(chg[key])
        row[f"rel_{key}"] = ""
    row["trend"] = combine(chg["52w"], chg["26w"], chg["13w"], DIRECTION_WORDS)
    for key in ("pos_5y", "pos_10y"):
        row[key] = "" if lv[key] is None else round(lv[key])
    row["from_high_10y"] = _r(lv["from_high_10y"])
    row["months"] = lv["months"]
    return row


def add_relative(rows, bench_code):
    """用基准那一行的涨跌幅，给每一行算相对大盘，再按三个期限的相对强弱给强弱标签。
    利率行不算相对；利率、商品、汇率、波动率的强弱写"不适用"。基准缺失时相对列和强弱留空。"""
    bench = next((r for r in rows if r["code"] == bench_code), None)
    if bench is None:
        return False
    for r in rows:
        if r["kind"] not in RATE_KINDS:
            for key in WINDOW_KEYS:
                a, b = r[f"chg_{key}"], bench[f"chg_{key}"]
                r[f"rel_{key}"] = "" if a == "" or b == "" else round(a - b, 2)
        if r["code"] == bench_code:
            r["strength"] = "基准"
        elif r["kind"] in NO_STRENGTH_KINDS:
            r["strength"] = "不适用"
        else:
            val = lambda k: None if r[f"rel_{k}"] == "" else r[f"rel_{k}"]
            r["strength"] = combine(val("52w"), val("26w"), val("13w"), STRENGTH_WORDS)
    return True


def week_end(day):
    """某个日期所在那一周的周五（日期字符串进，日期字符串出）。"""
    d = dt.date.fromisoformat(day)
    return (d + dt.timedelta(days=4 - d.weekday())).isoformat()


def safe_name(code):
    """代码转文件名：^GSPC → _GSPC，BZ=F → BZ_F。"""
    return re.sub(r"[^A-Za-z0-9.\-]", "_", code)


def weekly_bars(dates, opens, highs, lows, closes, amounts):
    """日线压成周线：{周五日期: [开, 高, 低, 收, 成交额]}。缺的开高低用收盘价补。"""
    out = {}
    for d, o, h, l, c, a in zip(dates, opens, highs, lows, closes, amounts):
        o = o if o else c
        h = max(x for x in (h, o, c) if x)
        l = min(x for x in (l, o, c) if x)
        wk = week_end(d)
        bar = out.get(wk)
        if bar is None:
            out[wk] = [o, h, l, c, a or 0.0]
        else:
            bar[1] = max(bar[1], h)
            bar[2] = min(bar[2], l)
            bar[3] = c
            bar[4] += a or 0.0
    return out


def add_liquidity_rank(rows, kind="股票"):
    """给股票算日均成交额在全部股票里的分位（0–100）。"""
    ranked = sorted((r for r in rows if r["kind"] == kind and r["amt_20d"] != ""), key=lambda r: r["amt_20d"])
    n = len(ranked)
    for i, r in enumerate(ranked):
        r["amt_pct"] = round(100 * i / (n - 1)) if n > 1 else 100


def read_meta(out_dir):
    try:
        with open(os.path.join(out_dir, "meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def already_done(out_dir, trade_day):
    """数据已经覆盖这个交易日、成功率也达标，就不必重算。"""
    meta = read_meta(out_dir)
    return (meta.get("trade_day") == trade_day
            and meta.get("columns") == FIELDS
            and meta.get("history_format") == HISTORY_FORMAT
            and meta.get("ok", 0) >= 0.8 * max(meta.get("instruments", 1), 1))


HISTORY_FORMAT = "ohlcv-weekly-104+monthly-120"
OHLCV_FIELDS = ["week", "open", "high", "low", "close", "amount"]
MONTHLY_FIELDS = ["month", "close"]


def _weeks(trade_day):
    last = dt.date.fromisoformat(week_end(trade_day))
    return [(last - dt.timedelta(weeks=k)).isoformat() for k in range(HISTORY_WEEKS - 1, -1, -1)]


def _num(v):
    return "" if v is None else f"{v:.6g}"


def _write_history(out_dir, history, monthly, closes_now, trade_day):
    weeks = _weeks(trade_day)
    with open(os.path.join(out_dir, "history_w.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["code"] + weeks)
        for code in sorted(history):
            bars = history[code]
            values = [bars[wk][3] if wk in bars else None for wk in weeks]
            if any(v is not None for v in values):
                w.writerow([code] + [_num(v) for v in values])
    # 每次整目录重写：退市或改代码的不会留下旧文件
    folder = os.path.join(out_dir, "ohlcv")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for code, bars in history.items():
        rows = [[wk] + [_num(x) for x in bars[wk][:4]] + [f"{bars[wk][4]:.0f}"] for wk in weeks if wk in bars]
        if rows:
            with open(os.path.join(folder, safe_name(code) + ".csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(OHLCV_FIELDS)
                w.writerows(rows)
    folder = os.path.join(out_dir, "monthly")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    asof = _day(trade_day)
    for code, months in monthly.items():
        rows = [[k, _num(c)] for k, c in completed_months(months, asof)]
        if code in closes_now:
            rows.append([trade_day[:7], _num(closes_now[code])])
        if rows:
            with open(os.path.join(folder, safe_name(code) + ".csv"), "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(MONTHLY_FIELDS)
                w.writerows(rows)


def write_outputs(out_dir, rows, meta, history, monthly):
    """rows：每只一行的汇总；history：{代码: weekly_bars(...) 的结果}；monthly：{代码: [(YYYY-MM, 收盘)]}。"""
    os.makedirs(out_dir, exist_ok=True)
    rows = sorted(rows, key=lambda r: r["code"])
    with open(os.path.join(out_dir, "ma_latest.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    closes_now = {r["code"]: r["close"] for r in rows if r["close"] != ""}
    _write_history(out_dir, history, monthly, closes_now, meta["trade_day"])
    meta = dict(meta, columns=FIELDS, history_weeks=HISTORY_WEEKS, history_months=HISTORY_MONTHS,
                history_format=HISTORY_FORMAT, ohlcv_fields=OHLCV_FIELDS, monthly_fields=MONTHLY_FIELDS,
                with_monthly=sum(1 for r in rows if r["months"] >= MIN_MONTHS))
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: meta.get(k) for k in ("market", "trade_day", "instruments", "ok", "failed", "with_monthly")},
                     ensure_ascii=False))
