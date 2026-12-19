"""宏观驱动投资决策看板 v11（仅美国）

按《REVIEW_宏观驱动投资决策框架_修改意见.md》重建：
- 数据：FRED API（有 key 时宏观月度序列取 ALFRED 首发值）+ 发布滞后平移；美联储 EBP；纽约联储 HLW r* 与产出缺口；
  美国财政部收益率、BLS CPI 交叉核验；yfinance 资产价格。
- 模块一：增长/通胀合成 + 历史分位死区 + 滞后确认（hysteresis）+ 象限概率。
- 模块二：泰勒规则政策缺口（HLW r*、核心 PCE、失业缺口），按历史分位打分。
- 模块三：近端远期利差（近似）、EBP、实际利率、美元，全部历史分位化。
- 模块四：象限条件收益（收缩估计）+ 时间序列动量，权重由滚动 IC 决定；股债相关性监控。
- 利率状态：统计跳跃模型（jump penalty），与旧 0.25 阈值规则比较持续性。
- 模块六/七：风险平价 SAA（Ledoit-Wolf 协方差）+ 受限 TAA + 波动率目标 + 回撤控制 + 再平衡阈值与成本。
- 验证层：walk-forward 回测、基准对比、CSCV 回测过拟合概率（PBO）。
输出 public/data.json。
"""
import itertools
import warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import norm, spearmanr

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "public" / "data.json"
DEVCACHE = ROOT / ".devcache"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
FRED_KEY = os.environ.get("FRED_API_KEY", "").strip()
AUDIT, CROSS = [], []

# 序列：名称、发布滞后（月，参考期之后多少个月月末可用）、是否取首发值
MACRO = {
    "CFNAI": ("芝加哥联储全国活动指数", 1, True),
    "INDPRO": ("工业生产指数", 1, True),
    "PAYEMS": ("非农就业人数", 1, True),
    "W875RX1": ("实际个人收入(剔除转移支付)", 1, True),
    "UNRATE": ("失业率", 1, True),
    "CPIAUCSL": ("CPI", 1, True),
    "CPILFESL": ("核心CPI", 1, True),
    "PCEPILFE": ("核心PCE价格指数", 1, True),
    "FEDFUNDS": ("联邦基金有效利率(月均)", 0, False),
    "NROU": ("CBO自然失业率", 0, False),
}
DAILY = {
    "DGS3MO": "3个月国债收益率", "DGS1": "1年国债收益率", "DGS2": "2年国债收益率", "DGS10": "10年国债收益率",
    "DFII10": "10年TIPS实际收益率", "T10YIE": "10年盈亏平衡通胀", "DTWEXBGS": "广义贸易加权美元指数",
    "BAMLH0A0HYM2": "ICE美银高收益债OAS", "WALCL": "美联储总资产(周)",
}
SAA_ASSETS = ["SPY", "EFA", "IEF", "TIP", "GLD", "DBC"]
ASSET_NAMES = {"SPY": "美股大盘", "EFA": "发达市场股票", "IEF": "7-10年美债", "TIP": "通胀保值债",
               "GLD": "黄金", "DBC": "大宗商品", "BIL": "现金(1-3月国库券)"}
# 风险预算顺序：SPY, EFA, IEF, TIP, GLD, DBC
PROFILES = {"保守型": {"vol": 0.06, "dd": 0.10, "budget": [0.5, 0.5, 1.5, 1.5, 1, 1]},
            "均衡型": {"vol": 0.08, "dd": 0.15, "budget": [1, 1, 1, 1, 1, 1]},
            "进取型": {"vol": 0.11, "dd": 0.25, "budget": [2, 2, 0.75, 0.75, 1, 1]}}
# cli_w：OECD CLI 在增长合成中的相对权重（其余 5 个同步分项各为 1）。
# 先验设定为 2：CLI 本身是多指标合成的领先指标，占增长合成约 2/7≈29%；不按回测夏普挑选。
DEFAULT_CFG = {"tilt": 0.5, "mom": 12, "band_q": 0.25, "confirm": 2, "overlay": True, "cli_w": 2.0}
CLI_SWEEP = [0.0, 0.5, 1.0, 2.0, 3.0]
COST = 0.001          # 单边 10bp
REB_THRESHOLD = 0.05  # 任一资产偏离 >5% 才再平衡
QUADS = ["复苏", "过热", "滞胀", "衰退"]


# ---------------------------------------------------------------- 数据层
def http(url, tries=3, timeout=60, headers=None):
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]}: {last}")


