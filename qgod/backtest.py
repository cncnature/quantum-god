"""벡터화 횡단면 백테스트 실험실.

체결 규칙 (ai-trade-desk 검증 규칙과 동일 계열)
- t일 장 마감 신호 → t+1 시가 매수 → t+hold 종가 매도 (익절 규칙이면 보유 중 고가가 목표에 닿은 날 목표가)
- 왕복 비용 + 편도 슬리피지 2회 차감
- 20일 평균 거래대금 하한 미만, 다음 날 시가가 없는(거래정지) 종목 제외
- 보유기간이 겹치지 않게 hold 간격으로만 표본을 뽑아 t 값 부풀림을 막는다
- 성과 측정: 전략 순수익(비용 후) − 같은 날 투자 가능 전 종목 동일가중 총수익(비용 없음) = 초과수익
  국면 필터로 쉬는 날은 현금(0) − 시장 → 하락장 회피의 가치도 정직하게 반영
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import CFG
from .data import Panel
from .genome import HOLDS, Genome
from .regime import gate


class Lab:
    def __init__(self, p: Panel, ranks: dict[str, np.ndarray], regimes: np.ndarray, cost=None, slip=None):
        self.p, self.ranks, self.regimes = p, ranks, regimes
        self.T, self.N = p.T, p.N
        cost = CFG.cost_roundtrip if cost is None else cost
        slip = CFG.slippage if slip is None else slip
        self.drag = cost + 2 * slip
        o, c, h = p["open"].astype(np.float64), p["close"].astype(np.float64), p["high"].astype(np.float64)
        val20 = pd.DataFrame(p["value"]).rolling(20, min_periods=10).mean().to_numpy()
        nxt_open = np.vstack([o[1:], np.full((1, self.N), np.nan)])
        self.elig = (val20 >= CFG.min_value_krw) & np.isfinite(nxt_open) & (nxt_open > 0) & np.isfinite(c)
        if self.elig.mean() < 0.05:   # 가상시장·소형 유니버스 보호
            self.elig = np.isfinite(nxt_open) & (nxt_open > 0)
        self.entry = nxt_open
        with np.errstate(invalid="ignore", divide="ignore"):
            prev_c = np.vstack([np.full((1, self.N), np.nan), c[:-1]])
            self.rcc = np.nan_to_num((c / prev_c - 1).astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
            self.rco = np.nan_to_num((c / o - 1).astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
            self.c64, self.h64 = c, h
        self._hc: dict[int, np.ndarray] = {}
        self._val20 = val20
        self.R, self.H = {}, {}
        for hd in HOLDS:
            ex = np.full_like(c, np.nan)
            ex[: self.T - hd] = c[hd:]
            hmax = np.full_like(c, np.nan)
            hh = pd.DataFrame(h).rolling(hd, min_periods=hd).max().to_numpy()   # hh[t] = max(h[t-hd+1..t])
            hmax[: self.T - hd] = hh[hd:]                                       # → max(h[t+1..t+hd])
            with np.errstate(invalid="ignore", divide="ignore"):
                self.R[hd] = (ex / self.entry - 1).astype(np.float32)
                self.H[hd] = (hmax / self.entry - 1).astype(np.float32)

    def ensure_hold(self, hd: int):
        """전략 진화용 HOLDS 밖의 보유기간(혜안 1~5일 예상 등)을 필요할 때 계산."""
        if hd in self.R:
            return
        c, h = self.c64, self.h64
        ex = np.full_like(c, np.nan)
        ex[: self.T - hd] = c[hd:]
        hmax = np.full_like(c, np.nan)
        hh = pd.DataFrame(h).rolling(hd, min_periods=hd).max().to_numpy()
        hmax[: self.T - hd] = hh[hd:]
        with np.errstate(invalid="ignore", divide="ignore"):
            self.R[hd] = (ex / self.entry - 1).astype(np.float32)
            self.H[hd] = (hmax / self.entry - 1).astype(np.float32)

    # ── 점수 ────────────────────────────────────────────────
    def score_rows(self, g: Genome, rows: np.ndarray) -> np.ndarray:
        s = np.zeros((len(rows), self.N), np.float32)
        for f, sign, w in g.genes:
            r = self.ranks.get(f)
            if r is None:
                return np.full((len(rows), self.N), np.nan, np.float32)
            x = r[rows]
            s += w * (x if sign > 0 else 1 - x)
        return s

    def period_returns(self, g: Genome, rows: np.ndarray) -> np.ndarray:
        """rows 의 각 리밸런스 날짜에서 종목별 실현 순수익 (T_sel × N), 선택 안 된 칸 NaN."""
        R = self.R[g.hold][rows]
        if g.exit != "time":
            tp = int(g.exit[2:]) / 100
            R = np.where(self.H[g.hold][rows] >= tp, tp, R)
        return R - self.drag

    def evaluate(self, g: Genome, lo: int, hi: int, offset: int = 0, keep_picks=False) -> dict:
        hd = g.hold
        rows = np.arange(lo + offset, min(hi, self.T - hd - 1), hd)
        if len(rows) < 3:
            return {"n": 0, "rows": rows, "ex": np.array([]), "net": np.array([]), "mkt": np.array([])}
        S = self.score_rows(g, rows)
        E = self.elig[rows] & np.isfinite(S)
        Rn = self.period_returns(g, rows)
        Rraw = self.R[hd][rows]
        E &= np.isfinite(Rn)
        on = gate(g.regime, self.regimes[rows])
        net, mkt, nsel, picks = np.zeros(len(rows)), np.zeros(len(rows)), np.zeros(len(rows), int), []
        for i in range(len(rows)):
            ok = np.where(E[i])[0]
            if len(ok) < 10:
                net[i] = mkt[i] = np.nan
                continue
            mkt[i] = np.nanmean(Rraw[i, ok])   # 벤치마크 = 비용·익절 없는 동일가중 보유
            if not on[i]:
                net[i] = 0.0
                picks.append([])
                continue
            k = max(3, int(round(g.top_q * len(ok))))
            sel = ok[np.argpartition(-S[i, ok], k - 1)[:k]]
            net[i] = float(np.mean(Rn[i, sel]))
            nsel[i] = k
            if keep_picks:
                picks.append(sel.tolist())
        m = np.isfinite(net)
        out = {"n": int(m.sum()), "rows": rows[m], "net": net[m], "mkt": mkt[m], "ex": (net - mkt)[m],
               "nsel": nsel[m], "invested": float(on[m].mean()) if m.any() else 0.0}
        if keep_picks:
            out["picks"] = picks
        return out

    # ── 일별 트랜치 엔진 (법정·금고·전방 검증용) ───────────────────
    def _hcum(self, j: int) -> np.ndarray:
        """Hc[j][r] = max(high[r+1..r+j]) / entry[r] − 1"""
        if j not in self._hc:
            hh = pd.DataFrame(self.h64).rolling(j, min_periods=j).max().to_numpy()
            out = np.full_like(hh, np.nan)
            out[: self.T - j] = hh[j:]
            with np.errstate(invalid="ignore", divide="ignore"):
                self._hc[j] = (out / self.entry - 1).astype(np.float32)
        return self._hc[j]

    def select(self, g: Genome, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """각 신호일의 매수 종목 (불리언 행렬)과 바구니 크기."""
        S = self.score_rows(g, rows)
        E = self.elig[rows] & np.isfinite(S)
        on = gate(g.regime, self.regimes[rows])
        P = np.zeros((len(rows), self.N), bool)
        k = np.zeros(len(rows), int)
        for i in range(len(rows)):
            ok = np.flatnonzero(E[i])
            if len(ok) < 10 or not on[i]:
                continue
            kk = max(3, int(round(g.top_q * len(ok))))
            P[i, ok[np.argpartition(-S[i, ok], kk - 1)[:kk]]] = True
            k[i] = kk
        return P, k

    def daily(self, g: Genome, lo: int, hi: int) -> dict:
        """매일 1/hold 씩 새 트랜치를 사고 hold 일 뒤 파는 '계단식 장부'의 일별 수익.
        겹치는 보유를 독립 표본으로 세지 않으므로 t 값이 부풀지 않는다 (자기상관은 Newey–West 로 보정)."""
        hd = g.hold
        hi = min(hi, self.T)
        r0 = max(0, lo - hd)
        rows = np.arange(r0, hi - 1)
        if hi - lo < 20:
            return {"n": 0, "days": np.array([], int), "ret": np.array([]), "bench": np.array([]), "ex": np.array([])}
        P, k = self.select(g, rows)
        W = P / np.maximum(k, 1)[:, None]                         # 트랜치 내 동일가중
        days = np.arange(lo, hi)
        port = np.zeros(len(days))
        tp = int(g.exit[2:]) / 100 if g.exit != "time" else None
        for j in range(1, hd + 1):
            src = days - j - r0                                    # 이 날 j번째 날을 맞는 트랜치의 행
            okr = (src >= 0) & (src < len(rows))
            if not okr.any():
                continue
            Wj = np.zeros((len(days), self.N), np.float32)
            Wj[okr] = W[src[okr]]
            R = (self.rco[days] - self.drag) if j == 1 else self.rcc[days]
            if tp is not None:
                hc = np.zeros((len(days), self.N), np.float32)
                hc[okr] = np.nan_to_num(self._hcum(j)[rows[src[okr]]], nan=-1)
                prev = np.full_like(hc, -1)
                if j > 1:                                          # 같은 트랜치의 전일까지 최고가
                    prev[okr] = np.nan_to_num(self._hcum(j - 1)[rows[src[okr]]], nan=-1)
                done = prev >= tp                                  # 이미 익절 → 현금
                hit = (hc >= tp) & ~done
                # 익절일 수익 = (1+tp) / (전일종가/진입가) − 1
                if j == 1:
                    rt = np.full_like(hc, tp) - self.drag
                else:
                    base = np.ones_like(hc)
                    rr = rows[np.clip(src, 0, len(rows) - 1)]
                    with np.errstate(invalid="ignore", divide="ignore"):
                        base[okr] = (self.c64[days[okr] - 1] / self.entry[rr[okr]])
                    rt = np.nan_to_num((1 + tp) / base - 1)
                R = np.where(done, 0.0, np.where(hit, rt, R))
            port += (Wj * R).sum(1) / hd
        el = self.elig[days - 1] if lo > 0 else self.elig[days]
        cnt = el.sum(1)
        bench = np.where(cnt > 0, (self.rcc[days] * el).sum(1) / np.maximum(cnt, 1), 0.0)
        return {"n": len(days), "days": days, "ret": port, "bench": bench, "ex": port - bench,
                "exposure": float((k[days - 1 - r0] > 0).mean())}

    def picks_on(self, g: Genome, t: int) -> list[int]:
        """t일 장 마감 기준 매수 대상 (실시간 운용용). 국면 필터에 막히면 빈 목록."""
        if not gate(g.regime, self.regimes[[t]])[0]:
            return []
        s = self.score_rows(g, np.array([t]))[0]
        val20 = self._val20[t]
        ok = np.where(np.isfinite(s) & np.isfinite(self.p["close"][t]) &
                      ((val20 >= CFG.min_value_krw) | (self.elig.mean() < 0.06)))[0]
        if len(ok) < 10:
            return []
        k = max(3, int(round(g.top_q * len(ok))))
        return ok[np.argsort(-s[ok])[:k]].tolist()


def monthly(res: dict, dates: pd.DatetimeIndex, key="ex") -> pd.Series:
    """기간 수익을 진입 월별로 합산 — 서로 다른 보유기간 전략을 같은 달력에서 비교(PBO 용)."""
    if res["n"] == 0:
        return pd.Series(dtype=float)
    s = pd.Series(res[key], index=dates[res["rows"]])
    return s.groupby(s.index.to_period("M")).sum()
