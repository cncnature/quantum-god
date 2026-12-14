"""과적합을 막는 통계 도구 모음.

- t 값 / 샤프
- PSR·DSR : Bailey & López de Prado (2012, 2014) "The Deflated Sharpe Ratio", JPM 40(5)
- PBO     : Bailey, Borwein, López de Prado & Zhu (2017) "The Probability of Backtest Overfitting", JCF 20(4)
- BH-FDR  : Benjamini & Hochberg (1995) JRSS-B
- Page–Hinkley 드리프트 감지 : Page (1954) Biometrika
"""
from __future__ import annotations

import itertools
import math

import numpy as np
from scipy import stats as st

EULER = 0.5772156649


def tstat(x) -> float:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 3 or x.std(ddof=1) == 0:
        return 0.0
    return float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x))))


def tstat_nw(x, lag: int) -> float:
    """Newey–West(1987) HAC t 값 — 계단식 장부의 겹친 보유가 만드는 자기상관 보정."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 10 or x.std() == 0:
        return 0.0
    e = x - x.mean()
    lag = int(max(0, min(lag, n // 4)))
    s = e @ e / n
    for L in range(1, lag + 1):
        s += 2 * (1 - L / (lag + 1)) * (e[L:] @ e[:-L]) / n
    return float(x.mean() / math.sqrt(max(s, 1e-18) / n))


def sharpe(x) -> float:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 3 or x.std(ddof=1) == 0:
        return 0.0
    return float(x.mean() / x.std(ddof=1))


def psr(x, sr_bench=0.0) -> float:
    """Probabilistic Sharpe Ratio — 왜도·첨도 보정. 기간 단위 SR."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 5:
        return 0.0
    sr = sharpe(x)
    g3 = st.skew(x)
    g4 = st.kurtosis(x, fisher=False)
    den = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4 * sr * sr))
    return float(st.norm.cdf((sr - sr_bench) * math.sqrt(n - 1) / den))


def expected_max_sr(n_trials: int, var_sr: float) -> float:
    """N 번 시도했을 때 순수 운으로 기대되는 최대 SR (DSR 의 기준선)."""
    n = max(2, int(n_trials))
    z1 = st.norm.ppf(1 - 1 / n)
    z2 = st.norm.ppf(1 - 1 / (n * math.e))
    return math.sqrt(max(var_sr, 1e-12)) * ((1 - EULER) * z1 + EULER * z2)


def dsr(x, n_trials: int, var_sr: float) -> float:
    return psr(x, expected_max_sr(n_trials, var_sr))


def bh_fdr(pvals, q=0.10) -> np.ndarray:
    p = np.asarray(pvals, float)
    m = len(p)
    if m == 0:
        return np.array([], bool)
    order = np.argsort(p)
    thresh = q * (np.arange(1, m + 1) / m)
    passed = p[order] <= thresh
    k = np.max(np.where(passed)[0]) + 1 if passed.any() else 0
    out = np.zeros(m, bool)
    out[order[:k]] = True
    return out


def pbo_cscv(M: np.ndarray, S: int = 8) -> dict:
    """M: (기간 블록 행 × 전략 열) 성과 행렬. 조합 대칭 교차검증으로 과적합 확률 추정.
    PBO = '표본 내 1등이 표본 밖에서 중간 아래로 떨어질 확률'."""
    M = np.asarray(M, float)
    M = M[np.isfinite(M).all(axis=1)]
    T, K = M.shape
    if K < 2 or T < S:
        return {"pbo": float("nan"), "n": 0, "logits": []}
    blocks = np.array_split(np.arange(T), S)
    logits = []
    for comb in itertools.combinations(range(S), S // 2):
        is_idx = np.concatenate([blocks[i] for i in comb])
        oos_idx = np.concatenate([blocks[i] for i in range(S) if i not in comb])
        is_perf = M[is_idx].mean(0) / (M[is_idx].std(0) + 1e-12)
        oos_perf = M[oos_idx].mean(0) / (M[oos_idx].std(0) + 1e-12)
        best = int(np.argmax(is_perf))
        rank = st.rankdata(oos_perf)[best] / (K + 1)
        logits.append(math.log(rank / (1 - rank)))
    logits = np.array(logits)
    return {"pbo": float((logits <= 0).mean()), "n": len(logits), "logits": logits.round(3).tolist()}


class PageHinkley:
    """성과의 평균이 아래로 꺾였는지 감지. x 는 기대 대비 실제 차이(실제 − 기대)."""

    def __init__(self, delta=0.002, lam=0.06):
        self.delta, self.lam = delta, lam
        self.mean, self.n, self.cum, self.min_cum = 0.0, 0, 0.0, 0.0

    def update(self, x: float) -> bool:
        self.n += 1
        self.mean += (x - self.mean) / self.n
        self.cum += self.mean - x - self.delta      # 아래로 꺾일 때 커짐
        self.min_cum = min(self.min_cum, self.cum)
        return (self.cum - self.min_cum) > self.lam

    def state(self):
        return {"mean": self.mean, "n": self.n, "cum": self.cum, "min_cum": self.min_cum}

    @staticmethod
    def from_state(d, delta, lam):
        ph = PageHinkley(delta, lam)
        ph.mean, ph.n, ph.cum, ph.min_cum = d["mean"], d["n"], d["cum"], d["min_cum"]
        return ph
