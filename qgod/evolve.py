"""진화 엔진 + 법정(Court) + 금고(Vault).

시간축을 셋으로 자른다:   [── 탐색 60% ──|── 법정 25% ──|── 금고 15% ──]
1. 진화는 탐색 구간만 본다. 적합도 = 초과수익 t(Newey–West) − 복잡도 − '무덤 유사도'(이미 죽은 전략 닮음)
   − '쏠림'(살아 있는 전략 닮음) + 구간 안정성(탐색 구간 4등분 중 플러스 칸 비율).
2. 법정은 상위 후보만, 처음 보는 구간에서 판정: t ≥ 2, Deflated Sharpe ≥ 0.90(지금까지의 유효 시도 수 반영),
   Benjamini–Hochberg FDR 10%, 배치 전체 PBO ≤ 0.5.
3. 금고는 법정 통과자만 한 번 열어 본다. 열람 횟수는 영구 기록되고, 예산을 넘으면 금고가 '오염'된 것으로 보고 승격을 멈춘다.

모든 수익 계산은 backtest.Lab.daily (매일 1/hold 씩 사고파는 계단식 장부) 기준.
"""
from __future__ import annotations

import math
import random
import time

import numpy as np
import pandas as pd
from scipy import stats as st

from . import stats
from .backtest import Lab
from .config import CFG
from .genome import EVIDENCE_PRIORS, Genome, crossover, mutate, random_genome, similarity

SQ250 = math.sqrt(250)


def windows(T: int) -> dict:
    e = int(T * CFG.explore_frac)
    c = int(T * (CFG.explore_frac + CFG.court_frac))
    return {"explore": (260, e), "court": (e, c), "vault": (c, T)}   # 앞 260일은 52주 특징 준비 기간


def monthly_ex(lab: Lab, d: dict) -> pd.Series:
    if d["n"] == 0:
        return pd.Series(dtype=float)
    s = pd.Series(d["ex"], index=lab.p.dates[d["days"]])
    return s.groupby(s.index.to_period("M")).sum()


def dsr_inputs(ledger: dict, explore_days: int) -> tuple[int, float]:
    """거짓 전략 정리(False Strategy Theorem, Bailey & López de Prado 2014):
    아무 실력 없는 전략 N개를 시험하면 최고 SR 은 운만으로 E[max] 까지 올라간다.
    - N = 유효 시도 수 = 구조 군집(특징 집합 × 보유기간) 수 (이웃 변형을 독립 시도로 세지 않음)
    - V[SR] = 귀무가설 하 SR 추정 분산 = 250 / 탐색일수 (연환산 단위)"""
    n = max(2, len(ledger.get("clusters", [])) or ledger.get("n", 2))
    return n, 250.0 / max(60, explore_days)


