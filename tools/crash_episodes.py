"""급락장 낙폭주 — 급락 에피소드별 확인 ('그 당시' 유니버스, 생존편향 제거 패널).

  python tools\\crash_episodes.py          # 서버 PC (먼저 mine_conditions.py all --universe pit 로 패널이 있어야 함)

사전 등록 (2026-12-15 19:35, 에피소드 결과를 보기 전에 고정 — 결과를 보고 바꾸지 않음):
  급락장       regime.classify 의 'bear_vol' (시장 지수가 120일선 아래 & 20일 변동성이 1년 중앙값 위)
  에피소드     급락장 날이 이어진 구간. 10거래일 이하 끊김은 같은 에피소드로 묶고, 5거래일 미만 에피소드는 버림
  묶음 조건    낙폭 지표 4개(구름 위 거리·3개월 상승세·이동평균 정배열·52주 고점 근접도)의 순위 평균을
               그날 유니버스 안에서 다시 순위 → 하위 20%
               (대탐색 상위의 한 변형을 고르면 또 하나의 과최적화라 4개를 똑같이 섞음)
  보유·비용    다음 날 시가 진입, 20거래일 보유, 왕복 0.35% (참고로 0.6%·1.0%도 표시)
  에피소드 성과  에피소드 안 각 날짜의 '신호 종목 평균 − 유니버스 평균' 을 에피소드 안에서 평균
  등록 기준 (모두 만족해야 추적 장부에 사전 등록):
    ① 초과가 플러스인 에피소드 비율 ≥ 60%
    ② 가장 좋았던 에피소드 하나를 빼도 에피소드 평균 초과 > 0
    ③ 앞 기간(~2020)과 뒤 기간(2021~) 각각 에피소드 평균 초과 > 0
    ④ 비용 0.35% 뺀 에피소드 평균 수익 > 0

수정 (2026-12-15 20:30): 처음 실행(19:50·20:13)은 장세 판정 지수에 그 달 유니버스 밖 종목(밀려난 종목 약 1,100개)이
  섞여 있었음 → 실시간 운용(지금 상위 600 지수)과 기준이 달랐음. 장세를 그 달 유니버스 지수로 다시 계산.
  위 사전 등록 기준은 그대로 적용하고, 결과가 기준에 못 미치면 전진 추적 등록을 철회한다.

추가 점검 (2026-12-15 19:55, 상장폐지 편향 — 위 결과를 본 뒤 추가했으므로 '판정 변경'이 아닌 '점검'):
  보유 20일 안에 시세가 끊긴 종목(상장폐지 등)은 원래 계산에서 빠짐 → 낙폭주에 유리한 편향 가능
  ⓐ 마지막 종가로 청산  ⓑ 최악 가정 −100% 두 가지로 다시 계산. ⓐ 에서 평균 초과가 0 이하로 떨어지면 등록 보류
"""
from __future__ import annotations

import json
import sys
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import mine_conditions as MC  # noqa: E402
from qgod import features  # noqa: E402
from qgod.config import CFG  # noqa: E402
from qgod.data import dump_json  # noqa: E402

HOLD = 20
GAP, MIN_LEN = 10, 5
LEGS = ("ichi_cloud", "mom_3_1", "trend", "pos_52w")
COSTS = (0.0035, 0.006, 0.010)
SPLIT = pd.Timestamp("2021-01-01")


def episodes(is_bear: np.ndarray) -> list[tuple[int, int]]:
    idx = np.flatnonzero(is_bear)
    if not len(idx):
        return []
    runs, s, prev = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - prev > GAP + 1:
            runs.append((s, prev))
            s = i
        prev = i
    runs.append((s, prev))
    return [(a, b) for a, b in runs if is_bear[a:b + 1].sum() >= MIN_LEN]


def sign_p(k: int, n: int) -> float:
    """플러스 에피소드가 k개 이상 나올 확률 (동전 던지기 기준, 단측)."""
    return float(sum(comb(n, j) for j in range(k, n + 1)) / 2 ** n) if n else 1.0


