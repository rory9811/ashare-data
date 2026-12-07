"""一次性探测：baostock 月线和长日线的形状与耗时，yfinance 月线的形状与耗时。跑完删除。"""
import sys, time, datetime as dt

def bs_probe():
    import baostock as bs
    bs.login()
    def q(code, start, freq):
        t = time.time()
        rs = bs.query_history_k_data_plus(code, "date,open,high,low,close,amount", start_date=start,
                                          end_date="2026-12-05", frequency=freq, adjustflag="2")
        rows = []
        while rs.error_code == "0" and rs.next():
            rows.append(rs.get_row_data())
        return rows, time.time() - t, rs.error_code
    for code in ["sh.600519", "sh.000300", "sz.399006", "sh.510300", "sh.518880", "sz.159915", "sh.511260", "sh.512400"]:
        m, tm, em = q(code, "2016-01-01", "m")
        d10, td10, _ = q(code, "2016-01-01", "d")
        d2, td2, _ = q(code, "2024-11-05", "d")
        print(f"{code}: monthly {len(m)} rows {tm:.2f}s err {em} first {m[:1]} last {m[-2:]} | "
              f"daily10y {len(d10)} {td10:.2f}s | daily2y {len(d2)} {td2:.2f}s", flush=True)
        # 月线收盘价跳变（ETF 拆分会造成）
        cl = [float(r[4]) for r in m if r[4]]
        jumps = [(m[i][0], round(cl[i] / cl[i - 1], 2)) for i in range(1, len(cl)) if cl[i] / cl[i - 1] > 1.35 or cl[i] / cl[i - 1] < 1 / 1.35]
        print("   monthly jumps", jumps[:6], flush=True)
    rs = bs.query_stock_basic()
    codes = []
    while rs.next():
        r = rs.get_row_data()
        if r[4] == "1" and r[5] == "1":
            codes.append(r[0])
    sample = codes[::300][:20]
    for freq, start in (("m", "2016-01-01"), ("d", "2024-11-05"), ("d", "2016-01-01")):
        t = time.time()
        n = 0
        for c in sample:
            rows, _, _ = q(c, start, freq)
            n += len(rows)
        print(f"timing {freq} from {start}: {len(sample)} stocks {time.time() - t:.1f}s, {n} rows", flush=True)
    bs.logout()

def yf_probe():
    import yfinance as yf
    t = time.time()
    df = yf.download(["SPY", "^TNX", "GC=F", "CRWV", "BRK-B", "UUP", "DX-Y.NYB"], period="10y", interval="1mo",
                     auto_adjust=True, group_by="ticker", threads=True, progress=False)
    print("yf monthly 7 tickers", round(time.time() - t, 1), "s")
    for tk in ["SPY", "^TNX", "CRWV", "DX-Y.NYB"]:
        sub = df[tk].dropna(subset=["Close"])
        print(tk, len(sub), list(sub.index[:2].strftime("%Y-%m-%d")), list(sub.index[-3:].strftime("%Y-%m-%d")),
              [round(x, 2) for x in sub["Close"].values[-3:]])
    import urllib.request
    txt = urllib.request.urlopen(urllib.request.Request("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt",
                                 headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read().decode()
    syms = [l.split("|")[0] for l in txt.splitlines()[1:200] if l and "|" in l][:100]
    t = time.time()
    df = yf.download(syms, period="10y", interval="1mo", auto_adjust=True, group_by="ticker", threads=True, progress=False)
    print("yf monthly chunk of", len(syms), round(time.time() - t, 1), "s")
    t = time.time()
    df = yf.download(syms, period="2y", interval="1d", auto_adjust=True, group_by="ticker", threads=True, progress=False)
    print("yf daily 2y chunk of", len(syms), round(time.time() - t, 1), "s")

if __name__ == "__main__":
    bs_probe() if sys.argv[1] == "bs" else yf_probe()