class Evolver:
    def __init__(self, lab: Lab, feats: list[str], ledger: dict, dead: list[Genome], alive: list[Genome], seed=7):
        self.lab, self.feats, self.ledger = lab, feats, ledger
        self.dead, self.alive = dead, alive
        self.rng = random.Random(seed)
        self.w = windows(lab.T)
        self.cache: dict[str, dict] = {}
        self.gmap: dict[str, Genome] = {}
        self.history: list[dict] = []

    def fitness(self, g: Genome) -> dict:
        self.gmap.setdefault(g.gid, g)
        if g.gid in self.cache:
            return self.cache[g.gid]
        lo, hi = self.w["explore"]
        d = self.lab.daily(g, lo, hi)
        ex = d["ex"]
        res = {"gid": g.gid, "n": len(ex)}
        if len(ex) < 120 or d.get("exposure", 0) < 0.2:
            res.update(fit=-9.0, t=0.0, mean=0.0, stab=0.0, sr=0.0)
        else:
            t = stats.tstat_nw(ex, g.hold)
            stab = float(np.mean([x.mean() > 0 for x in np.array_split(ex, 4)]))
            grave = max([similarity(g, x) for x in self.dead] or [0.0])
            crowd = max([similarity(g, x) for x in self.alive if x.gid != g.gid] or [0.0])
            fit = (min(t, 6.0) + 1.5 * (stab - 0.5) - CFG.lam_complexity * (g.complexity - 1)
                   - 2 * CFG.lam_graveyard * grave - 2 * CFG.lam_crowding * crowd)
            res.update(fit=float(fit), t=t, mean=float(ex.mean()), stab=stab, grave=grave, crowd=crowd,
                       sr=stats.sharpe(ex) * SQ250, exposure=d["exposure"])
        # 시도 장부 (전 실행 누적) — DSR 의 '몇 번 시도했나'
        L = self.ledger
        L["n"] = L.get("n", 0) + 1
        L.setdefault("srs", []).append(round(res["sr"], 3))
        del L["srs"][:-20000]
        key = "|".join(sorted(g.features)) + f"@{g.hold}"
        cl = L.setdefault("clusters", [])
        if key not in cl:
            cl.append(key)
        self.cache[g.gid] = res
        return res

    def _pick(self, pop, fits):
        cand = self.rng.sample(range(len(pop)), CFG.tournament)
        return pop[max(cand, key=lambda i: fits[i]["fit"])]

    def run(self, generations=None, pop_size=None, log=print) -> list[tuple[Genome, dict]]:
        G = generations or CFG.generations
        P = pop_size or CFG.pop_size
        pop = [p for p in EVIDENCE_PRIORS if all(f in self.feats for f in p.features)]
        pop += list(self.alive)
        while len(pop) < P:
            pop.append(random_genome(self.feats, self.rng, CFG.max_genes))
        t0 = time.time()
        for gen in range(G):
            fits = [self.fitness(g) for g in pop]
            order = np.argsort([-f["fit"] for f in fits])
            best = fits[order[0]]
            self.history.append({"gen": gen, "best": round(best["fit"], 3), "best_t": round(best["t"], 2),
                                 "median": round(float(np.median([f["fit"] for f in fits])), 3),
                                 "uniq": len({g.gid for g in pop}), "label": pop[order[0]].label()})
            if gen % 5 == 0 or gen == G - 1:
                log(f"  세대 {gen:>2}  최고 {best['fit']:+.2f} (t {best['t']:.2f})  {pop[order[0]].label()}")
            elites = []
            for i in order:                     # 서로 너무 닮은 엘리트는 하나만 (다양성 보존)
                if all(similarity(pop[i], e) < 0.9 for e in elites):
                    elites.append(pop[i])
                if len(elites) >= CFG.elite:
                    break
            nxt = list(elites)
            while len(nxt) < P:
                r = self.rng.random()
                if r < 0.45:
                    child = crossover(self._pick(pop, fits), self._pick(pop, fits), self.rng, CFG.max_genes)
                    if self.rng.random() < 0.5:
                        child = mutate(child, self.feats, self.rng, CFG.max_genes)
                elif r < 0.9:
                    child = mutate(self._pick(pop, fits), self.feats, self.rng, CFG.max_genes)
                else:
                    child = random_genome(self.feats, self.rng, CFG.max_genes)   # 이민자: 국소 최적 탈출
                nxt.append(child)
            pop = nxt
        log(f"  진화 {G}세대 · 고유 전략 {len(self.cache)}개 평가 · {time.time() - t0:.1f}초")
        out = []
        for f in sorted(self.cache.values(), key=lambda f: -f["fit"]):
            g = self.gmap[f["gid"]]
            if f["fit"] < 0.5:
                break
            if all(similarity(g, o[0]) < 0.8 for o in out):
                out.append((g, f))
            if len(out) >= CFG.court_top_k:
                break
        return out


def pbo_pool(ev: "Evolver", k: int = 40) -> list[Genome]:
    """PBO 표본: 진화가 평가한 전체 개체를 적합도 순으로 고르게 뽑는다 (좋은 것·나쁜 것 모두).
    비슷한 우승 후보끼리만 비교하면 순위가 우연이라 무의미하고, 비용 때문에 확정적으로 지는 전략을 넣으면 PBO 가 거짓으로 낮아진다 → 적합도 > 0 인 개체만."""
    ranked = [ev.gmap[f["gid"]] for f in sorted(ev.cache.values(), key=lambda f: -f["fit"]) if f["fit"] > 0]
    if len(ranked) <= k:
        return ranked
    idx = np.unique(np.linspace(0, len(ranked) - 1, k).round().astype(int))
    return [ranked[i] for i in idx]