def main():
    MC.UNI = "pit"
    p, F, R, labels, lab, elig, feats, nets = MC.context()
    lab.ensure_hold(HOLD)
    gross = lab.R[HOLD]
    miss = [k for k in LEGS if k not in R]
    if miss:
        raise SystemExit(f"특징이 없습니다: {miss}")
    comp = np.nanmean(np.stack([R[k] for k in LEGS]), axis=0)
    comp = np.where(elig, comp, np.nan)
    rc = features.xrank(comp)
    conds = {"묶음 (4개 평균 하위20%)": rc <= 0.2}
    for k in LEGS:
        conds[f"{features.KO.get(k, k)} 하위20%"] = R[k] <= 0.2

    # 상장폐지 점검용: 20일 안에 시세가 끊긴 칸 → 마지막 종가 청산 / −100%
    c = pd.DataFrame(p["close"], index=p.dates)
    last_px = c.ffill().shift(-HOLD).to_numpy()
    T = p.T
    cut = ~np.isfinite(gross) & np.isfinite(lab.entry) & (lab.entry > 0) & (np.arange(T) <= T - HOLD - 1)[:, None] & elig
    g_last = np.where(cut, last_px / lab.entry - 1, gross)
    g_wipe = np.where(cut, -1.0, gross)
    fin = np.isfinite(gross) & elig
    bench = np.nanmean(np.where(fin, gross, np.nan), axis=1)
    is_bear = labels == "bear_vol"
    eps = episodes(is_bear)
    d = p.dates
    print(f"급락장 {int(is_bear.sum())}일 → 에피소드 {len(eps)}개 (끊김 {GAP}일 이하 묶음, {MIN_LEN}일 미만 제외)\n")

    out = {"asof": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"), "rules": __doc__.split("사전 등록")[1].strip(),
           "episodes": [{"start": str(d[a].date()), "end": str(d[b].date()), "bear_days": int(is_bear[a:b + 1].sum())}
                        for a, b in eps], "conditions": {}}
    for cn, m in conds.items():
        M = m & fin
        cnt = M.sum(1)
        dm = np.where(cnt > 0, np.where(M, gross, 0).sum(1) / np.maximum(cnt, 1), np.nan)
        rows = []
        for a, b in eps:
            days = np.arange(a, b + 1)
            days = days[is_bear[days] & np.isfinite(dm[days]) & np.isfinite(bench[days])]
            if not len(days):
                rows.append(None)
                continue
            rows.append({"gross": float(dm[days].mean()), "excess": float((dm[days] - bench[days]).mean()),
                         "days": int(len(days)), "per_day": round(float(cnt[days].mean()), 1),
                         "late": bool(d[days[0]] >= SPLIT)})
        ok = [r for r in rows if r]
        ex = np.array([r["excess"] for r in ok])
        n, k = len(ok), int((ex > 0).sum())
        best = int(np.argmax(ex)) if n else -1
        loo = float(np.delete(ex, best).mean()) if n > 1 else float("nan")
        early = [r["excess"] for r in ok if not r["late"]]
        late = [r["excess"] for r in ok if r["late"]]
        nets_c = {f"{c:.2%}": float(np.mean([r["gross"] for r in ok]) - c) if n else None for c in COSTS}
        share = float(ex[best] / ex[ex > 0].sum()) if (ex > 0).any() else None
        crit = {"① 플러스 비율 ≥ 60%": bool(n and k / n >= 0.6),
                "② 최고 에피소드 빼도 > 0": bool(np.isfinite(loo) and loo > 0),
                "③ 앞·뒤 기간 모두 > 0": bool(early and late and np.mean(early) > 0 and np.mean(late) > 0),
                "④ 비용 0.35% 뺀 수익 > 0": bool(nets_c["0.35%"] is not None and nets_c["0.35%"] > 0)}
        out["conditions"][cn] = {"per_episode": rows, "n": n, "wins": k, "sign_p": round(sign_p(k, n), 4),
                                 "mean_excess": float(ex.mean()) if n else None, "median_excess": float(np.median(ex)) if n else None,
                                 "loo_best": loo, "best_share_of_gains": share,
                                 "early_mean": float(np.mean(early)) if early else None,
                                 "late_mean": float(np.mean(late)) if late else None,
                                 "net_by_cost": nets_c, "criteria": crit, "register": all(crit.values())}

    main_c = next(iter(conds))
    # 상장폐지 점검 (묶음만)
    stress = {}
    m = conds[main_c] & elig
    for nm, G in (("마지막 종가 청산", g_last), ("최악 −100%", g_wipe)):
        ok = np.isfinite(G) & elig
        Mx = m & ok
        cn_ = Mx.sum(1)
        dmx = np.where(cn_ > 0, np.where(Mx, G, 0).sum(1) / np.maximum(cn_, 1), np.nan)
        bx = np.nanmean(np.where(ok, G, np.nan), axis=1)
        exs = []
        for a, b in eps:
            dd = np.arange(a, b + 1)
            dd = dd[is_bear[dd] & np.isfinite(dmx[dd]) & np.isfinite(bx[dd])]
            if len(dd):
                exs.append(float((dmx[dd] - bx[dd]).mean()))
        stress[nm] = {"mean_excess": float(np.mean(exs)) if exs else None, "wins": int(sum(e > 0 for e in exs)), "n": len(exs)}
    bear_rows = is_bear[:, None]
    n_cut_sig = int((cut & m & bear_rows).sum())
    n_sig = int((m & bear_rows & (np.isfinite(gross) | cut)).sum())
    n_cut_all = int((cut & bear_rows).sum())
    n_all = int((elig & bear_rows & (np.isfinite(gross) | cut)).sum())
    stress["cut_share_signal"] = n_cut_sig / max(n_sig, 1)
    stress["cut_share_universe"] = n_cut_all / max(n_all, 1)
    stress["hold"] = stress["마지막 종가 청산"]["mean_excess"] is not None and stress["마지막 종가 청산"]["mean_excess"] <= 0
    out["conditions"][main_c]["delist_check"] = stress
    print(f"{'에피소드':<25}{'급락일':>5}  " + "  ".join(f"{c[:10]:>10}" for c in conds))
    for i, (a, b) in enumerate(eps):
        cells = []
        for cn in conds:
            r = out["conditions"][cn]["per_episode"][i]
            cells.append(f"{r['excess']:>+10.2%}" if r else f"{'-':>10}")
        print(f"{d[a]:%Y-%m-%d}~{d[b]:%Y-%m-%d}  {int(is_bear[a:b + 1].sum()):>5}  " + "  ".join(cells))
    print("\n(칸 = 20일 보유 시장 대비 초과, 에피소드 안 평균)\n")
    for cn, c in out["conditions"].items():
        f = lambda x: "-" if x is None or not np.isfinite(x) else f"{x:+.2%}"
        print(f"■ {cn}{'  ← 사전 등록 대상' if cn == main_c else ''}")
        print(f"   이긴 에피소드 {c['wins']}/{c['n']} (우연 확률 {c['sign_p']:.3f}) · 평균 초과 {f(c['mean_excess'])} · "
              f"중앙값 {f(c['median_excess'])} · 최고 하나 빼면 {f(c['loo_best'])} · 앞 {f(c['early_mean'])} / 뒤 {f(c['late_mean'])}")
        print(f"   비용 뺀 평균 수익: " + " · ".join(f"{k} {f(v)}" for k, v in c["net_by_cost"].items())
              + (f" · 최고 에피소드가 이익의 {c['best_share_of_gains']:.0%}" if c["best_share_of_gains"] else ""))
        if cn == main_c:
            for kk, vv in c["criteria"].items():
                print(f"     {'✅' if vv else '❌'} {kk}")
            print(f"   → {'등록 기준 통과: 추적 장부에 사전 등록 진행' if c['register'] else '등록 기준 미달: 등록하지 않음'}")
            st = c["delist_check"]
            print(f"   [상장폐지 점검] 급락장 신호 중 20일 안에 시세 끊김 {st['cut_share_signal']:.2%} (유니버스 전체 {st['cut_share_universe']:.2%})")
            for nm in ("마지막 종가 청산", "최악 −100%"):
                x = st[nm]
                print(f"     {nm}: 평균 초과 {f(x['mean_excess'])} · 이긴 에피소드 {x['wins']}/{x['n']}")
            print(f"   → {'❗ 마지막 종가 청산에서 초과가 사라짐: 등록 보류' if st['hold'] else '상장폐지 편향으로 설명되지 않음'}")
    (CFG.state_dir / "crash_episodes.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    dump_json(out, CFG.docs_data / "crash_episodes.json")
    print("\n저장: state/crash_episodes.json, docs/data/crash_episodes.json")


if __name__ == "__main__":
    main()
