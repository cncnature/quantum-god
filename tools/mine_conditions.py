"""12년 실측 조건 대탐색 — 병렬(가문별) 다각 탐색 + 데이터 뒤지기 함정 차단.

  python tools/mine_conditions.py prep                 # 패널 저장 (data/mine/panel.npz)
  python tools/mine_conditions.py run --family single  # 가문별 탐색 → data/mine/<가문>.json
  python tools/mine_conditions.py report               # 모든 가문 합쳐 3단계 심사 → docs/data/mining.json
  python tools/mine_conditions.py all --universe pit   # 서버 PC: '그 당시' 유니버스로 준비→4가문→심사 한 번에
                                                       #   → data/mine_pit/ · docs/data/mining_pit.json

유니버스 (--universe):
  now  지금 시총 상위 600 (기존 — 생존편향 있음, 2026-12-15 재검증에서 기준선이 C 구간 20일 약 +1.2%p 부풀려짐 확인)
  pit  매월 말 그 당시 코스피·코스닥 각 시총 상위 300 (상장폐지 포함, tools/pit_retest.py 와 같은 자료)
       · 순위·적격·기준선 모두 그 달의 유니버스 안에서만 계산
       · 공매도·수급 자료는 지금 종목만 있어서 쓰지 않음 (쓰면 생존편향이 다시 들어옴)

규칙 (2026-12-15 고정 — 결과를 보고 바꾸지 않음):
  · 롱 전용, 판정일 다음 날 시가 진입, 1·3·5·10·20일 보유, 왕복 비용 0.35% 차감, ETF·ETN·리츠·스팩 제외, 거래대금 3억↑
  · 기간 A 탐색 2014-09 ~ 2020-12 / B 검증 2021-01 ~ 2023-06 / C 최종 2023-07 ~ (C 는 A·B 를 통과한 조건만 공개)
  · A 심사: 비용 뺀 평균 > 0, 시장 대비 초과 > 0, 날짜 묶음(NW) 확신도 → 전체 시험 수로 BH-FDR 5%
  · B 심사: 같은 방향, 초과 확신도 ≥ 2.0, 비용 뺀 평균 > 0
  · C: 비용 뺀 평균·초과·확신도를 그대로 보고 (여기서 다시 고르지 않음)
  · 실전 가능성: 신호가 나온 날이 전체의 5% 이상, 신호일 평균 종목 수 ≥ 1
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from math import erf, sqrt
from pathlib import Path

import warnings

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from qgod import features, hyean, ichimoku, regime, stats  # noqa: E402
from qgod.backtest import Lab  # noqa: E402
from qgod.config import CFG  # noqa: E402
from qgod.data import dump_json, load_panel, load_panel_npz, save_panel_npz  # noqa: E402

warnings.filterwarnings("ignore", message="Mean of empty slice")
MINE = ROOT / "data" / "mine"
UNI = "now"


def mine_dir() -> Path:
    return ROOT / "data" / ("mine_pit" if UNI == "pit" else "mine")


def report_name() -> str:
    return "mining_pit.json" if UNI == "pit" else "mining.json"
HOLDS = (1, 3, 5, 10, 20)
A_END, B_END = pd.Timestamp("2021-01-01"), pd.Timestamp("2023-07-01")
FAMILIES = ("single", "pair", "regime", "event")


# ── 준비 ─────────────────────────────────────────────────────────────────────
def prep():
    d = mine_dir()
    d.mkdir(parents=True, exist_ok=True)
    if UNI == "pit":
        import pit_retest
        try:
            from pykrx import stock                     # 가져오는 순간 KRX 로그인을 시도함
        except Exception as e:
            stock = None
            print(f"KRX 로그인 실패({type(e).__name__}) → 받아 둔 자료(data/pit)만으로 진행합니다", flush=True)
            if not (pit_retest.PIT / "membership.csv.gz").exists():
                raise SystemExit("받아 둔 시총 목록이 없습니다 — KRX 로그인이 될 때 다시 실행하세요.")
        p, in_uni, cur_mask = pit_retest.build_panel(stock)
        np.savez_compressed(d / "universe.npz", in_uni=in_uni, cur_mask=cur_mask)
    else:
        p = load_panel()
    save_panel_npz(p, d / "panel.npz")
    print(f"패널 저장: {p.T}일 × {p.N}종목 · {p.dates[0]:%Y-%m-%d}~{p.dates[-1]:%Y-%m-%d}", flush=True)


def context():
    d = mine_dir()
    p = load_panel_npz(d / "panel.npz")
    if p.dates[0].year < 2000:
        raise SystemExit(f"날짜가 깨져 있습니다 ({p.dates[0]}) — prep 을 다시 실행하세요")
    F = features.compute(p)
    in_uni = None
    if UNI == "pit":
        u = np.load(d / "universe.npz")
        in_uni = u["in_uni"]
        if in_uni.shape != (p.T, p.N):
            raise SystemExit("universe.npz 와 패널 크기가 다릅니다 — prep 을 다시 실행하세요")
        for k in list(F):
            if k.startswith(("short_", "frgn_", "flow_", "inst_")):   # 지금 종목만 있는 자료 → 생존편향
                del F[k]
                continue
            F[k] = np.where(in_uni, F[k], np.nan).astype(np.float32)    # 순위는 그 달 유니버스 안에서만
    R = features.rank_all(F)
    if UNI == "pit":
        R = {k: v.astype(np.float32) for k, v in R.items()}
    labels = regime.classify(p, in_uni)                 # PIT: 장세도 그 달 유니버스 지수로 (2026-12-15 수정)
    lab = Lab(p, R, labels)
    stk = hyean.stock_mask(p)
    elig = lab.elig & stk[None, :]
    if in_uni is not None:
        elig = elig & in_uni
    half = int(p.T * .5)
    base = elig[:half]                                  # 커버리지는 '시험 대상 칸' 기준 (PIT 는 하루 600/1732 만 대상)
    feats = [k for k in R if not k.startswith("ext_") and base.any() and np.isfinite(R[k][:half])[base].mean() > 0.3]
    print(f"탐색 특징 {len(feats)}개", flush=True)
    nets = {}
    for h in HOLDS:
        lab.ensure_hold(h)
        nets[h] = (lab.R[h] - lab.drag).astype(np.float32)
    return p, F, R, labels, lab, elig, feats, nets


# ── 통계 ─────────────────────────────────────────────────────────────────────
def _p_one(t):
    return 1.0 if t is None or not np.isfinite(t) else float(1 - 0.5 * (1 + erf(t / sqrt(2))))


def evaluate(mask, elig, nets, lab, dates, period_idx):
    """mask(T×N bool) → 보유일별·기간별 성과."""
    M = mask & elig
    out = {}
    for h in HOLDS:
        Rn = nets[h]
        gross = lab.R[h]
        fin = np.isfinite(Rn)
        Mh = M & fin
        cnt = Mh.sum(1)
        s = np.where(Mh, Rn, 0).sum(1)
        bench = np.nanmean(np.where(elig & np.isfinite(gross), gross, np.nan), axis=1)
        dm = np.where(cnt > 0, s / np.maximum(cnt, 1), np.nan)
        ex = dm - bench
        res = {}
        for name, idx in period_idx.items():
            act = idx & (cnt > 0) & np.isfinite(ex)
            n = int(act.sum())
            if n < 20:
                res[name] = {"days": n}
                continue
            d_net, d_ex = dm[act], ex[act]
            t_ex = stats.tstat_nw(d_ex, h)
            t_net = stats.tstat_nw(d_net, h)
            ev = int(cnt[act].sum())
            res[name] = {"days": n, "events": ev, "net": float(d_net.mean()), "excess": float(d_ex.mean()),
                         "t_ex": round(float(t_ex), 2), "t_net": round(float(t_net), 2),
                         "win": round(float((Rn[Mh & act[:, None]] > 0).mean()), 3),
                         "active": round(n / int(idx.sum()), 3), "per_day": round(ev / n, 2)}
        out[h] = res
    return out


def _t_need(p):
    lo, hi = 0.0, 10.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _p_one(mid) > p else (lo, mid)
    return hi


# ── 조건 가문 ─────────────────────────────────────────────────────────────────
def fam_single(ctx):
    p, F, R, labels, lab, elig, feats, nets = ctx
    for k in feats:
        r = R[k]
        for nm, m in (("상위10%", r >= 0.9), ("하위10%", r <= 0.1), ("상위30%", r >= 0.7), ("하위30%", r <= 0.3)):
            yield f"{features.KO.get(k, k)} {nm}", m


def fam_pair(ctx):
    p, F, R, labels, lab, elig, feats, nets = ctx
    side = {}
    for k in feats:
        side[(k, "↑")] = R[k] >= 0.8
        side[(k, "↓")] = R[k] <= 0.2
    keys = list(side)
    for (a, b) in itertools.combinations(keys, 2):
        if a[0] == b[0]:
            continue
        yield f"{features.KO.get(a[0], a[0])}{a[1]} & {features.KO.get(b[0], b[0])}{b[1]}", side[a] & side[b]


def fam_regime(ctx):
    p, F, R, labels, lab, elig, feats, nets = ctx
    regs = sorted(set(labels.tolist()) - {None})
    for k in feats:
        for nm, m in (("상위20%", R[k] >= 0.8), ("하위20%", R[k] <= 0.2)):
            for rg in regs:
                g = (labels == rg)[:, None]
                yield f"[{regime.KO.get(rg, rg)}] {features.KO.get(k, k)} {nm}", m & g


def fam_event(ctx):
    p, F, R, labels, lab, elig, feats, nets = ctx
    df = lambda k: pd.DataFrame(p[k], index=p.dates)
    o, h, l, c, v = df("open"), df("high"), df("low"), df("close"), df("volume")
    r = c.pct_change(fill_method=None)
    v20 = v.rolling(20).mean().shift(1)
    rng = (h - l).replace(0, np.nan)
    loc = (c - l) / rng
    hi252 = h.rolling(252).max().shift(1)
    lo20 = l.rolling(20).min().shift(1)
    down = (r < 0).astype(int)
    streak = down.rolling(5).sum()                    # 5 = 5일 연속 하락
    gap = o / c.shift(1) - 1
    nr7 = rng <= rng.rolling(7).min()
    I = ichimoku.compute(p)
    above = I["c1"]
    S = hyean.stages(p, I)
    P = hyean.score_panel(S, I)
    tot = P["total"]
    A = hyean.absorption(p)
    flow5 = (df("frgn_net").fillna(0) + df("inst_net").fillna(0)).rolling(5).sum().where(df("frgn_net").notna()) \
        if p.has("frgn_net") and p.has("inst_net") else None
    dts = pd.Series(p.dates)
    nxt_gap = (dts.shift(-1) - dts).dt.days.fillna(1).to_numpy()
    month_end = np.r_[dts.dt.month.to_numpy()[1:] != dts.dt.month.to_numpy()[:-1], False]
    dow = dts.dt.dayofweek.to_numpy()
    rowmask = lambda x: np.repeat(np.asarray(x, bool)[:, None], p.N, 1)
    ev = {
        "급락 −10%↓": r <= -0.10,
        "급락 −10%↓ + 거래량 3배↑": (r <= -0.10) & (v >= 3 * v20),
        "급락 −5%↓ + 아래꼬리(고가권 마감)": (r <= -0.05) & (loc >= 0.7),
        "갭하락 −5%↓ 후 양봉": (gap <= -0.05) & (c > o),
        "상한가권 +29%↑": r >= 0.29,
        "급등 +15%↑": r >= 0.15,
        "급등 +15%↑ + 고가 마감": (r >= 0.15) & (loc >= 0.9),
        "52주 신고가 돌파": c > hi252,
        "52주 신고가 + 거래량 2배↑": (c > hi252) & (v >= 2 * v20),
        "5일 연속 하락": streak >= 5,
        "20일 신저가": c < lo20,
        "거래량 5배↑ + 등락 ±2% 이내": (v >= 5 * v20) & (r.abs() <= 0.02),
        "NR7(7일 중 최소 변동) + 구름 위": nr7 & above,
        "구름 위 + 일목 8점↑": (I["score"] >= 8) & above,
        "혜안 점수 85↑": tot >= 85,
        "혜안 점수 40↓": tot < 40,
        "조용한 흡수 50%↑": A["absorb"] >= 0.5,
        "월말 마지막 거래일": rowmask(month_end),
        "연휴 전 마지막 거래일": rowmask(nxt_gap >= 4),
        "월요일": rowmask(dow == 0),
        "금요일": rowmask(dow == 4),
        "12월 마지막 주": rowmask((dts.dt.month == 12).to_numpy() & (dts.dt.day >= 22).to_numpy()),
    }
    if flow5 is not None:
        ev["20일 신저가 + 외국인·기관 5일 순매수"] = (c < lo20) & (flow5 > 0)
        ev["급락 −5%↓ + 외국인·기관 5일 순매수"] = (r <= -0.05) & (flow5 > 0)
    if p.has("short_bal_pct"):
        sb = df("short_bal_pct").shift(2)
        ev["공매도 잔고 3%↑"] = sb >= 3
        ev["공매도 잔고 3%↑ + 20일 −0.5%p↓"] = (sb >= 3) & (sb - sb.shift(20) <= -0.5)
    regs = sorted(set(labels.tolist()) - {None})
    for nm, m in ev.items():
        mm = np.asarray(m.fillna(False) if hasattr(m, "fillna") else m, bool)
        yield nm, mm
        for rg in regs:
            yield f"[{regime.KO.get(rg, rg)}] {nm}", mm & (labels == rg)[:, None]


# ── 실행 ─────────────────────────────────────────────────────────────────────
def run(family: str, ctx=None):
    import time
    t0 = time.time()
    ctx = ctx or context()
    p, lab, elig, nets = ctx[0], ctx[4], ctx[5], ctx[7]
    d = p.dates
    period_idx = {"A": np.asarray(d < A_END), "B": np.asarray((d >= A_END) & (d < B_END)), "C": np.asarray(d >= B_END)}
    gen = {"single": fam_single, "pair": fam_pair, "regime": fam_regime, "event": fam_event}[family](ctx)
    out = []
    for i, (name, mask) in enumerate(gen, 1):
        m = np.asarray(mask, bool)
        if m.sum() < 200:
            continue
        out.append({"family": family, "cond": name, "res": evaluate(m, elig, nets, lab, d, period_idx)})
        if i % 200 == 0:
            print(f"  {family}: {i}", flush=True)
    mine_dir().mkdir(parents=True, exist_ok=True)
    (mine_dir() / f"{family}.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"{family}: 조건 {len(out)}개 × 보유일 {len(HOLDS)} 저장 ({(time.time() - t0) / 60:.1f}분)", flush=True)


def run_all(skip_prep: bool):
    if not skip_prep or not (mine_dir() / "panel.npz").exists():
        prep()
    print("특징 계산 중…", flush=True)
    ctx = context()
    for fam in FAMILIES:
        run(fam, ctx)
    report()


def report():
    rows = []
    for fam in FAMILIES:
        f = mine_dir() / f"{fam}.json"
        if f.exists():
            for x in json.loads(f.read_text(encoding="utf-8")):
                for h, res in x["res"].items():
                    rows.append({"family": x["family"], "cond": x["cond"], "hold": int(h), **{k: res.get(k, {}) for k in "ABC"}})
    n_tests = len(rows)
    # A 심사: 비용 뺀 평균 > 0, 초과 > 0, 실전 가능성, 단측 p → BH-FDR 5% (전체 시험 수 기준)
    ps = []
    for r in rows:
        a = r["A"]
        ok = a.get("events") and a["net"] > 0 and a["excess"] > 0 and a["active"] >= 0.05 and a["per_day"] >= 1
        ps.append(_p_one(a.get("t_ex")) if ok else 1.0)
    keep = stats.bh_fdr(ps, 0.05)
    # 진단: 문턱 근처 — A 확신도 상위 (FDR 전), B·C 결과와 함께. 여기서 고르지 않고 보기만 한다.
    gated = sorted([(p_, r) for p_, r in zip(ps, rows) if p_ < 1.0], key=lambda x: x[0])
    m = len(rows)
    near = []
    for i, (p_, r) in enumerate(gated[:30], 1):
        cell = lambda x: ({"net": round(x["net"], 4), "excess": round(x["excess"], 4), "t": x["t_ex"], "days": x["days"]}
                          if x.get("events") else None)
        near.append({"rank": i, "family": r["family"], "cond": r["cond"], "hold": r["hold"], "p": float(p_),
                     "bh_need": 0.05 * i / m, "A": cell(r["A"]), "B": cell(r["B"]), "C": cell(r["C"])})
    n_gate = len(gated)
    passA = [r for r, k in zip(rows, keep) if k]
    passB = [r for r in passA if r["B"].get("events") and r["B"]["excess"] > 0 and r["B"]["t_ex"] >= 2.0 and r["B"]["net"] > 0]
    # 같은 조건의 여러 보유일이 붙으면 대표 하나(B 확신도 최대)만
    best = {}
    for r in passB:
        k = (r["family"], r["cond"])
        if k not in best or r["B"]["t_ex"] > best[k]["B"]["t_ex"]:
            best[k] = r
    final = sorted(best.values(), key=lambda r: -r["B"]["t_ex"])
    fam_n = {fam: sum(1 for r in rows if r["family"] == fam) for fam in FAMILIES}
    rep = {"asof": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"), "universe": UNI,
           "n_tests": n_tests, "by_family": fam_n,
           "rules": __doc__.split("규칙")[1].split('"""')[0].strip(),
           "pass_A": len(passA), "pass_B": len(passB), "pass_B_conditions": len(final),
           "expected_false_A": round(0.05 * len(passA), 1),
           "n_gate_A": n_gate, "near_A": near,
           "final": [{"family": r["family"], "cond": r["cond"], "hold": r["hold"], "A": r["A"], "B": r["B"], "C": r["C"],
                      "C_holds": bool(r["C"].get("events") and r["C"]["net"] > 0 and r["C"]["excess"] > 0 and r["C"]["t_ex"] >= 1.5)}
                     for r in final[:60]],
           "top_A_rejected_B": [{"cond": r["cond"], "hold": r["hold"], "A_t": r["A"].get("t_ex"), "B_t": r["B"].get("t_ex"),
                                 "B_net": r["B"].get("net")} for r in sorted(passA, key=lambda r: -(r["A"].get("t_ex") or 0))
                                if r not in passB][:20]}
    dump_json(rep, CFG.docs_data / report_name())
    print(f"시험 {n_tests:,}개 → A 통과 {len(passA)} → B 통과 {len(passB)} (조건 {len(final)}개)")
    print(f"\n[진단] A 기본 조건(비용 뺀 평균>0·초과>0·실전성) 만족 {n_gate}개 · 1위가 통과하려면 확신도 약 "
          f"{_t_need(0.05 / max(m, 1)):.2f} 이상 필요")
    print("  A 확신도 상위 15 (고르지 않음, 참고용) — 20일 기준이 아닌 각자 보유일")
    for x in near[:15]:
        c = lambda y: f"{y['net']:+.2%}/{y['excess']:+.2%}/t{y['t']}" if y else "  -  "
        print(f"   {x['rank']:>2}. [{x['family']}] {x['cond']} · {x['hold']}일 | A {c(x['A'])} | B {c(x['B'])} | C {c(x['C'])}")
    for r in final[:30]:
        a, b, c = r["A"], r["B"], r["C"]
        print(f"  [{r['family']}] {r['cond']} · {r['hold']}일 | A {a['net']:+.2%} t{a['t_ex']} | B {b['net']:+.2%} t{b['t_ex']} | "
              f"C " + (f"{c['net']:+.2%} 초과 {c['excess']:+.2%} t{c['t_ex']} ({c['days']}일, 하루 {c['per_day']}종목)" if c.get("events") else "표본 부족"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prep", "run", "report", "all"])
    ap.add_argument("--family", choices=FAMILIES)
    ap.add_argument("--universe", choices=["now", "pit"], default="now")
    ap.add_argument("--skip-prep", action="store_true", help="all: 이미 만든 패널이 있으면 다시 받지 않음")
    a = ap.parse_args()
    UNI = a.universe
    {"prep": prep, "run": lambda: run(a.family), "report": report, "all": lambda: run_all(a.skip_prep)}[a.cmd]()