def court(lab: Lab, cands: list[tuple[Genome, dict]], ledger: dict, vault_state: dict,
          pool: list[Genome] | None = None, pre_vault=None, vault_per_run: int = 3) -> dict:
    """pre_vault(g) → 사유 문자열이면 금고를 열지 않는다 (이미 비슷한 전략이 살아 있으면 열람 예산 낭비 방지)."""
    w = windows(lab.T)
    n_eff, var_sr = dsr_inputs(ledger, w["explore"][1] - w["explore"][0])
    sr0_ann = stats.expected_max_sr(n_eff, var_sr)
    rows, pvals, cols = [], [], []
    for g, f in cands:
        d = lab.daily(g, *w["court"])
        ex = d["ex"]
        t = stats.tstat_nw(ex, g.hold)
        p = float(1 - st.norm.cdf(t))
        dsr = stats.psr(ex, sr0_ann / SQ250) if len(ex) > 20 else 0.0
        rows.append({"gid": g.gid, "label": g.label(), "genome": g.to_dict(), "fit": round(f["fit"], 3),
                     "explore_t": round(f["t"], 2), "explore_ann": f["mean"] * 250,
                     "court_days": d["n"], "court_ann": float(ex.mean() * 250) if len(ex) else 0.0,
                     "court_t": round(t, 2), "court_p": p, "court_sr": round(stats.sharpe(ex) * SQ250, 2),
                     "court_daily_mean": float(ex.mean()) if len(ex) else 0.0,
                     "court_daily_sd": float(ex.std(ddof=1)) if len(ex) > 2 else 0.0,
                     "dsr": round(dsr, 3), "exposure": round(d.get("exposure", 0), 2)})
        pvals.append(p)
    fdr = stats.bh_fdr(pvals, CFG.fdr_q)
    pbo = {"pbo": float("nan"), "n": 0}
    lo, hi = w["explore"][0], w["court"][1]
    for g in (pool or [c[0] for c in cands]):
        cols.append(monthly_ex(lab, lab.daily(g, lo, hi)))
    if len(cols) >= 4:
        M = pd.concat(cols, axis=1).dropna()
        if len(M) >= 16:
            pbo = stats.pbo_cscv(M.to_numpy(), S=8)
    batch_ok = not (pbo["pbo"] == pbo["pbo"] and pbo["pbo"] > CFG.pbo_max)
    peeks = vault_state.get("peeks", 0)
    opened = 0
    order = sorted(range(len(rows)), key=lambda i: -rows[i]["dsr"])     # 금고는 DSR 높은 순으로만 연다
    rows = [rows[i] for i in order]
    fdr = [fdr[i] for i in order]
    cands = [cands[i] for i in order]
    for row, ok_fdr, (g, _) in zip(rows, fdr, cands):
        why = []
        if row["court_ann"] <= 0:
            why.append("검증 기간에 시장보다 못 벌었음")
        if row["court_t"] < CFG.court_t_min:
            why.append(f"확신도 {row['court_t']} — 기준 {CFG.court_t_min} 미달")
        if row["dsr"] < CFG.dsr_min:
            why.append(f"운 보정 점수 {row['dsr']:.0%} — 기준 {CFG.dsr_min:.0%} 미달")
        if not ok_fdr:
            why.append("여러 후보 동시 검사 보정에서 탈락")
        if not batch_ok:
            why.append(f"이번 후보 묶음의 과적합 확률 {pbo['pbo']:.0%} — {CFG.pbo_max:.0%} 초과")
        row["court_pass"] = not why
        row["vault"] = None
        skip = pre_vault(g) if (row["court_pass"] and pre_vault) else None
        if skip:
            why.append(skip)
        elif row["court_pass"] and opened >= vault_per_run:
            why.append(f"이번 회차 최종 확인 {vault_per_run}회 다 씀 — 다음 회차에 다시 심사")
        elif row["court_pass"]:
            if peeks >= CFG.vault_peek_budget:
                why.append("최종 확인 기회 소진 — 새 데이터가 쌓일 때까지 대기")
            else:
                vd = lab.daily(g, *w["vault"])
                peeks += 1
                opened += 1
                vm = float(vd["ex"].mean() * 250) if vd["n"] else 0.0
                row["vault"] = {"days": vd["n"], "ann": vm, "t": round(stats.tstat_nw(vd["ex"], g.hold), 2)}
                if vd["n"] < 20 or vm <= 0:
                    why.append("최종 확인 기간에 시장보다 못 벌었음")
        row["promote"] = not why
        row["reasons"] = why
    vault_state["peeks"] = peeks
    return {"rows": rows, "pbo": pbo, "batch_ok": batch_ok, "n_eff_trials": n_eff, "n_raw_trials": ledger.get("n", 0),
            "sr0_ann": round(sr0_ann, 2), "vault_peeks": peeks, "vault_budget": CFG.vault_peek_budget,
            "windows": {k: [str(lab.p.dates[a].date()), str(lab.p.dates[min(b, lab.T) - 1].date())]
                        for k, (a, b) in w.items()}}


