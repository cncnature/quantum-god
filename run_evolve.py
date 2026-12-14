"""주간 진화: 탐색 → 법정 → 금고 → 투기장 편입.   python run_evolve.py [--gens 25] [--pop 64]"""
from __future__ import annotations

import argparse
import time
from collections import Counter

import numpy as np

from qgod import evolve, features, notify, pipeline, stats
from qgod.arena import Arena
from qgod.config import CFG
from qgod.data import dump_json
from qgod.genome import Genome, similarity


def gene_atlas(lab, feats, w) -> list[dict]:
    """유전자 지도: 특징 하나만 썼을 때(부호·보유기간 최선) 탐색 구간 성과 — 대시보드용 참고치."""
    out = []
    lo, hi = w["explore"]
    for f in feats:
        best = None
        for s in (1, -1):
            for h in (5, 20):
                d = lab.daily(Genome(((f, s, 1),), 0.2, h), lo, hi)
                t = stats.tstat_nw(d["ex"], h)
                if best is None or t > best["t"]:
                    best = {"feature": f, "sign": s, "hold": h, "t": round(t, 2), "ann": float(d["ex"].mean() * 250)}
        desc, ref = features.CATALOG.get(f, ("", ""))
        out.append({**best, "ko": features.KO.get(f, f), "desc": desc, "ref": ref})
    return sorted(out, key=lambda x: -x["t"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gens", type=int, default=CFG.generations)
    ap.add_argument("--pop", type=int, default=CFG.pop_size)
    ap.add_argument("--seed", type=int, default=int(time.time()) % 100000)
    ap.add_argument("--no-notify", action="store_true")
    a = ap.parse_args()
    evolve_once(None, a.gens, a.pop, a.seed, not a.no_notify)


def evolve_once(panel, gens, pop, seed, send=True, log=print):
    CFG.ensure_dirs()
    t0 = time.time()
    log("① 데이터·특징")
    p, F, R, labels, lab, feats = pipeline.build(panel)
    last = str(p.dates[-1].date())
    arena = Arena()
    since = arena.vault.get("since")
    n_since = int((p.dates > np.datetime64(since)).sum()) if since else 0
    arena.refresh_vault(last, n_since)
    log(f"   {p.N}종목 × {p.T}일 ({p.dates[0].date()}~{last}) · 특징 {len(feats)}개")

    log("② 진화")
    ev = evolve.Evolver(lab, feats, arena.ledger, arena.dead_genomes(), arena.alive_genomes(), seed=seed)
    cands = ev.run(gens, pop, log=log)
    log(f"③ 법정 — 후보 {len(cands)}개")
    alive = arena.alive_genomes()

    def pre_vault(g):
        if g.gid in arena.s["strategies"]:
            return "이미 운용 중인 전략"
        if any(similarity(g, a) > 0.5 for a in alive):
            return "운용 중인 전략과 구성이 비슷함"
        rho = evolve.return_corr(lab, g, alive)
        if rho > 0.7:
            return f"운용 중인 전략과 수익 흐름이 {rho:.0%} 겹침"
        return None

    res = evolve.court(lab, cands, arena.ledger, arena.vault, evolve.pbo_pool(ev), pre_vault=pre_vault)
    admitted = arena.admit(res, last, corr_fn=lambda g, others: evolve.return_corr(lab, g, others))
    for r in res["rows"]:
        r["track"] = "전체 기간"

    # ② 수급 트랙 — 외국인·기관 자료는 2023-06 부터라 전체 기간 학습에서 빠진다. 자료가 있는 기간만으로 한 번 더.
    short = [k for k in ("frgn_hold", "frgn_chg", "flow_5d", "frgn_streak") if k in R and k not in feats]
    hist2 = None
    if short:
        cov = np.isfinite(R[short[0]]).mean(axis=1)
        start = int(np.argmax(cov > 0.5)) if (cov > 0.5).any() else None
        if start is not None and p.T - start >= 500:
            log(f"② 수급 트랙 — {p.dates[start].date()} 이후 {p.T - start}일")
            p2, F2, R2, L2, lab2, feats2 = pipeline.build(p.tail(p.T - start + 260))
            feats2 = sorted(set(feats2) | {k for k in short if k in R2})
            ev2 = evolve.Evolver(lab2, feats2, arena.ledger, arena.dead_genomes(), arena.alive_genomes(), seed=seed + 1)
            c2 = ev2.run(gens, pop, log=log)
            alive = arena.alive_genomes()
            res2 = evolve.court(lab2, c2, arena.ledger, arena.vault, evolve.pbo_pool(ev2), pre_vault=pre_vault)
            admitted += arena.admit(res2, last, corr_fn=lambda g, others: evolve.return_corr(lab2, g, others))
            for r in res2["rows"]:
                r["track"] = "수급 기간"
            res["rows"] += res2["rows"]
            res["windows_flow"] = res2["windows"]
            res["pbo_flow"] = res2["pbo"].get("pbo")
            hist2 = ev2.history
            ev.cache.update(ev2.cache)
            ev.gmap.update(ev2.gmap)
    for r in res["rows"]:
        mark = "🏛️ 채택" if r["gid"] in admitted else ("✅ 통과" if r["promote"] else "❌")
        log(f"   {mark} {r['label'][:60]}  확신도 {r['court_t']}  운 보정 {r['dsr']:.0%}  {'; '.join(r['reasons'])}")
    log(f"   PBO {res['pbo'].get('pbo')}  유효시도 {res['n_eff_trials']}  금고열람 {res['vault_peeks']}/{res['vault_budget']}")

    top = sorted(ev.cache.values(), key=lambda f: -f["fit"])[:60]
    usage = Counter(f for x in top for f in ev.gmap[x["gid"]].features)
    run = {"date": last, "ran_at": time.strftime("%Y-%m-%d %H:%M"), "seed": seed, "gens": gens, "pop": pop,
           "evaluated": len(ev.cache), "admitted": admitted, "pbo": res["pbo"].get("pbo"),
           "n_eff": res["n_eff_trials"], "sec": round(time.time() - t0, 1)}
    arena.s["runs"] = (arena.s.get("runs", []) + [run])[-60:]
    arena.save()
    dump_json({"run": run, "history": ev.history, "court": {k: v for k, v in res.items() if k != "pbo"} | {
        "pbo": {"pbo": res["pbo"].get("pbo"), "n": res["pbo"].get("n"), "logits": res["pbo"].get("logits", [])[:70]}},
        "usage": usage.most_common(), "atlas": gene_atlas(lab, feats, evolve.windows(lab.T)), "history_flow": hist2,
        "runs": arena.s["runs"], "source": CFG.data_source}, CFG.docs_data / "evolution.json")
    log(f"완료 {time.time() - t0:.0f}초")
    if send:
        lines = [f"🧬 퀀텀의 신 주간 전략 개발 ({last})", f"새로 시험한 전략 {len(ev.cache)}개 · 누적 시험 {res['n_eff_trials']}종"]
        lines += [f"🏛️ 새 전략 채택: {r['label']} (확신도 {r['court_t']}, 운 보정 {r['dsr']:.0%})" for r in res["rows"] if r["gid"] in admitted]
        if not admitted:
            lines.append("채택된 전략 없음 — 근거가 부족하면 사지 않습니다.")
        notify.send("\n".join(lines))
    return res, admitted


if __name__ == "__main__":
    main()
