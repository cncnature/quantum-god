"""자금 배분: 전략 간 톰슨 샘플링 × 분수 켈리 → 종목 목표 비중.

1. 전략별 '일 초과수익' 사후분포 = 정규 사전(법정 성과를 절반 할인) + 전방 성과로 갱신 (켤레 정규 갱신)
2. 사후분포에서 표본 하나를 뽑아(Thompson 1933; 잡음 ½, 주 단위 고정) 켈리 비중 μ/σ² 계산 → ¼ 켈리, 전략당 상한 40%
   ─ 탐색과 활용의 균형: 불확실한 신참도 가끔 자금을 받아 검증 기회를 얻는다
3. 현재 국면에서 과거 성과가 뚜렷이 나빴던 전략은 0 (국면 조건부 배분)
4. 그림자(incubating) 전략은 합계 10% 이내 소액만
5. 종목 비중 = Σ 전략비중 × (그 전략의 현재 바구니 내 1/k), 종목당 상한 10%, 최대 25종목
"""
from __future__ import annotations

import numpy as np

from .backtest import Lab
from .config import CFG
from .genome import Genome
from .regime import gate


def thompson_weights(arena_alive: dict, seed: int) -> dict[str, dict]:
    rng = np.random.default_rng(seed)
    raw = {}
    for gid, st in arena_alive.items():
        c = st["court"]
        sd = max(1e-4, c["court_daily_sd"])
        m0, v0 = 0.5 * c["court_daily_mean"], (sd ** 2) / 250         # 사전: 법정 성과 절반, 1년치 확신
        fw = st.get("forward", {})
        n = fw.get("days", 0)
        mf = fw.get("ann", 0.0) / 250
        v_post = 1 / (1 / v0 + n / sd ** 2)
        m_post = v_post * (m0 / v0 + n * mf / sd ** 2)
        draw = m_post + 0.5 * np.sqrt(v_post) * rng.standard_normal()   # 부분 톰슨: 탐색 잡음을 절반으로 (회전율 억제)
        kelly = max(0.0, draw) / (sd ** 2) * CFG.kelly_frac
        if st["status"] == "probation":
            kelly *= 0.5
        raw[gid] = {"m_post": m_post, "sd_post": float(np.sqrt(v_post)), "draw": float(draw), "kelly": kelly,
                    "status": st["status"]}
    tot = sum(r["kelly"] for r in raw.values())
    if tot <= 0:
        for r in raw.values():
            r["w"] = 0.0
        return raw
    for r in raw.values():
        r["w"] = min(CFG.max_strategy_w, r["kelly"] / tot)
    inc = [r for r in raw.values() if r["status"] == "incubating"]
    inc_tot = sum(r["w"] for r in inc)
    if inc_tot > CFG.incubating_cap:
        for r in inc:
            r["w"] *= CFG.incubating_cap / inc_tot
    return raw


def current_basket(lab: Lab, g: Genome, born_idx: int, t: int) -> tuple[list[int], int]:
    """이 전략이 오늘(t) 들고 있어야 할 계단식 장부의 종목 — 최근 hold 개 트랜치의 합집합(비중 포함)."""
    w = np.zeros(lab.N)
    rows = np.arange(max(0, t - g.hold + 1), t + 1)
    P, k = lab.select(g, rows)
    for i in range(len(rows)):
        if k[i]:
            w[P[i]] += 1.0 / k[i] / g.hold
    return w


def build_targets(lab: Lab, arena_alive: dict, alloc: dict, risk_scale: float) -> dict:
    t = lab.T - 1
    stock_w = np.zeros(lab.N)
    per_strategy = {}
    for gid, st in arena_alive.items():
        a = alloc.get(gid, {}).get("w", 0.0)
        if a <= 0:
            continue
        g = Genome.from_dict(st["genome"])
        if not gate(g.regime, lab.regimes[[t]])[0]:
            per_strategy[gid] = {"w": a, "names": [], "note": "국면 필터로 휴식"}
            continue
        bw = current_basket(lab, g, 0, t)
        stock_w += a * bw
        top = np.argsort(-bw)[:8]
        per_strategy[gid] = {"w": a, "names": [lab.p.names[i] for i in top if bw[i] > 0]}
    intended = float(stock_w.sum()) * risk_scale
    order = np.argsort(-stock_w)
    keep = order[: CFG.max_positions]
    w = np.zeros(lab.N)
    w[keep] = stock_w[keep]
    for _ in range(5):                                   # 상위 종목만 남긴 뒤 의도한 총노출로 재정규화 + 종목 상한
        if w.sum() <= 0:
            break
        w = np.minimum(w * intended / w.sum(), CFG.max_stock_w)
    final = {lab.p.codes[i]: float(w[i]) for i in keep if w[i] > 0.002}
    return {"weights": final, "gross": float(sum(final.values())), "per_strategy": per_strategy}
