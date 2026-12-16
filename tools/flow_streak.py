"""외국인·기관 연속 순매수 + 상승률 제한 → 다음 날 오를 확률이 높은가? (서버 PC 에서 실행)

  python tools\\flow_streak.py
  (먼저 pc\\run_mine_pit.ps1 로 '그 당시' 유니버스 패널 data/mine_pit/ 이 있어야 함)

자료
  가격  data/mine_pit/panel.npz — 매월 말 그 당시 코스피·코스닥 각 시총 상위 300 (상장폐지 포함, 생존편향 제거)
  수급  ai-trade-desk flow.csv.gz (외국인·기관 일별 순매수, 2023-06 ~ 최근)
  대상  그날 유니버스 안 & 거래대금 3억↑ & ETF·ETN·리츠·스팩 제외 & 그날 수급 자료가 있는 종목

사전 등록 (2026-12-17 08:40, 결과를 보기 전에 고정 — 결과를 보고 바꾸지 않음)
  누가     외국인 / 기관 / 둘 다 (같은 날 둘 다 순매수)
  연속     순매수(> 0) 가 오늘까지 N일 이상 연속, N = 1·2·3·4·5·7
  상승률   그 N일 동안 오른 폭 (N일 전 종가 → 오늘 종가): 하락(<0%) / 0~3% / 3~7% / 7%↑ / 제한 없음
  결과 3가지 (오늘 장 마감 뒤 판단한다고 가정)
    ① 다음 날 시가 매수 → 다음 날 종가 매도 (단타)
    ② 오늘 종가 매수 → 다음 날 종가 매도 (종가 베팅 — 실제로는 종가 동시호가·시간외 단일가에서만 가능)
    ③ 다음 날 시가 매수 → 5거래일 뒤 종가 매도
  비교     같은 날 대상 종목 전체 평균 (오를 확률·평균 수익 모두)
  비용     왕복 0.35% (오를 확률은 비용 전 '0 초과', 평균은 비용 뺀 값도 표시)
  확신도   날짜별 (신호 평균 − 전체 평균) 의 평균을 날짜 묶음(Newey-West)으로 t
  심사     전체 3×6×5×3 = 270개 시험 → 앞 기간(~2025-02) BH-FDR 5% 통과 & 뒤 기간(2025-03~) 같은 방향 t ≥ 2
           & 뒤 기간 비용 뺀 평균 > 0 & 신호일 평균 종목 ≥ 1 & 신호 있는 날 ≥ 20% 이어야 '쓸 만함'
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=RuntimeWarning)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from qgod import data as D, hyean, stats  # noqa: E402
from qgod.config import CFG  # noqa: E402
from qgod.data import dump_json, load_panel_npz  # noqa: E402

WHO = ("외국인", "기관", "둘 다")
NS = (1, 2, 3, 4, 5, 7)
BANDS = {"하락(<0%)": (-9, 0.0), "0~3%": (0.0, 0.03), "3~7%": (0.03, 0.07), "7%↑": (0.07, 9), "제한 없음": (-9, 9)}
OUTS = {"① 다음날 시가→종가": "oc1", "② 오늘 종가→다음날 종가": "cc1", "③ 다음날 시가→5일 뒤": "oc5"}
COST = 0.0035
SPLIT = pd.Timestamp("2025-03-01")


def streak(pos: np.ndarray) -> np.ndarray:
    """연속 True 일수 (T×N)."""
    out = np.zeros(pos.shape, np.int16)
    for t in range(pos.shape[0]):
        out[t] = np.where(pos[t], (out[t - 1] if t else 0) + 1, 0)
    return out


def main():
    d = ROOT / "data" / "mine_pit"
    if not (d / "panel.npz").exists():
        raise SystemExit("data/mine_pit/panel.npz 가 없습니다 — 먼저 pc\\run_mine_pit.ps1 를 실행하세요.")
    p = load_panel_npz(d / "panel.npz")
    in_uni = np.load(d / "universe.npz")["in_uni"]
    flow = D._load_flow()
    if not flow:
        raise SystemExit("수급 자료를 받지 못했습니다.")
    T, N = p.T, p.N
    fn = np.full((T, N), np.nan)
    inn = np.full((T, N), np.nan)
    for j, c in enumerate(p.codes):
        g = flow.get(c)
        if g is None:
            continue
        g = g[~g.index.duplicated()].reindex(p.dates)
        fn[:, j] = g["frgn_net"].to_numpy(float)
        inn[:, j] = g["inst_net"].to_numpy(float)
    have = np.isfinite(fn) & np.isfinite(inn)
    rows = np.flatnonzero(have.any(1))
    print(f"수급 붙은 종목 {int(have.any(0).sum())}/{N} · 기간 {p.dates[rows[0]]:%Y-%m-%d}~{p.dates[rows[-1]]:%Y-%m-%d}", flush=True)

    o = p["open"].astype(float)
    c = p["close"].astype(float)
    val20 = pd.DataFrame(p["value"]).rolling(20, min_periods=10).mean().to_numpy()
    base = in_uni & have & (val20 >= CFG.min_value_krw) & np.isfinite(c) & (c > 0) & hyean.stock_mask(p)[None, :]
    nx = lambda a, k: np.vstack([a[k:], np.full((k, N), np.nan)])
    with np.errstate(invalid="ignore", divide="ignore"):
        R = {"oc1": nx(c, 1) / nx(o, 1) - 1, "cc1": nx(c, 1) / c - 1, "oc5": nx(c, 5) / nx(o, 1) - 1}
    st = {"외국인": streak(np.nan_to_num(fn) > 0), "기관": streak(np.nan_to_num(inn) > 0),
          "둘 다": streak((np.nan_to_num(fn) > 0) & (np.nan_to_num(inn) > 0))}
    early = np.asarray(p.dates < SPLIT)
    late = ~early

    def cell(M, r, mask_days, lag):
        ok = base & np.isfinite(r)
        S = M & ok
        cnt = S.sum(1)
        days = mask_days & (cnt > 0) & (ok.sum(1) > 20)
        if days.sum() < 20:
            return None
        sm = np.where(S, r, 0).sum(1) / np.maximum(cnt, 1)
        su = np.where(S, r > 0, 0).sum(1) / np.maximum(cnt, 1)
        bm = np.nanmean(np.where(ok, r, np.nan), axis=1)
        bu = np.nanmean(np.where(ok, r > 0, np.nan), axis=1)
        ex = (sm - bm)[days]
        t = float(stats.tstat_nw(ex, lag))
        return {"days": int(days.sum()), "share_days": float(days.sum() / max((mask_days & (ok.sum(1) > 20)).sum(), 1)),
                "per_day": float(cnt[days].mean()), "up": float(su[days].mean()), "up_base": float(bu[days].mean()),
                "mean": float(sm[days].mean()), "net": float(sm[days].mean() - COST), "excess": float(ex.mean()), "t": float(t)}

    res = []
    for who in WHO:
        for n in NS:
            k = st[who] >= n
            with np.errstate(invalid="ignore", divide="ignore"):
                runup = c / np.vstack([np.full((n, N), np.nan), c[:-n]]) - 1
            for bn, (lo, hi) in BANDS.items():
                M = k & (runup >= lo) & (runup < hi) if bn != "제한 없음" else k
                for on, rk in OUTS.items():
                    r, lag = R[rk], (5 if rk == "oc5" else 1)
                    res.append({"who": who, "n": n, "band": bn, "out": on, "all": cell(M, r, early | late, lag),
                                "early": cell(M, r, early, lag), "late": cell(M, r, late, lag)})

    # 심사
    from math import erfc, sqrt
    ok = [x for x in res if x["early"] and x["late"]]
    ps = np.array([erfc(abs(x["early"]["t"]) / sqrt(2)) for x in ok])
    keep = stats.bh_fdr(ps, 0.05) if len(ps) else np.array([], bool)
    for x, kp in zip(ok, keep):
        e, l = x["early"], x["late"]
        x["pass_early"] = bool(kp)
        x["pass"] = bool(kp and np.sign(l["excess"]) == np.sign(e["excess"]) and abs(l["t"]) >= 2 and l["net"] > 0
                         and e["excess"] > 0 and l["per_day"] >= 1 and x["all"]["share_days"] >= 0.2)
    good = [x for x in ok if x.get("pass")]
    print(f"\n시험 {len(res)}개 (앞·뒤 모두 자료 있는 것 {len(ok)}개) → 앞 기간 FDR 통과 {int(keep.sum()) if len(keep) else 0} → 최종 {len(good)}개\n")

    f = lambda v: f"{v:+.2%}"
    print("■ 다음날 시가→종가 (단타) · 외국인·기관 '둘 다' 연속 순매수 · 전체 기간")
    print("   [오를 확률 (같은 날 전체) · 비용 0.35% 뺀 평균 · 시장 대비 · 확신도 t · 하루 종목 수]")
    for n in NS:
        for bn in BANDS:
            x = next(y for y in res if y["who"] == "둘 다" and y["n"] == n and y["band"] == bn and y["out"] == "① 다음날 시가→종가")["all"]
            if x:
                print(f"   {n}일↑ · {bn:<7} 오를확률 {x['up']:.0%} ({x['up_base']:.0%}) · 비용 뺀 {f(x['net'])} · "
                      f"시장 대비 {f(x['excess'])} · t{x['t']:.1f} · 하루 {x['per_day']:.0f}종목")
    print("\n■ 시장 대비 확신도 상위 12 (전체 270개 중, 고르지 않음 — 참고용)")
    top = sorted([x for x in res if x["all"]], key=lambda x: -x["all"]["t"])[:12]
    for x in top:
        a, e, l = x["all"], x["early"], x["late"]
        g = lambda y: "-" if not y else f"{y['up']:.0%}/{f(y['excess'])}/t{y['t']:.1f}"
        print(f"   [{x['who']}] {x['n']}일↑ · {x['band']} · {x['out']} | 오를확률 {a['up']:.0%} (전체 {a['up_base']:.0%}) · "
              f"비용 뺀 {f(a['net'])} · 하루 {a['per_day']:.0f}종목 | 앞 {g(e)} | 뒤 {g(l)}{'  ✅' if x.get('pass') else ''}")
    if good:
        print("\n■ 최종 통과")
        for x in good:
            print(f"   [{x['who']}] {x['n']}일↑ · {x['band']} · {x['out']}")
    out = {"asof": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"),
           "rules": __doc__.split("사전 등록")[1].strip(), "n_tests": len(res), "passed": len(good), "results": res}
    (CFG.state_dir / "flow_streak.json").write_text(json.dumps(out, ensure_ascii=False, default=float), encoding="utf-8")
    dump_json(out, CFG.docs_data / "flow_streak.json")
    print("\n저장: state/flow_streak.json, docs/data/flow_streak.json")


if __name__ == "__main__":
    main()