def _fred_api(sid, **extra):
    q = {"series_id": sid, "api_key": FRED_KEY, "file_type": "json", "observation_start": "1960-01-01", **extra}
    js = json.loads(http("https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(q)))
    obs = js.get("observations", [])
    s = pd.Series({pd.Timestamp(o["date"]): (float(o["value"]) if o["value"] not in (".", "") else np.nan) for o in obs})
    return s.sort_index().dropna()


def fred(sid, first_release=False):
    """返回 (series, mode)。mode: first_release / latest / devcache。"""
    if FRED_KEY:
        latest = _fred_api(sid)
        if first_release:
            try:
                first = _fred_api(sid, output_type=4, realtime_start="1776-07-04", realtime_end="9999-12-31")
                share = first.reindex(latest.index).notna().mean()
                return first.combine_first(latest), f"ALFRED首发值({share:.0%})+最新值补齐"
            except Exception as e:  # noqa: BLE001
                print("ALFRED fallback", sid, e, file=sys.stderr)
        return latest, "FRED最新值"
    f = DEVCACHE / f"{sid}.csv"
    if f.exists():
        d = pd.read_csv(f)
        s = pd.Series(pd.to_numeric(d.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(d.iloc[:, 0]))
        return s.dropna(), "本地开发缓存(最新值)"
    raise RuntimeError(f"FRED_API_KEY 未设置且无缓存：{sid}")


def to_month(s, lag=0, how="last"):
    m = s.resample("ME").last() if how == "last" else s.resample("ME").mean()
    m.index = m.index.to_period("M")
    return m.shift(lag, freq="M") if lag else m


def audit(sid, name, source, s, freq, lag, mode, limit_days):
    s = s.dropna()
    last = s[s.index <= pd.Timestamp.today()].index.max()
    age = (pd.Timestamp.utcnow().tz_localize(None) - pd.Timestamp(last)).days
    AUDIT.append({"id": sid, "name": name, "source": source, "last": str(pd.Timestamp(last).date()), "freq": freq,
                  "lag": lag, "mode": mode, "age_days": int(age), "fresh": bool(age <= limit_days)})


OECD_CLI_URL = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI,/USA.M.LI...AA...H"
                "?startPeriod=1955-01&format=csv")


def oecd_cli():
    """OECD 美国综合领先指标（CLI，振幅调整，长期趋势=100）。OECD 不提供历史版本，只能用最新修订值。"""
    try:
        d, mode = pd.read_csv(BytesIO(http(OECD_CLI_URL, timeout=90))), "OECD SDMX 最新修订值(无历史版本)"
    except Exception as e:  # noqa: BLE001
        f = DEVCACHE / "OECD_CLI.csv"
        if not f.exists():
            raise
        print("OECD API 失败，用本地缓存", e, file=sys.stderr)
        d, mode = pd.read_csv(f), "本地开发缓存(最新值)"
    s = pd.Series(pd.to_numeric(d["OBS_VALUE"], errors="coerce").values, index=pd.to_datetime(d["TIME_PERIOD"]))
    return s.sort_index().dropna(), mode


def load_all():
    macro, daily = {}, {}
    cli, cmode = oecd_cli()
    macro["OECD_CLI"] = (cli, 1)
    audit("OECD_CLI", "OECD美国综合领先指标(CLI)", "OECD SDMX API", cli, "月", "1个月", cmode, 75)
    for sid, (name, lag, fr) in MACRO.items():
        s, mode = fred(sid, first_release=fr)
        macro[sid] = (s, lag)
        audit(sid, name, "FRED/ALFRED", s, "季" if sid == "NROU" else "月", f"{lag}个月", mode, 400 if sid == "NROU" else 95)
    for sid, name in DAILY.items():
        s, mode = fred(sid)
        daily[sid] = s
        audit(sid, name, "FRED", s, "周" if sid == "WALCL" else "日", "0", mode, 14 if sid in ("WALCL", "DTWEXBGS") else 7)
    # 美联储 EBP（Gilchrist-Zakrajšek）
    e = pd.read_csv(BytesIO(http("https://www.federalreserve.gov/econres/notes/feds-notes/ebp_csv.csv")), parse_dates=["date"]).set_index("date")
    audit("EBP", "超额债券溢价 / GZ利差", "美联储 FEDS Notes", e["ebp"], "月", "1个月", "官方CSV", 75)
    # 纽约联储 HLW
    h = pd.read_excel(BytesIO(http("https://www.newyorkfed.org/medialibrary/media/research/economists/williams/data/Holston_Laubach_Williams_current_estimates.xlsx")),
                      sheet_name="HLW Estimates", header=None).iloc[6:]
    h = h[pd.to_datetime(h[0], errors="coerce").notna()]
    hlw = pd.DataFrame({"rstar": pd.to_numeric(h[10], errors="coerce").values, "gap": pd.to_numeric(h[14], errors="coerce").values},
                       index=pd.to_datetime(h[0])).dropna()
    audit("HLW", "r*与产出缺口(单边估计)", "纽约联储 HLW", hlw["rstar"], "季", "约5个月", "官方XLSX", 200)
    return macro, daily, e, hlw


def cross_checks(daily, macro):
    try:
        yr = datetime.now().year
        t = pd.read_csv(StringIO(http(f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all?type=daily_treasury_yield_curve&field_tdr_date_value={yr}&page&_format=csv").decode()))
        t["Date"] = pd.to_datetime(t["Date"])
        f = daily["DGS10"].dropna()
        t = t[t["Date"] == f.index[-1]].iloc[-1] if (t["Date"] == f.index[-1]).any() else t.iloc[-1]
        fv = f.get(t["Date"], np.nan)
        CROSS.append({"item": "10年美债收益率", "a": f"FRED DGS10 {fv:.2f}% ({t['Date'].date()})", "b": f"美国财政部 {t['10 Yr']:.2f}%",
                      "diff": round(float(fv - t["10 Yr"]), 3) if not np.isnan(fv) else None, "ok": bool(abs(fv - t["10 Yr"]) <= 0.02) if not np.isnan(fv) else None})
    except Exception as e:  # noqa: BLE001
        CROSS.append({"item": "10年美债收益率", "a": "FRED DGS10", "b": f"财政部获取失败：{str(e)[:80]}", "diff": None, "ok": None})
    try:
        d = json.loads(http("https://api.bls.gov/publicAPI/v2/timeseries/data/CUSR0000SA0"))["Results"]["series"][0]["data"][0]
        ref = pd.Timestamp(f"{d['year']}-{d['period'][1:]}-01")
        fv = macro["CPIAUCSL"][0].get(ref, np.nan)
        CROSS.append({"item": "CPI指数(季调)", "a": f"FRED CPIAUCSL {fv:.3f} ({ref:%Y-%m})", "b": f"BLS {float(d['value']):.3f}",
                      "diff": round(float(fv - float(d["value"])), 3), "ok": bool(abs(fv - float(d["value"])) < 0.01)})
    except Exception as e:  # noqa: BLE001
        CROSS.append({"item": "CPI指数(季调)", "a": "FRED CPIAUCSL", "b": f"BLS获取失败：{str(e)[:80]}", "diff": None, "ok": None})


def load_prices():
    import yfinance as yf
    tick = SAA_ASSETS + ["BIL"]
    px = yf.download(tick, start="2003-01-01", auto_adjust=True, progress=False, threads=False)["Close"].reindex(columns=tick)
    for t in tick:  # 逐个重试缺失的代码（yfinance 缓存锁/限流）
        for _ in range(3):
            if px[t].notna().sum() > 1000:
                break
            time.sleep(3)
            r = yf.download(t, start="2003-01-01", auto_adjust=True, progress=False, threads=False)["Close"]
            r = r.iloc[:, 0] if isinstance(r, pd.DataFrame) else r
            px[t] = r.reindex(px.index) if len(px.index) else r
        if px[t].notna().sum() <= 1000:
            raise RuntimeError(f"Yahoo 价格下载失败：{t}")
    for t in tick:
        audit(t, ASSET_NAMES[t], "Yahoo Finance(非官方)", px[t], "日", "0", "复权收盘价", 7)
    return px


# ---------------------------------------------------------------- 工具
def rz(s, win=120, minp=60):
    return (s - s.rolling(win, min_periods=minp).mean()) / s.rolling(win, min_periods=minp).std()


def exp_pct(s, minp=60):
    """扩展窗口历史分位（只用当时及以前数据）。"""
    v, out = s.values, np.full(len(s), np.nan)
    for i in range(len(v)):
        h = v[: i + 1]
        h = h[~np.isnan(h)]
        if len(h) >= minp and not np.isnan(v[i]):
            out[i] = (h <= v[i]).mean()
    return pd.Series(out, index=s.index)


def clean(x):
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.floating, float)):
        return None if (x is None or not np.isfinite(x)) else round(float(x), 5)
    if isinstance(x, np.integer):
        return int(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    if isinstance(x, (pd.Period, pd.Timestamp)):
        return str(x)
    return x


def ser(s, nd=4):
    s = s.dropna()
    return {"t": [str(i) for i in s.index], "v": [round(float(v), nd) for v in s.values]}


# ---------------------------------------------------------------- 模块一：周期阶段
def module1(macro, hlw, band_q=0.25, ma=3, confirm=2, cli_w=2.0):
    m = {k: to_month(s, lag) for k, (s, lag) in macro.items() if k not in ("FEDFUNDS", "NROU")}
    idx = pd.period_range("1967-01", pd.Timestamp.today().to_period("M"), freq="M")
    m = {k: v.reindex(idx).ffill(limit=3) for k, v in m.items()}
    yoy = lambda s: s.pct_change(12, fill_method=None) * 100
    g = pd.DataFrame({"CFNAI(3M均值)": m["CFNAI"].rolling(3).mean(), "工业生产同比": yoy(m["INDPRO"]), "非农同比": yoy(m["PAYEMS"]),
                      "实际收入同比": yoy(m["W875RX1"]), "失业率6M改善": -(m["UNRATE"] - m["UNRATE"].shift(6)),
                      "OECD CLI(偏离100)": m["OECD_CLI"] - 100})
    core3m = ((m["CPILFESL"] / m["CPILFESL"].shift(3)) ** 4 - 1) * 100
    inf = pd.DataFrame({"CPI同比": yoy(m["CPIAUCSL"]), "核心CPI同比": yoy(m["CPILFESL"]), "核心PCE同比": yoy(m["PCEPILFE"]), "核心CPI 3M年化": core3m})
    gz = g.apply(rz)
    wv = pd.Series(1.0, index=gz.columns)
    wv["OECD CLI(偏离100)"] = cli_w
    wsum = gz.notna().mul(wv, axis=1).sum(axis=1)
    G = (gz.mul(wv, axis=1).sum(axis=1, min_count=1) / wsum.replace(0, np.nan)).where(gz.drop(columns="OECD CLI(偏离100)").notna().sum(axis=1) >= 3)
    I = inf.apply(rz).mean(axis=1, skipna=True).where(inf.apply(rz).notna().sum(axis=1) >= 2)
    out = pd.DataFrame({"G": G, "I": I})
    for k in ("G", "I"):
        sm = out[k].rolling(ma).mean()
        tr = sm - sm.shift(3)
        out[k + "_sm"], out[k + "_tr"] = sm, tr
        band = tr.abs().expanding(60).quantile(band_q)
        sd = tr.expanding(60).std()
        out[k + "_band"] = band
        out[k + "_pup"] = pd.Series(norm.cdf(tr / sd), index=tr.index).where(sd.notna())
        # 死区 + 连续 confirm 个月越过死区才确认方向切换
        d, prev, run = [], np.nan, 0
        for t_, b_ in zip(tr.values, band.values):
            if np.isnan(t_) or np.isnan(b_):
                d.append(np.nan); continue
            sig = 1 if t_ > b_ else (-1 if t_ < -b_ else 0)
            if np.isnan(prev):
                prev = 1 if t_ > 0 else -1
            elif sig != 0 and sig != prev:
                run += 1
                if run >= confirm:
                    prev, run = sig, 0
            else:
                run = 0
            d.append(prev)
        out[k + "_dir"] = d
        # 旧版 v10 口径：6M 均线 3M 差分，仅看正负号（<=0 记为下行）
        old = out[k].rolling(6).mean().diff(3)
        out[k + "_olddir"] = np.where(old.isna(), np.nan, np.where(old > 0, 1, -1))

    def qname(gd, idir):
        if np.isnan(gd) or np.isnan(idir):
            return None
        return {(1, -1): "复苏", (1, 1): "过热", (-1, 1): "滞胀", (-1, -1): "衰退"}[(int(gd), int(idir))]

    out["quad"] = [qname(a, b) for a, b in zip(out["G_dir"], out["I_dir"])]
    out["quad_old"] = [qname(a, b) for a, b in zip(out["G_olddir"], out["I_olddir"])]
    pg, pi = out["G_pup"], out["I_pup"]
    out["P_复苏"], out["P_过热"] = pg * (1 - pi), pg * pi
    out["P_滞胀"], out["P_衰退"] = (1 - pg) * pi, (1 - pg) * (1 - pi)
    # HLW 产出缺口（季度，约 5 个月后可用）
    gap = hlw["gap"].copy()
    gap.index = gap.index.to_period("M") + 4
    out["gap_hlw"] = gap.reindex(idx).ffill(limit=6)
    # OECD 官方相位：CLI 相对 100 的水平 × 月度变化方向
    cl = m["OECD_CLI"]
    ch = cl.diff()
    out["cli"] = cl
    out["cli_phase"] = np.select([(cl >= 100) & (ch > 0), (cl >= 100) & (ch <= 0), (cl < 100) & (ch <= 0), (cl < 100) & (ch > 0)],
                                 ["扩张", "下行", "放缓", "复苏"], default=None)
    out["cli_phase"] = out["cli_phase"].where(cl.notna() & ch.notna())
    return out.dropna(subset=["G", "I"], how="all"), g, inf


def switch_stats(q):
    q = q.dropna()
    q = q[q.index >= pd.Period("1990-01", "M")]
    sw = (q != q.shift()).sum() - 1
    yrs = len(q) / 12
    runs = (q != q.shift()).cumsum().value_counts()
    return {"switches_per_year": round(sw / yrs, 2), "mean_duration_m": round(float(runs.mean()), 2), "n_months": int(len(q))}


# ---------------------------------------------------------------- 模块二：货币政策
def module2(macro, hlw, daily):
    idx = pd.period_range("1967-01", pd.Timestamp.today().to_period("M"), freq="M")
    ff = to_month(macro["FEDFUNDS"][0]).reindex(idx).ffill(limit=2)
    pce = macro["PCEPILFE"][0]
    pi = to_month(pce.pct_change(12, fill_method=None) * 100, 1).reindex(idx).ffill(limit=3)
    u = to_month(macro["UNRATE"][0], 1).reindex(idx).ffill(limit=3)
    nrou = to_month(macro["NROU"][0].resample("MS").ffill()).reindex(idx).ffill()
    rs = hlw["rstar"].copy(); rs.index = rs.index.to_period("M") + 4
    rstar = rs.reindex(idx).ffill(limit=6)
    gap_okun = -2.0 * (u - nrou)
    taylor = rstar + pi + 0.5 * (pi - 2) + 0.5 * gap_okun
    pgap = ff - taylor
    real_gap = (ff - pi) - rstar
    pct = exp_pct(pgap.where(idx >= pd.Period("1985-01", "M")), minp=120)
    lab = pd.cut(pct, [-0.01, 0.2, 0.4, 0.6, 0.8, 1.01], labels=["宽松", "偏松", "中性", "偏紧", "紧缩"])
    w = daily["WALCL"].dropna()
    bs = to_month(w.pct_change(26, fill_method=None) * 100).reindex(idx)
    return pd.DataFrame({"ff": ff, "core_pce": pi, "rstar": rstar, "u_gap": u - nrou, "taylor": taylor, "policy_gap": pgap,
                         "real_gap": real_gap, "policy_pct": pct, "policy_label": lab.astype(object), "bs_26w": bs})


# ---------------------------------------------------------------- 模块三：利率/汇率/信用
def module3(daily, ebp, m2):
    d = pd.DataFrame({k: daily[k] for k in ("DGS3MO", "DGS1", "DGS2", "DGS10", "DFII10", "T10YIE", "DTWEXBGS", "BAMLH0A0HYM2")})
    d = d.sort_index()
    # 近端远期利差近似：1.5 年后瞬时远期 ≈ 2*y2 - y1（零息曲线在 1-2 年线性），减 3 个月国债
    d["NTFS"] = (2 * d["DGS2"] - d["DGS1"]) - d["DGS3MO"]
    d["S10_3M"] = d["DGS10"] - d["DGS3MO"]
    d["S10_2Y"] = d["DGS10"] - d["DGS2"]
    m = d.resample("ME").last()
    m.index = m.index.to_period("M")
    e = ebp.copy(); e.index = e.index.to_period("M") + 1
    m = m.join(e[["ebp", "gz_spread"]], how="outer")
    m["dRY3m"] = m["DFII10"] - m["DFII10"].shift(3)
    m["dUSD3m"] = (m["DTWEXBGS"] / m["DTWEXBGS"].shift(3) - 1) * 100
    pc = {"NTFS": exp_pct(m["NTFS"]), "EBP": exp_pct(m["ebp"]), "实际利率3M变化": exp_pct(m["dRY3m"], 36),
          "美元3M变化": exp_pct(m["dUSD3m"], 36)}
    pol = m2["policy_pct"].reindex(m.index)
    comp = pd.DataFrame({"NTFS": 2 * pc["NTFS"] - 1, "EBP": -(2 * pc["EBP"] - 1), "实际利率3M变化": -(2 * pc["实际利率3M变化"] - 1),
                         "美元3M变化": -(2 * pc["美元3M变化"] - 1), "政策缺口": -(2 * pol - 1)})
    m["risk_score"] = comp.mean(axis=1, skipna=True).where(comp.notna().sum(axis=1) >= 3)
    for k, v in pc.items():
        m["pct_" + k] = v
    return d, m, comp


# ---------------------------------------------------------------- 统计工具：协方差与风险平价
def ledoit_wolf(X):
    """Ledoit-Wolf (2004) 收缩到常相关目标的协方差。X: T×N（已去均值前的收益）。"""
    X = np.asarray(X, float)
    T, N = X.shape
    Xc = X - X.mean(0)
    S = Xc.T @ Xc / T
    var = np.diag(S); sd = np.sqrt(var)
    corr = S / np.outer(sd, sd)
    rbar = (corr.sum() - N) / (N * (N - 1))
    F = rbar * np.outer(sd, sd); np.fill_diagonal(F, var)
    Y = Xc ** 2
    pi_mat = (Y.T @ Y) / T - S ** 2
    pi_hat = pi_mat.sum()
    theta_ii = (Xc ** 3).T @ Xc / T - var[:, None] * S
    rho = np.trace(pi_mat)
    term = 0.0
    for i in range(N):
        for j in range(N):
            if i != j:
                term += 0.5 * rbar * (sd[j] / sd[i] * theta_ii[i, j] + sd[i] / sd[j] * theta_ii[j, i])
    rho += term
    gamma = ((F - S) ** 2).sum()
    kappa = (pi_hat - rho) / gamma if gamma > 0 else 1
    delta = max(0.0, min(1.0, kappa / T))
    return delta * F + (1 - delta) * S, delta


def erc(cov, budget=None):
    n = cov.shape[0]
    b = np.ones(n) / n if budget is None else np.asarray(budget, float) / np.sum(budget)
    f = lambda y: 0.5 * y @ cov @ y - np.sum(b * np.log(y))
    r = minimize(f, np.ones(n) / np.sqrt(np.diag(cov)), jac=lambda y: cov @ y - b / y,
                 bounds=[(1e-8, None)] * n, method="L-BFGS-B")
    w = r.x / r.x.sum()
    return w


# ---------------------------------------------------------------- 模块四 + 回测
def monthly_returns(px, m3):
    p = px.resample("ME").last(); p.index = p.index.to_period("M")
    ret = p.pct_change(fill_method=None)
    cash = (m3["DGS3MO"].shift(1) / 1200).reindex(ret.index)
    return p, ret, cash


def build_scores(ret, cash, m1, cfg):
    ex = ret[SAA_ASSETS].sub(cash, axis=0)
    idx = ex.index
    quad = m1["quad"].reindex(idx)
    P = m1[["P_" + q for q in QUADS]].reindex(idx)
    L = cfg["mom"]
    vol = ex.rolling(36, min_periods=24).std() * np.sqrt(12)
    mom = np.log1p(ret[SAA_ASSETS]).rolling(L).sum().sub(np.log1p(cash).rolling(L).sum(), axis=0).div(vol * np.sqrt(L / 12))
    macro = pd.DataFrame(index=idx, columns=SAA_ASSETS, dtype=float)
    k = 24
    for i, t in enumerate(idx):
        hist_q = quad.iloc[:i].values          # 象限在 s 月末
        hist_r = ex.iloc[1:i + 1].values        # s+1 月收益（t 月末已实现）
        hq = hist_q[: len(hist_r)]
        if len(hr := hist_r) < 24 or P.iloc[i].isna().any():
            continue
        allm = np.nan_to_num(np.nanmean(hr, axis=0))
        s = np.zeros(len(SAA_ASSETS))
        for q in QUADS:
            mask = hq == q
            n = np.sum(mask & ~np.isnan(hr).all(axis=1))
            mq = np.nanmean(hr[mask], axis=0) if n > 0 else allm
            mq = np.where(np.isnan(mq), allm, mq)
            s += P.iloc[i]["P_" + q] * (n * mq + k * allm) / (n + k)
        macro.iloc[i] = s * 12 / vol.iloc[i].values
    cz = lambda df: df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1), axis=0)
    return cz(macro), cz(mom), ex


def ic_weights(mz, tz, ex):
    fwd = ex.shift(-1)
    ics = {"macro": [], "mom": []}
    for t in ex.index:
        for nm, z in (("macro", mz), ("mom", tz)):
            a, b = z.loc[t], fwd.loc[t]
            ok = a.notna() & b.notna()
            ics[nm].append(spearmanr(a[ok], b[ok])[0] if ok.sum() >= 4 else np.nan)
    ic = pd.DataFrame(ics, index=ex.index)
    # t 月末可用的 IC：只到 t-1 月（其前向收益在 t 月已实现）
    mean_ic = ic.shift(1).expanding(36).mean()
    w = mean_ic.clip(lower=0)
    tot = w.sum(axis=1)
    wm = (w["macro"] / tot).where(tot > 0, 0.0)
    wt = (w["mom"] / tot).where(tot > 0, 0.0)
    early = mean_ic["macro"].isna()
    wm[early], wt[early] = 0.5, 0.5
    active = (tot > 0) | early
    return ic, mean_ic, wm, wt, active


def target_weights(cov_m, z, risk, cfg, prof, dd):
    saa = erc(cov_m, prof.get("budget"))
    w = saa.copy()
    if z is not None and not np.all(np.isnan(z)):
        zz = np.nan_to_num(z)
        w = saa * (1 + np.clip(cfg["tilt"] * zz, -0.5, 0.5))
        w = w / w.sum()
    risky = 1.0
    if cfg["overlay"] and risk is not None and not np.isnan(risk) and risk < 0:
        risky *= 1 + 0.5 * risk
    vol = math.sqrt(max(w @ cov_m @ w, 1e-12) * 12)
    risky *= min(1.0, prof["vol"] / vol)
    b = prof["dd"]
    if dd > b / 2:
        risky *= max(0.5, 1 - 0.5 * (dd - b / 2) / (b / 2))
    return saa, w * risky


def backtest(ret, cash, m1, m3, cfg, prof, start="2008-01"):
    mz, tz, ex = build_scores(ret, cash, m1, cfg)
    ic, mean_ic, wm, wt, active = ic_weights(mz, tz, ex)
    comp = mz.mul(wm, axis=0) + tz.mul(wt, axis=0)
    comp = comp.mul(active.astype(float), axis=0)
    risk = m3["risk_score"].reindex(ex.index)
    R = ret[SAA_ASSETS]
    idx = [t for t in ex.index if t >= pd.Period(start, "M")]
    names = ["策略", "风险预算SAA", "等权1/N", "60/40"]
    nav = {k: [1.0] for k in names}
    w_prev = None; turn = []; rows = []; peak = 1.0
    for i, t in enumerate(idx[:-1]):
        nxt = idx[i + 1]
        hist = ex.loc[:t].iloc[-60:].dropna()
        if len(hist) < 36:
            continue
        cov_m, _ = ledoit_wolf(hist.values)
        dd = 1 - nav["策略"][-1] / peak
        saa, w = target_weights(cov_m, comp.loc[t].values, risk.loc[t], cfg, prof, dd)
        wc = 1 - w.sum()
        if w_prev is not None and np.max(np.abs(np.append(w, wc) - w_prev)) < REB_THRESHOLD:
            w_full = w_prev
        else:
            w_full = np.append(w, wc)
        to = 0.0 if w_prev is None else np.abs(w_full - w_prev).sum()
        r_next = np.append(R.loc[nxt].values, cash.loc[nxt])
        if np.isnan(r_next).any():
            continue
        rp = float(w_full @ r_next) - COST * to
        nav["策略"].append(nav["策略"][-1] * (1 + rp))
        peak = max(peak, nav["策略"][-1])
        nav["风险预算SAA"].append(nav["风险预算SAA"][-1] * (1 + float(saa @ R.loc[nxt].values)))
        nav["等权1/N"].append(nav["等权1/N"][-1] * (1 + float(R.loc[nxt].mean())))
        nav["60/40"].append(nav["60/40"][-1] * (1 + 0.6 * R.loc[nxt, "SPY"] + 0.4 * R.loc[nxt, "IEF"]))
        g = (1 + r_next) * w_full
        w_prev = g / g.sum()
        turn.append(to)
        rows.append(nxt)
    navdf = pd.DataFrame({k: v[1:] for k, v in nav.items()}, index=rows)
    return navdf, turn, {"ic": ic, "mean_ic": mean_ic, "wm": wm, "wt": wt, "mz": mz, "tz": tz, "comp": comp}


def perf(nav, cash):
    r = nav.pct_change().fillna(nav.iloc[0] - 1)
    c = cash.reindex(nav.index).fillna(0)
    out = {}
    for k in nav:
        x = r[k]
        yrs = len(x) / 12
        ex = x - c
        dd = (nav[k] / nav[k].cummax() - 1).min()
        out[k] = {"CAGR": nav[k].iloc[-1] ** (1 / yrs) - 1, "Vol": x.std() * np.sqrt(12),
                  "Sharpe": ex.mean() / ex.std() * np.sqrt(12), "MaxDD": dd, "Calmar": (nav[k].iloc[-1] ** (1 / yrs) - 1) / abs(dd)}
    return out


def pbo_cscv(M, S=8):
    """Bailey et al. CSCV：M 为 T×N（N 个配置的月收益）。返回 PBO 与 logit 分布。"""
    M = np.asarray(M)
    T = (M.shape[0] // S) * S
    blocks = np.array_split(np.arange(T), S)
    logits = []
    sh = lambda x: x.mean(0) / (x.std(0) + 1e-12)
    for comb in itertools.combinations(range(S), S // 2):
        tr = np.concatenate([blocks[i] for i in comb])
        te = np.concatenate([blocks[i] for i in range(S) if i not in comb])
        best = np.argmax(sh(M[tr]))
        rk = (sh(M[te]).argsort().argsort()[best] + 1) / (M.shape[1] + 1)
        logits.append(math.log(rk / (1 - rk)))
    logits = np.array(logits)
    return float((logits <= 0).mean()), logits.tolist()


# ---------------------------------------------------------------- 利率状态：统计跳跃模型
def jump_fit(X, K, lam, n_init=8, iters=30, seed=0):
    rng = np.random.default_rng(seed)
    T = len(X); best = (np.inf, None, None)
    for _ in range(n_init):
        C = X[rng.choice(T, K, replace=False)]
        s = None
        for _ in range(iters):
            cost = ((X[:, None, :] - C[None]) ** 2).sum(-1)
            V = np.zeros((T, K)); B = np.zeros((T, K), int)
            V[0] = cost[0]
            for t in range(1, T):
                stay = V[t - 1]
                jm = V[t - 1].min() + lam
                arg = V[t - 1].argmin()
                choose = stay <= jm
                V[t] = cost[t] + np.where(choose, stay, jm)
                B[t] = np.where(choose, np.arange(K), arg)
            ns = np.zeros(T, int); ns[-1] = V[-1].argmin()
            for t in range(T - 1, 0, -1):
                ns[t - 1] = B[t, ns[t]]
            if s is not None and np.array_equal(ns, s):
                break
            s = ns
            for k in range(K):
                if (s == k).any():
                    C[k] = X[s == k].mean(0)
        loss = V[-1].min()
        if loss < best[0]:
            best = (loss, s.copy(), C.copy())
    return best[1], best[2]


def trans(states, labels):
    df = pd.crosstab(pd.Series(states[:-1], name="from"), pd.Series(states[1:], name="to"), normalize="index")
    return df.reindex(index=labels, columns=labels).fillna(0)


def rates_regime(daily, px):
    d = pd.DataFrame({k: daily[k] for k in ("DGS10", "DGS2", "DFII10", "T10YIE")}).resample("W-FRI").last().dropna()
    d["slope"] = d["DGS10"] - d["DGS2"]
    F = pd.DataFrame({"Δ10Y": d["DGS10"].diff(13), "Δ期限利差": d["slope"].diff(13), "Δ实际利率": d["DFII10"].diff(13),
                      "Δ通胀预期": d["T10YIE"].diff(13)}).dropna()
    X = ((F - F.mean()) / F.std()).values
    grid, res = [0, 2, 5, 10, 20, 40, 80], []
    for lam in grid:
        s, C = jump_fit(X, 4, lam)
        runs = pd.Series(s).ne(pd.Series(s).shift()).cumsum().value_counts()
        res.append((lam, s, C, float(runs.median())))
    chosen = next((r for r in res if r[3] >= 8), res[-1])
    lam, s, C, med = chosen
    Cdf = pd.DataFrame(C, columns=F.columns)
    names = {}
    for k in range(4):
        c = Cdf.iloc[k]
        nm = "温和" if (abs(c["Δ10Y"]) < 0.5 and abs(c["Δ期限利差"]) < 0.5) else ("熊" if c["Δ10Y"] > 0 else "牛") + ("陡" if c["Δ期限利差"] > 0 else "平")
        drv = "实际利率主导" if abs(c["Δ实际利率"]) >= abs(c["Δ通胀预期"]) else "通胀预期主导"
        names[k] = f"{nm}·{drv}"
    lab = pd.Series([names[k] for k in s], index=F.index)
    labels = sorted(set(lab))
    tm = trans(lab.values, labels)
    # 旧规则（v9/v10 regime_model：z 阈值 0.25）在同一数据上的持续性
    z = pd.DataFrame(X, index=F.index, columns=F.columns)
    old = np.where(z["Δ10Y"] > 0.25, "熊", np.where(z["Δ10Y"] < -0.25, "牛", "横盘")).astype(object) + \
          np.where(z["Δ期限利差"] > 0.25, "陡", np.where(z["Δ期限利差"] < -0.25, "平", "稳")).astype(object)
    old_tm = trans(old, sorted(set(old)))
    # 非重叠 13 周前向收益
    wp = px[["SPY", "IEF", "GLD"]].resample("W-FRI").last().reindex(F.index)
    fwd = wp.shift(-13) / wp - 1
    samp = lab.iloc[::13]
    fs = {}
    for st in labels:
        ix = samp[samp == st].index
        sub = fwd.loc[ix].dropna()
        fs[st] = {a: {"mean": float(sub[a].mean()) if len(sub) else None,
                      "t": float(sub[a].mean() / (sub[a].std() / np.sqrt(len(sub)))) if len(sub) > 2 else None,
                      "n": int(len(sub))} for a in sub.columns}
    return {"lambda": lam, "median_run_weeks": med, "grid": [{"lambda": r[0], "median_run": r[3]} for r in res],
            "current": lab.iloc[-1], "current_date": str(lab.index[-1].date()),
            "centroids": {names[k]: Cdf.iloc[k].round(2).to_dict() for k in range(4)},
            "transition": {"labels": labels, "m": tm.values.round(3).tolist()},
            "persistence_new": float(np.mean(np.diag(tm.values))), "persistence_old": float(np.mean(np.diag(old_tm.values))),
            "old_states": len(set(old)), "forward13w": fs,
            "history": {"t": [str(i.date()) for i in lab.index[-260:]], "s": lab.values[-260:].tolist()},
            "dist": lab.value_counts(normalize=True).round(3).to_dict()}


# ---------------------------------------------------------------- 主流程
def main():
    macro, daily, ebp, hlw = load_all()
    cross_checks(daily, macro)
    px = load_prices()
    m1, gcomp, icomp = module1(macro, hlw, DEFAULT_CFG["band_q"], 3, DEFAULT_CFG["confirm"], DEFAULT_CFG["cli_w"])
    m2 = module2(macro, hlw, daily)
    d3, m3, comp3 = module3(daily, ebp, m2)
    p, ret, cash = monthly_returns(px, m3)
    cur_m = pd.Timestamp.today().to_period("M")
    done = ret.index[ret.index < cur_m]  # 回测只用已完成月份
    ret_bt, cash_bt = ret.loc[done], cash.loc[done]

    # 回测：三种风险档位 + 默认配置
    bt = {}
    for nm, prof in PROFILES.items():
        nav, turn, extra = backtest(ret_bt, cash_bt, m1, m3, DEFAULT_CFG, prof)
        nav0, _, _ = backtest(ret_bt, cash_bt, m1, m3, {**DEFAULT_CFG, "tilt": 0.0, "overlay": False}, prof)
        nav.insert(1, "SAA+风控", nav0["策略"].reindex(nav.index))
        nav = nav.rename(columns={"策略": "SAA+TAA+风控"})
        bt[nm] = {"nav": nav, "turn": turn, "perf": perf(nav, cash_bt), "extra": extra}
    # PBO：参数网格（均衡型）
    grid = [dict(tilt=a, mom=b, band_q=c, confirm=f, overlay=o, cli_w=w) for a in (0.5, 1.0) for b in (6, 12) for c in (0.25, 0.5)
            for f in (1, 2) for o in (True, False) for w in (1.0, 2.0)]
    cols, m1_cache = [], {}
    for cfg in grid:
        key = (cfg["band_q"], cfg["confirm"], cfg["cli_w"])
        if key not in m1_cache:
            m1_cache[key] = module1(macro, hlw, cfg["band_q"], 3, cfg["confirm"], cfg["cli_w"])[0]
        nav, _, _ = backtest(ret_bt, cash_bt, m1_cache[key], m3, cfg, PROFILES["均衡型"])
        cols.append(nav["策略"].pct_change().dropna().rename(json.dumps(cfg, ensure_ascii=False)))
    M = pd.concat(cols, axis=1).dropna()
    # CLI 权重敏感性（均衡型，其余参数取默认）
    cli_sweep = []
    for w in CLI_SWEEP:
        m1w = module1(macro, hlw, DEFAULT_CFG["band_q"], 3, DEFAULT_CFG["confirm"], w)[0]
        navw, turnw, _ = backtest(ret_bt, cash_bt, m1w, m3, {**DEFAULT_CFG, "cli_w": w}, PROFILES["均衡型"])
        pw = perf(navw, cash_bt)["策略"]
        st = switch_stats(m1w["quad"])
        cli_sweep.append({"w": w, "share": w / (5 + w), "Sharpe": pw["Sharpe"], "CAGR": pw["CAGR"], "MaxDD": pw["MaxDD"],
                          "turnover_yr": float(np.mean(turnw) * 12), "switches_per_year": st["switches_per_year"],
                          "quad_now": m1w["quad"].dropna().iloc[-1], "default": w == DEFAULT_CFG["cli_w"]})
    pbo, logits = pbo_cscv(M.values)
    sh = (M.mean() / M.std() * np.sqrt(12)).sort_values(ascending=False)

    # 当前配置（用到本月为止的数据）
    mz, tz, ex = build_scores(ret.loc[ret.index <= cur_m], cash, m1, DEFAULT_CFG)
    ex_done = ex.loc[done]
    _, mean_ic, wm, wt, active = ic_weights(mz.loc[done], tz.loc[done], ex_done)
    wm_now, wt_now = float(wm.iloc[-1]), float(wt.iloc[-1])
    zt = mz.iloc[-1] * wm_now + tz.iloc[-1] * wt_now
    hist = ex_done.iloc[-60:].dropna()
    cov_m, delta = ledoit_wolf(hist.values)
    risk_now = m3["risk_score"].dropna().iloc[-1]
    # 验证关口：TAA 仅在样本外夏普优于 SAA+风控 且 PBO<0.5 时启用
    pf = bt["均衡型"]["perf"]
    taa_pass = bool(pf["SAA+TAA+风控"]["Sharpe"] > pf["SAA+风控"]["Sharpe"] and pbo < 0.5)
    use_cfg = DEFAULT_CFG if taa_pass else {**DEFAULT_CFG, "tilt": 0.0, "overlay": False}
    alloc = {}
    for nm, prof in PROFILES.items():
        navs = bt[nm]["nav"]["SAA+TAA+风控" if taa_pass else "SAA+风控"]
        dd = float(1 - navs.iloc[-1] / navs.cummax().iloc[-1])
        saa, w = target_weights(cov_m, zt.values, risk_now, use_cfg, prof, dd)
        _, w_taa = target_weights(cov_m, zt.values, risk_now, DEFAULT_CFG, prof, dd)
        alloc[nm] = {"saa": dict(zip(SAA_ASSETS, saa)), "w": {**dict(zip(SAA_ASSETS, w)), "BIL": 1 - w.sum()},
                     "w_taa": {**dict(zip(SAA_ASSETS, w_taa)), "BIL": 1 - w_taa.sum()},
                     "exante_vol": math.sqrt(w @ cov_m @ w * 12), "dd": dd, "target_vol": prof["vol"], "dd_budget": prof["dd"]}

    # 股债相关性与宏观波动
    dret = px[["SPY", "IEF"]].pct_change(fill_method=None).dropna()
    sbc_d = dret["SPY"].rolling(252).corr(dret["IEF"]).resample("ME").last()
    sbc_m = ret["SPY"].rolling(36).corr(ret["IEF"])
    cpi = to_month(macro["CPILFESL"][0], 1).pct_change(12, fill_method=None) * 100
    ip = to_month(macro["INDPRO"][0], 1).pct_change(12, fill_method=None) * 100
    infl_vol = cpi.rolling(120, min_periods=60).std()
    gr_vol = ip.rolling(120, min_periods=60).std()

    rr = rates_regime(daily, px)
    last = m1.dropna(subset=["quad"]).iloc[-1]
    m2l = m2.dropna(subset=["policy_gap"]).iloc[-1]
    m3l = m3.dropna(subset=["risk_score"]).iloc[-1]
    sbc_now = float(sbc_d.dropna().iloc[-1])

    tab_assets = []
    for a in SAA_ASSETS:
        tab_assets.append({"t": a, "name": ASSET_NAMES[a], "macro": mz.iloc[-1][a], "mom": tz.iloc[-1][a], "comp": zt[a],
                           "ret12": float(p[a].iloc[-1] / p[a].iloc[-13] - 1) if len(p[a].dropna()) > 13 else None,
                           "cond": {q: float(ex_done[a][(m1["quad"].reindex(ex_done.index).shift(1) == q)].mean() * 12) for q in QUADS}})

    data = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "fred_mode": "FRED API（宏观月度序列用 ALFRED 首发值）" if FRED_KEY else "本地开发缓存（最新修订值）",
        "m1": {"asof": str(last.name), "quad": last["quad"], "quad_old": last["quad_old"],
               "probs": {q: last["P_" + q] for q in QUADS}, "G": last["G"], "I": last["I"], "G_tr": last["G_tr"], "I_tr": last["I_tr"],
               "G_band": last["G_band"], "I_band": last["I_band"], "gap_hlw": m1["gap_hlw"].dropna().iloc[-1],
               "comp_g": gcomp.iloc[-1].to_dict(),
               "oecd": {"asof": str(m1["cli"].dropna().index[-1] - 1), "value": m1["cli"].dropna().iloc[-1],
                        "chg1": m1["cli"].diff().dropna().iloc[-1], "chg6": m1["cli"].diff(6).dropna().iloc[-1],
                        "phase": m1["cli_phase"].dropna().iloc[-1]}, "comp_i": icomp.iloc[-1].to_dict(),
               "switch_new": switch_stats(m1["quad"]), "switch_old": switch_stats(m1["quad_old"]),
               "series": {"t": [str(i) for i in m1.index[-240:]], "G": m1["G_sm"].iloc[-240:].tolist(), "I": m1["I_sm"].iloc[-240:].tolist(),
                          "cli": (m1["cli"] - 100).iloc[-240:].tolist(),
                          "quad": m1["quad"].iloc[-240:].tolist(), "quad_old": m1["quad_old"].iloc[-240:].tolist(),
                          **{q: m1["P_" + q].iloc[-240:].tolist() for q in QUADS}}},
        "m2": {"asof": str(m2l.name), **{k: m2l[k] for k in ("ff", "core_pce", "rstar", "u_gap", "taylor", "policy_gap", "real_gap", "policy_pct", "bs_26w")},
               "label": m2l["policy_label"], "series": {"t": [str(i) for i in m2.index[-300:]], "ff": m2["ff"].iloc[-300:].tolist(),
               "taylor": m2["taylor"].iloc[-300:].tolist(), "gap": m2["policy_gap"].iloc[-300:].tolist()}},
        "m3": {"asof": str(m3l.name), "risk_score": m3l["risk_score"], "components": comp3.dropna(how="all").iloc[-1].to_dict(),
               "latest_daily": {k: float(d3[k].dropna().iloc[-1]) for k in ("NTFS", "S10_3M", "S10_2Y", "DFII10", "T10YIE", "BAMLH0A0HYM2", "DTWEXBGS")},
               "latest_daily_date": str(d3["DGS2"].dropna().index[-1].date()),
               "ebp": m3["ebp"].dropna().iloc[-1], "ebp_pct": m3["pct_EBP"].dropna().iloc[-1], "ntfs_pct": m3["pct_NTFS"].dropna().iloc[-1],
               "series": {"t": [str(i) for i in m3.index[-240:]], "NTFS": m3["NTFS"].iloc[-240:].tolist(), "S10_2Y": m3["S10_2Y"].iloc[-240:].tolist(),
                          "ebp": m3["ebp"].iloc[-240:].tolist(), "risk": m3["risk_score"].iloc[-240:].tolist()}},
        "m4": {"assets": tab_assets, "w_macro": wm_now, "w_mom": wt_now, "mean_ic": mean_ic.iloc[-1].to_dict(),
               "ic_series": {"t": [str(i) for i in mean_ic.index[-180:]], "macro": mean_ic["macro"].iloc[-180:].tolist(), "mom": mean_ic["mom"].iloc[-180:].tolist()},
               "sbc_1y": sbc_now, "sbc_36m": float(sbc_m.dropna().iloc[-1]), "infl_vol": float(infl_vol.dropna().iloc[-1]), "growth_vol": float(gr_vol.dropna().iloc[-1]),
               "sbc_series": {"t": [str(i.to_period("M")) for i in sbc_d.dropna().index], "v": sbc_d.dropna().tolist()}},
        "regime": rr,
        "m6": {"alloc": alloc, "lw_delta": delta, "cov_window": f"{hist.index[0]}–{hist.index[-1]}",
               "bt": {nm: {"perf": v["perf"], "turnover_yr": float(np.mean(v["turn"]) * 12),
                           "nav": {"t": [str(i) for i in v["nav"].index], **{k: v["nav"][k].tolist() for k in v["nav"]}}} for nm, v in bt.items()},
               "pbo": pbo, "pbo_n": len(grid), "taa_pass": taa_pass, "pbo_top": [{"cfg": k, "sharpe": float(v)} for k, v in sh.head(5).items()],
               "default_cfg": DEFAULT_CFG, "cli_sweep": cli_sweep, "cost_bp": COST * 1e4, "reb": REB_THRESHOLD},
        "audit": AUDIT, "cross": CROSS,
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(clean(data), ensure_ascii=False, separators=(",", ":")))
    print("ok", OUT, OUT.stat().st_size, "quad", last["quad"], "policy", m2l["policy_label"], "risk", round(float(m3l["risk_score"]), 2), "pbo", round(pbo, 2))


if __name__ == "__main__":
    main()
