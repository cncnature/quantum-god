"""장중 체결강도·주문흐름 진입 vs 시가 진입 — 혜안 후보의 '장중 2~3% 매매' 검증 (서버 PC 에서 실행).

  python tools\\intraday_flow_test.py            # 결과: 화면 + state\\intraday_flow_test.json
  (DB 위치가 다르면 .env 에 QG_MICRO_DB=경로)

데이터: C:\\kr-stock-server\\micro_features.db  features 표 (읽기 전용으로 연다)
  obs_time(유닉스 초) · obs_date · code · price_at_obs · strength(체결강도) · ofi(주문흐름 불균형) · vol_z(거래량 이상치)

질문: 전날 혜안 후보였던 종목을 다음 날 장중에
  R0 시가 진입        첫 관측가(≈시가)에 매수
  R1 체결강도 진입    09:05~14:00 중 '체결강도 ≥ 120 이고 직전보다 상승 + 주문흐름 > 0 + 첫 관측가 위' 첫 순간 매수
  R2 R1 + 거래량 급증 위 조건 + vol_z ≥ 1
  R3 눌림 진입        09:05~14:00 중 '그날 시가 대비 -1.5% 이하까지 밀린 적이 있고, 아직 시가 아래이며,
                      체결강도가 하락(또는 정체)하다가 다시 오르기 시작 + 주문흐름 > 0' 첫 순간 매수
                      (2026-12-14 사전 등록 — 이 날짜 이후 결과만 판정에 쓰고, 그 전 5개월은 참고)
  → 목표 +a% 익절 / -b% 손절 / 15:15 이후 첫 관측에서 청산, 왕복 비용 차감.
비교군: 같은 날 DB 에 있는 모든 종목 (혜안과 무관) — 장중 규칙 자체의 효과를 분리해서 본다.

한계 (결과와 함께 출력):
  · 관측은 몇 분 간격 표본이라 그 사이의 고가·저가는 모른다 → 목표·손절 '닿음'을 놓칠 수 있다 (양쪽 똑같이).
  · 같은 관측가에 체결된다고 가정 (실제는 호가 차이만큼 불리) → 비용 0.35% 에 슬리피지 포함.
  · 기간이 2026-07 이후 약 5개월이라 결론은 잠정적. 날짜 단위로 묶은 확신도(t)로 판단.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qgod import hyean, ichimoku, pipeline, stats  # noqa: E402
from qgod.config import CFG  # noqa: E402

DB = os.environ.get("QG_MICRO_DB", r"C:\kr-stock-server\micro_features.db")
T_START, T_ENTRY_END, T_EXIT = 9 * 3600 + 5 * 60, 14 * 3600, 15 * 3600 + 15 * 60     # 한국 시각, 하루 중 초
BRACKETS = ((0.02, 0.015), (0.02, 0.02), (0.03, 0.02))
RULES = ("R0", "R1", "R2", "R3")
REGISTERED = {"R3": "2026-12-14", "R2": "2026-12-15"}   # 규칙을 정한 날 — 이후 데이터만 '판정용'
#  R2 는 vol_z 가 2026-12-15 09:35 부터 실제 값으로 저장돼 이 날을 등록일로 다시 잡음 (그 전은 전부 0 이라 검증 불가)
ABSORB_REG = "2026-12-15"             # 장중 흡수 신호 등록일
DIP = 0.015


def kst_sec(t: pd.Series) -> pd.Series:
    return ((t.astype(float) + 9 * 3600) % 86400).astype(int)


def signal_sets(p, lab) -> dict[str, dict[str, set]]:
    """날짜별(거래일 d) 전날 장 마감 기준 혜안 후보 종목 집합."""
    I = ichimoku.compute(p)
    S = hyean.stages(p, I)
    P = hyean.score_panel(S, I)
    stk = hyean.stock_mask(p)
    tot = P["total"].to_numpy()
    cnt = sum(S[k].to_numpy().astype(int) for k in ("s1", "s2", "s3", "s4"))
    L3 = (S["s1"] & S["s2"] & S["s3"]).to_numpy()
    above = I["c1"].to_numpy()
    groups = {"혜안 A등급 이상(70점↑)": tot >= 70, "혜안 대기·점화(①②③)": L3, "혜안 근접(2단계↑·구름 위)": (cnt >= 2) & above}
    out = {g: {} for g in groups}
    for i in range(len(p.dates) - 1):
        d = str(p.dates[i + 1].date())                        # i 일 판정 → i+1 일 장중 매매
        for g, m in groups.items():
            js = np.flatnonzero(m[i] & stk)
            if len(js):
                out[g][d] = {p.codes[j] for j in js}
    return out


def simulate(path: pd.DataFrame, rule: str, tg: float, st: float, cost: float):
    """한 종목·하루 관측 경로 → (진입 여부, 순수익, 결과)."""
    s = path["sec"].to_numpy()
    px = path["price_at_obs"].to_numpy(float)
    ok = np.isfinite(px) & (px > 0)
    s, px = s[ok], px[ok]
    if len(px) < 3:
        return None
    first = px[0]
    if rule == "R0":
        k = 0
    else:
        stg = path["strength"].to_numpy(float)[ok]
        ofi = path["ofi"].to_numpy(float)[ok]
        vz = path["vol_z"].to_numpy(float)[ok]
        rising = np.r_[False, stg[1:] > stg[:-1]]
        win = (s >= T_START) & (s <= T_ENTRY_END)
        if rule == "R3":
            was_falling = np.r_[False, False, stg[1:-1] <= stg[:-2]]          # 직전까지 하락·정체
            dipped = np.minimum.accumulate(px) <= first * (1 - DIP)           # 그날 한 번이라도 -1.5% 이하
            cond = win & dipped & (px < first) & rising & was_falling & (ofi > 0)
        else:
            cond = win & (stg >= 120) & rising & (ofi > 0) & (px > first)
            if rule == "R2":
                cond &= vz >= 1
        hit = np.flatnonzero(cond)
        if not len(hit):
            return None
        k = int(hit[0])
    entry = px[k]
    after = px[k + 1:]
    sa = s[k + 1:]
    r = after / entry - 1
    for x, t_ in zip(r, sa):
        if x >= tg:
            return tg - cost, "목표"
        if x <= -st:
            return -st - cost, "손절"
        if t_ >= T_EXIT:
            return x - cost, "시간"
    return (r[-1] - cost, "시간") if len(r) else None


def summarize_split(rows: list, rule: str) -> dict:
    out = summarize(rows)
    reg = REGISTERED.get(rule)
    if reg and rows:
        out["registered"] = reg
        out["after"] = summarize([r for r in rows if r[0] > reg])      # 판정용 (등록 다음 날부터)
        out["before"] = summarize([r for r in rows if r[0] <= reg])    # 참고용
    return out


def summarize(rows: list[tuple[str, float, str]]) -> dict:
    if not rows:
        return {"n": 0}
    df = pd.DataFrame(rows, columns=["d", "ret", "how"])
    daily = df.groupby("d")["ret"].mean().to_numpy()
    t = stats.tstat_nw(daily, 1) if len(daily) >= 10 else None
    return {"n": int(len(df)), "days": int(len(daily)), "mean": float(df["ret"].mean()), "day_mean": float(daily.mean()),
            "win": round(float((df["ret"] > 0).mean()), 3), "t": round(t, 2) if t is not None else None,
            "목표": round(float((df["how"] == "목표").mean()), 3), "손절": round(float((df["how"] == "손절").mean()), 3),
            "시간": round(float((df["how"] == "시간").mean()), 3)}


def main():
    if not os.path.exists(DB):
        sys.exit(f"DB 없음: {DB}  (.env 에 QG_MICRO_DB=경로)")
    p, F, R, labels, lab, feats = pipeline.build(None)
    cost = float(lab.drag)
    sigs = signal_sets(p, lab)
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    dates = [r[0] for r in con.execute("select distinct obs_date from features order by obs_date")]
    vz = con.execute("select count(*), sum(case when vol_z is null then 1 else 0 end), sum(case when vol_z = 0 then 1 else 0 end), "
                     "sum(case when abs(vol_z) >= 1 then 1 else 0 end), max(vol_z) from features where obs_date >= ?",
                     (dates[max(0, len(dates) - 20)],)).fetchone()
    vz_diag = {"rows": vz[0], "null": vz[1], "zero": vz[2], "abs_ge_1": vz[3], "max": vz[4]}
    print(f"거래량 이상치(vol_z) 점검 · 최근 20일 {vz[0]:,}행: 빈 값 {vz[1] or 0:,} · 0 {vz[2] or 0:,} · |값|≥1 {vz[3] or 0:,} · 최대 {vz[4]}")
    print(f"장중 관측 {dates[0]} ~ {dates[-1]} · {len(dates)}일 · 왕복 비용 {cost:.2%}")
    res: dict[str, dict[str, list]] = {}
    absorb_rows: list = []
    cover = {g: 0 for g in sigs}
    for n, d in enumerate(dates, 1):
        df = pd.read_sql_query("select obs_time, code, price_at_obs, strength, ofi, vol_z from features "
                               "where obs_date = ? order by code, obs_time", con, params=(d,))
        if df.empty:
            continue
        df["code"] = df["code"].astype(str).str.zfill(6)
        df["sec"] = kst_sec(df["obs_time"])
        df = df[(df["sec"] >= 9 * 3600) & (df["sec"] <= 15 * 3600 + 20 * 60)]
        by = dict(tuple(df.groupby("code")))
        for code, g in by.items():                       # 장중 흡수: 주문흐름 매수 우위 비율↑ + 하루 가격 폭↓
            px = g["price_at_obs"].to_numpy(float)
            of = g["ofi"].to_numpy(float)
            ok = np.isfinite(px) & (px > 0) & np.isfinite(of)
            if ok.sum() >= 20:
                share = float((of[ok] > 0).mean())
                rng = float(px[ok].max() / px[ok].min() - 1)
                absorb_rows.append((d, code, share, rng, share >= 0.6 and rng <= 0.025))
        groups = {"비교군: 같은 날 DB 전체 종목": set(by)}
        for g in sigs:
            cs = sigs[g].get(d, set()) & set(by)
            cover[g] += len(cs)
            groups[g] = cs
        for g, cs in groups.items():
            for code in cs:
                path = by[code]
                for rule in RULES:
                    for tg, st in BRACKETS:
                        out = simulate(path, rule, tg, st, cost)
                        if out:
                            res.setdefault(g, {}).setdefault(f"{rule} +{tg:.0%}/-{st:.1%}", []).append((d, *out))
        if n % 20 == 0:
            print(f"  {n}/{len(dates)}일 처리")
    # 장중 흡수 → 다음 날 (시가 진입, 종가 청산, 비용 뺌) — 같은 날 다른 종목과 비교
    idx = {str(x.date()): i for i, x in enumerate(p.dates)}
    cix = {c_: j for j, c_ in enumerate(p.codes)}
    ab = []
    for d, code, share, rng, flag in absorb_rows:
        i, j = idx.get(d), cix.get(code)
        if i is None or j is None or i + 1 >= p.T:
            continue
        o1, c1 = p["open"][i + 1, j], p["close"][i + 1, j]
        if np.isfinite(o1) and o1 > 0 and np.isfinite(c1):
            ab.append((d, flag, float(c1 / o1 - 1 - cost)))
    absorb = {"registered": ABSORB_REG, "rule": "그날 관측 중 주문흐름 매수 우위 60%↑ + 하루 가격 폭 2.5%↓ (관측 20회↑)"}
    if ab:
        A = pd.DataFrame(ab, columns=["d", "flag", "ret"])
        for part, sub in (("all", A), ("after", A[A["d"] > ABSORB_REG]), ("before", A[A["d"] <= ABSORB_REG])):
            g = sub.groupby(["d", "flag"])["ret"].mean().unstack()
            if True in g and False in g:
                diff = (g[True] - g[False]).dropna().to_numpy()
                t_ = stats.tstat_nw(diff, 1) if len(diff) >= 10 else None
                absorb[part] = {"n_signal": int(sub["flag"].sum()), "days": int(len(diff)),
                                "signal_mean": float(sub[sub.flag]["ret"].mean()), "other_mean": float(sub[~sub.flag]["ret"].mean()),
                                "diff": float(diff.mean()) if len(diff) else None, "t": round(t_, 2) if t_ is not None else None}
    print("\n[장중 흡수 → 다음 날 시가→종가]  " + absorb["rule"])
    for part, nm in (("all", "전체(참고)"), ("after", f"등록({ABSORB_REG}) 이후 판정용")):
        x = absorb.get(part)
        print(f"  {nm}: " + (f"신호 {x['n_signal']}건 {x['signal_mean']:+.2%} vs 나머지 {x['other_mean']:+.2%} · 차이 {x['diff']:+.2%} t {x['t']} ({x['days']}일)"
                              if x else "아직 없음"))
    report = {"db": DB, "absorb": absorb, "period": [dates[0], dates[-1]], "days": len(dates), "cost": cost, "coverage": cover,
              "vol_z": vz_diag, "registered": REGISTERED,
              "rules": {"R0": "시가(첫 관측) 진입", "R1": "체결강도≥120 상승 + 주문흐름>0 + 시가 위 (09:05~14:00 첫 순간)",
                        "R2": "R1 + 거래량 급증(vol_z≥1)",
                        "R3": "눌림: 시가 대비 −1.5% 이하 찍은 뒤, 시가 아래에서 체결강도 하락→상승 전환 + 주문흐름>0"},
              "results": {g: {k: summarize_split(v, k.split()[0]) for k, v in sorted(rr.items())} for g, rr in res.items()}}
    out = CFG.state_dir / "intraday_flow_test.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    report["run_at"] = pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M")
    (CFG.docs_data / "intraday_flow.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n결과 (평균 순수익 · 승률 · 확신도 t · 목표/손절/시간청산 비율 · 거래 수)")
    for g, rr in report["results"].items():
        print(f"\n[{g}]  표본 종목·일 {cover.get(g, '-')}")
        for k, v in rr.items():
            if v.get("n"):
                print(f"  {k:<16} {v['mean']:+.2%}  승률 {v['win']:.0%}  t {v['t']}  "
                      f"목표 {v['목표']:.0%}/손절 {v['손절']:.0%}/시간 {v['시간']:.0%}  n={v['n']} ({v['days']}일)")
                a = v.get("after") or {}
                if "registered" in v:
                    print(f"      └ 등록({v['registered']}) 이후 판정용: " + (f"{a['mean']:+.2%} 승률 {a['win']:.0%} t {a['t']} n={a['n']} ({a['days']}일)"
                                                                       if a.get("n") else "아직 없음 — 다음 거래일부터 쌓임"))
    print(f"\n저장: {out}\n※ 관측 간격 사이의 고가·저가는 모름 · 확신도 2 이상이어야 의미 있음 · 기간 약 5개월이라 잠정 결론")


if __name__ == "__main__":
    main()