def forward_court(lab: Lab, ledger: dict, min_days: int = 60, t_min: float = 2.8) -> list[dict]:
    """전방 전용 유전자(외부 시스템·공시 신호) 판정 — 기록이 쌓인 구간에서만.
    방향 2개(높을수록 / 낮을수록) × 보유기간 3개(1·5·10일) = 6번 시험하므로,
    한 방향만 볼 때(2.5)보다 기준을 올려 확신도 2.8 이상이어야 통과한다 (시험 횟수가 늘면 운으로 걸릴 확률도 커지므로)."""
    from .features import KO
    out = []
    for name, r in lab.ranks.items():
        if not name.startswith("ext_"):
            continue
        logged = np.flatnonzero(np.isfinite(r).any(axis=1))
        if len(logged) < min_days:
            out.append({"gene": name, "days": int(len(logged)), "status": f"기록 중 ({len(logged)}/{min_days}일)"})
            continue
        lo = int(logged[0])
        trials = []
        for sign in (1, -1):
            for hold in (1, 5, 10):
                g = Genome(((name, sign, 1),), 0.10, hold, "time", "any", "forward")
                d = lab.daily(g, lo + 1, lab.T)
                trials.append((stats.tstat_nw(d["ex"], hold), g, d))
                ledger["n"] = ledger.get("n", 0) + 1
        t, g, d = max(trials, key=lambda x: x[0])
        sign = g.genes[0][1]
        side = "높을수록" if sign > 0 else "낮을수록"
        ok = t >= t_min and d["ex"].mean() > 0
        both = {f"{'높을수록' if s > 0 else '낮을수록'}": round(max(x[0] for x in trials if x[1].genes[0][1] == s), 2)
                for s in (1, -1)}
        out.append({"gene": name, "days": int(len(logged)), "hold": g.hold, "sign": sign, "side": side,
                    "t": round(t, 2), "ann": float(d["ex"].mean() * 250), "both": both,
                    "status": (f"통과 → 시험 운용 ({side})" if ok else f"아직 효과 불확실 (최선: {side}·{g.hold}일, 확신도 {t:.2f})"),
                    "promote": ok, "genome": g.to_dict(), "label": g.label(),
                    "court_ann": float(d["ex"].mean() * 250), "court_t": round(t, 2),
                    "court_sr": round(stats.sharpe(d["ex"]) * SQ250, 2), "dsr": 0.0,
                    "court_daily_mean": float(d["ex"].mean()), "court_daily_sd": float(d["ex"].std(ddof=1)),
                    "explore_t": 0.0, "vault": None,
                    "reasons": [] if ok else [f"실시간 확신도 {t:.2f} — 기준 {t_min} 미달 (양방향 6회 시험)"]})
    return out


def return_corr(lab: Lab, g: Genome, others: list[Genome]) -> float:
    """수익 기반 독창성: 법정 구간 일별 초과수익 상관계수의 최댓값 (구조가 달라도 같은 돈을 버는 전략 차단)."""
    if not others:
        return 0.0
    w = windows(lab.T)
    a = lab.daily(g, *w["court"])["ex"]
    best = 0.0
    for o in others:
        b = lab.daily(o, *w["court"])["ex"]
        if len(a) == len(b) and len(a) > 20 and a.std() > 0 and b.std() > 0:
            best = max(best, float(np.corrcoef(a, b)[0, 1]))
    return best
