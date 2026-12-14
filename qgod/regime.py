"""시장 국면 분류: 추세(120일선 위/아래) × 변동성(20일 변동성이 1년 중앙값 위/아래)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import Panel

LABELS = ("bull_calm", "bull_vol", "bear_calm", "bear_vol")
KO = {"bull_calm": "잔잔한 상승장", "bull_vol": "출렁이는 상승장", "bear_calm": "잔잔한 하락장", "bear_vol": "급락장"}


def market_index(p: Panel) -> pd.Series:
    """동일가중 지수(유니버스 평균 일간수익 누적). 실제 운용에서는 KOSPI 로 교체 가능."""
    c = pd.DataFrame(p["close"], index=p.dates)
    r = c.pct_change(fill_method=None).clip(-0.3, 0.3).mean(axis=1).fillna(0)
    return (1 + r).cumprod()


def classify(p: Panel) -> np.ndarray:
    idx = market_index(p)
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
