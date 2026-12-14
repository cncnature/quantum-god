"""일목 판정 엔진 — 일목균형표(9·26·52) + RSI·ADX·거래량 + 가짜 돌파 필터 + 주봉 구름 + 시장 구름.

미래 정보 금지 규칙
- '오늘의 구름' = 26일 전에 계산된 선행스팬 (차트에서 26일 앞으로 그려 둔 값) → shift(26)
- '앞쪽 구름'   = 오늘 계산한 선행스팬 (26일 뒤에 그려질 값) — 오늘 이미 아는 값
- 후행스팬     = 오늘 종가를 26일 전 가격과 비교 (오늘 시점에서 비교 가능)
모든 판정은 t일 장 마감 기준, 매수는 t+1 시가.

체크 9개 (블로그 이미지 근거 + 보완)
 c1 구름 위          종가 > 오늘 구름 상단
 c2 전환 > 기준      전환선(9) > 기준선(26)
 c3 앞쪽 양운        선행1 > 선행2 (오늘 계산분)
 c4 후행스팬 위      종가 > 26일 전 종가
 c5 아래 구름 지지   구름 위이고 구름 두께 ≥ 종가의 2%
 c6 RSI ≥ 50        RSI(14)
 c7 추세 강도        ADX(14) ≥ 20 이고 +DI > −DI
 c8 거래량 확인      5일 평균 거래량 ≥ 20일 평균 × 1.2
 c9 진짜 돌파        구름 위 3일 연속 유지 (돌파 직후 되밀림 = 가짜 돌파 제외)
문맥 2개: 주봉 구름 위(일봉 45·130·260 근사), 시장(동일가중 지수) 구름 위
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import Panel

CHECKS = [
    ("c1", "구름 위"), ("c2", "전환선 > 기준선"), ("c3", "앞쪽 구름 양운"), ("c4", "후행스팬 위"),
    ("c5", "아래 구름 지지"), ("c6", "RSI 50 이상"), ("c7", "추세 강도(ADX)"), ("c8", "거래량 증가"),
    ("c9", "진짜 돌파(3일 유지)"),
]


def _mid(h, l, n):
    return (h.rolling(n, min_periods=n).max() + l.rolling(n, min_periods=n).min()) / 2


def lines(h: pd.DataFrame, l: pd.DataFrame, c: pd.DataFrame, k=(9, 26, 52), shift=26) -> dict:
    ten, kij = _mid(h, l, k[0]), _mid(h, l, k[1])
    a_raw, b_raw = (ten + kij) / 2, _mid(h, l, k[2])
    return {"tenkan": ten, "kijun": kij, "a_raw": a_raw, "b_raw": b_raw,
            "a": a_raw.shift(shift), "b": b_raw.shift(shift)}          # a,b = 오늘의 구름


def rsi(c: pd.DataFrame, n=14) -> pd.DataFrame:
    d = c.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def adx(h, l, c, n=14):
    up, dn = h.diff(), -l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    mdm = dn.where((dn > up) & (dn > 0), 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()]).groupby(level=0).max()
    atr = tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    pdi = 100 * pdm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / atr
    mdi = 100 * mdm.ewm(alpha=1 / n, adjust=False, min_periods=n).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False, min_periods=n).mean(), pdi, mdi


def compute(p: Panel) -> dict:
    """반환: 판정용 DataFrame 묶음 (index=날짜, columns=종목 순번)."""
    df = lambda k: pd.DataFrame(p[k], index=p.dates)
    c, h, l, v = df("close"), df("high"), df("low"), df("volume")
    L = lines(h, l, c)
    top, bot = np.maximum(L["a"], L["b"]), np.minimum(L["a"], L["b"])
    above = c > top
    r = rsi(c)
    ax, pdi, mdi = adx(h, l, c)
    out = {
        "c1": above,
        "c2": L["tenkan"] > L["kijun"],
        "c3": L["a_raw"] > L["b_raw"],
        "c4": c > c.shift(26),
        "c5": above & ((top - bot) / c >= 0.02),
        "c6": r >= 50,
        "c7": (ax >= 20) & (pdi > mdi),
        "c8": v.rolling(5).mean() >= v.rolling(20).mean() * 1.2,
        "c9": above & above.shift(1, fill_value=False) & above.shift(2, fill_value=False),
    }
    valid = top.notna() & L["tenkan"].notna() & r.notna()
    score = sum(out[k].astype(float) for k, _ in CHECKS).where(valid)
    # 주봉 구름 (일봉 45·130·260, 130일 앞 그리기로 근사)
    W = lines(h, l, c, k=(45, 130, 260), shift=130)
    wk_above = c > np.maximum(W["a"], W["b"])
    # 시장 구름 — 종목이 속한 실제 지수(코스피/코스닥) 기준. 지수가 없으면 동일가중 평균으로 대신.
    idx = (1 + c.pct_change(fill_method=None).clip(-0.3, 0.3).mean(axis=1).fillna(0)).cumprod()
    ix = idx.to_frame("x")
    M = lines(ix, ix, ix)
    ew_above = (idx > np.maximum(M["a"]["x"], M["b"]["x"]))
    mkt_above = pd.DataFrame(np.repeat(ew_above.to_numpy()[:, None], c.shape[1], 1), index=c.index, columns=c.columns)
    mkt_name = {}
    if p.has("mkt_close"):
        mc = pd.DataFrame(p["mkt_close"], index=c.index, columns=c.columns).astype(float)
        for mk in sorted(set(p.market)):
            cols = [j for j, m in enumerate(p.market) if m == mk]
            s = mc.iloc[:, cols].median(axis=1)                  # 같은 시장 종목은 같은 지수값
            if s.notna().mean() < 0.5:
                continue
            sx = s.ffill().to_frame("x")
            Mk = lines(sx, sx, sx)
            ab = (sx["x"] > np.maximum(Mk["a"]["x"], Mk["b"]["x"]))
            for j in cols:
                mkt_above.iloc[:, j] = ab.to_numpy()
            mkt_name[mk] = ab
    out.update(score=score, wk_above=wk_above, mkt_above=mkt_above.astype(bool), mkt_index_above=mkt_name, rsi=r, adx=ax, pdi=pdi, mdi=mdi,
               cloud_top=top, cloud_bot=bot, thick=(top - bot) / c, dist=(c - top) / c, **L)
    return out


def grade(score: float, c1: bool, c2: bool, wk: bool) -> str:
    if score != score:
        return "판정 불가"
    if score >= 8 and wk:
        return "강한 상승"
    if score >= 6 and c1:
        return "상승"
    if not c1 and not c2:
        return "하락"
    return "횡보·관망"


def chart_payload(p: Panel, I: dict, j: int, n: int = 120) -> dict:
    """계기판 차트용: 최근 n일 봉 + 전환·기준선 + 오늘 구름 + 26일 앞 구름 + RSI/ADX/거래량."""
    t0 = max(0, p.T - n)
    r = lambda a, d=1: [None if not np.isfinite(x) else round(float(x), d) for x in a]
    col = lambda k: I[k].iloc[t0:, j].to_numpy(dtype=float)
    fut_a = I["a_raw"].iloc[-26:, j].to_numpy(dtype=float)     # 오늘까지 계산된 선행스팬 → 앞으로 26일 구름
    fut_b = I["b_raw"].iloc[-26:, j].to_numpy(dtype=float)
    return {
        "d": [str(x.date()) for x in p.dates[t0:]],
        "o": r(p["open"][t0:, j], 0), "h": r(p["high"][t0:, j], 0), "l": r(p["low"][t0:, j], 0),
        "c": r(p["close"][t0:, j], 0), "v": r(p["volume"][t0:, j], 0),
        "ten": r(col("tenkan"), 0), "kij": r(col("kijun"), 0), "a": r(col("a"), 0), "b": r(col("b"), 0),
        "fa": r(fut_a, 0), "fb": r(fut_b, 0), "rsi": r(col("rsi")), "adx": r(col("adx")),
    }
