"""시장 국면 분류: 추세(120일선 위/아래) × 변동성(20일 변동성이 1년 중앙값 위/아래)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import Panel

LABELS = ("bull_calm", "bull_vol", "bear_calm", "bear_vol")
KO = {"bull_calm": "잔잔한 상승장", "bull_vol": "출렁이는 상승장", "bear_calm": "잔잔한 하락장", "bear_vol": "급락장"}


def market_index(p: Panel, mask: np.ndarray | None = None) -> pd.Series:
    """동일가중 지수(유니버스 평균 일간수익 누적). 실제 운용에서는 KOSPI 로 교체 가능.
    mask(T×N): 그날 유니버스에 든 종목만 평균 ('그 당시' 유니버스 패널용 — 밀려난 종목이 지수에 섞이지 않게)."""
    c = pd.DataFrame(p["close"], index=p.dates)
    r = c.pct_change(fill_method=None).clip(-0.3, 0.3)
    if mask is not None:
        prev = np.vstack([np.zeros((1, p.N), bool), mask[:-1]])        # 어제·오늘 모두 유니버스일 때만
        r = r.where(mask & prev)
    r = r.mean(axis=1).fillna(0)
    return (1 + r).cumprod()


def classify(p: Panel, mask: np.ndarray | None = None) -> np.ndarray:
    idx = market_index(p, mask)
    r = idx.pct_change().fillna(0)
    up = idx > idx.rolling(120, min_periods=60).mean()
    vol = r.rolling(20, min_periods=10).std()
    hi = vol > vol.rolling(250, min_periods=60).median()
    lab = np.where(up, np.where(hi, "bull_vol", "bull_calm"), np.where(hi, "bear_vol", "bear_calm"))
    return lab.astype(object)


def gate(regime: str, labels: np.ndarray) -> np.ndarray:
    if regime == "any":
        return np.ones(len(labels), bool)
    if regime == "bull":
        return np.isin(labels, ("bull_calm", "bull_vol"))
    if regime == "not_bear_vol":
        return labels != "bear_vol"
    if regime == "calm":
        return np.isin(labels, ("bull_calm", "bear_calm"))
    raise ValueError(regime)
