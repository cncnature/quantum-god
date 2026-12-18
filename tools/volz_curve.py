"""장중 거래량 이상치(vol_z) 보정용 '시간대별 평소 누적 비율 곡선' 만들기 (서버 PC 에서 실행).

  python tools\\volz_curve.py                 # 12/15 09:35 이후 자료로 곡선 계산 → state/volz_curve.json
  python tools\\volz_curve.py --since 2026-12-15 --until 2026-12-18

배경
  v2 패치는 장 경과 비율을 (지금 − 09:00) ÷ 390분 으로 '고르게 쌓인다'고 가정했다. 실제 거래량은 장 초반에 몰려서
  (U자형) 09:10 에는 하루치의 10~20% 가 이미 쌓여 있는데 가정은 2.6% → 장 초반 vol_z 가 수백까지 부풀었다.

방법
  장중 DB 에는 vol_z 만 저장되고 누적거래량은 없다. 대신 서버가 쓴 기준(오늘을 뺀 최근 20일 일평균·표준편차)을
  네이버 일봉으로 똑같이 다시 만들어 vol_z 를 거꾸로 풀면 그 시점 누적거래량이 나온다:
      누적 = (vol_z × 표준편차 + 평균) × v2 장경과비율
  이걸 그날 최종 거래량으로 나눈 비율의 5분 단위 중앙값이 곡선이다 (종목·날짜 전체, 단조 증가로 정리).
  같은 자료로 v2(선형) 와 v3(곡선) vol_z 를 다시 계산해 장 초반 최대값이 얼마나 줄었는지 비교한다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = os.environ.get("QG_MICRO_DB", r"C:\kr-stock-server\micro_features.db")
OUT = ROOT / "state" / "volz_curve.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
OPEN, CLOSE = 9 * 60, 15 * 60 + 30


def frac_v2(m: np.ndarray) -> np.ndarray:
    return np.where(m >= CLOSE, 1.0, np.maximum(0.05, (m - OPEN) / 390.0))


def daily(code: str, s) -> pd.Series | None:
    try:
        r = s.get("https://fchart.stock.naver.com/sise.nhn",
                  params={"symbol": code, "timeframe": "day", "count": 60, "requestType": 0}, timeout=10)
        r.encoding = "euc-kr"
        recs = [x.split("|") for x in re.findall(r'data="([^"]+)"', r.text)]
        v = pd.Series({pd.Timestamp(x[0]): float(x[5]) for x in recs if len(x) >= 6})
        return v.sort_index()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-12-15")
    ap.add_argument("--until", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--start-time", default="2026-12-15 09:35", help="v2 패치가 실제로 돌기 시작한 때 (그 전 0 값 제외)")
    a = ap.parse_args()

    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    df = pd.read_sql_query("select code, obs_date, obs_time, vol_z from features "
                           "where obs_date between ? and ? and vol_z is not null", c, params=(a.since, a.until))
    start = pd.Timestamp(a.start_time).timestamp() - 9 * 3600          # obs_time 은 유닉스 시각, 기준은 한국시간
    df = df[df.obs_time >= start]
    t = pd.to_datetime(df.obs_time, unit="s") + pd.Timedelta(hours=9)
    df["m"] = t.dt.hour * 60 + t.dt.minute
    df = df[(df.m >= OPEN + 5) & (df.m <= CLOSE + 30)]
    days = sorted(df.obs_date.unique())
    print(f"장중 DB: {len(df):,}행 · {df.code.nunique()}종목 · 날짜 {', '.join(days)}", flush=True)
    if df.empty:
        sys.exit("자료가 없습니다 — 날짜나 DB 경로를 확인하세요.")

    import requests
    s = requests.Session()
    s.headers.update(UA)
    codes = sorted(df.code.unique())
    rows = []
    grp = {k: g for k, g in df.groupby(["code", "obs_date"])}
    for i, code in enumerate(codes):
        v = daily(code, s)
        time.sleep(0.05)
        if v is None or len(v) < 25:
            continue
        for d in days:
            D = pd.Timestamp(d)
            if D not in v.index:
                continue
            past = v[v.index < D].tail(20)
            past = past[past > 0]
            if len(past) < 10:
                continue
            mean, std = float(past.mean()), float(past.std(ddof=0))
            vd = float(v[D])
            if not std or vd <= 0:
                continue
            g = grp.get((code, d))
            if g is None or len(g) < 20:
                continue
            cum = (g.vol_z.to_numpy() * std + mean) * frac_v2(g.m.to_numpy())
            rows.append(pd.DataFrame({"code": code, "date": d, "m": g.m.to_numpy(), "z2": g.vol_z.to_numpy(),
                                      "cum": cum, "vd": vd, "mean": mean, "std": std}))
        if i % 100 == 0:
            print(f"  일봉 {i + 1}/{len(codes)}", flush=True)
    R = pd.concat(rows, ignore_index=True)
    R["ratio"] = R.cum / R.vd
    R = R[np.isfinite(R.ratio) & (R.ratio > 0) & (R.ratio < 3)]
    print(f"되살린 누적거래량: {len(R):,}개 시점 · {R.groupby(['code', 'date']).ngroups:,} 종목·날짜", flush=True)

    # 5분 단위 곡선 (중앙값), 단조 증가 정리, 15:30 = 그날 마감 비율
    R["b"] = (R.m // 5) * 5
    cur = R[R.m < CLOSE].groupby("b").ratio.agg(["median", "count"])
    cur = cur[cur["count"] >= 50]
    end = float(R[R.m >= CLOSE].ratio.median()) if (R.m >= CLOSE).any() else 1.0
    med = np.maximum.accumulate(cur["median"].to_numpy() / end)          # 마감 대비 비율로 (마감 = 1)
    pts = [[int(b), round(float(r), 4)] for b, r in zip(cur.index, med)] + [[CLOSE, 1.0]]

    def frac_v3(m):
        xs = np.array([p[0] for p in pts], float)
        ys = np.array([p[1] for p in pts], float)
        return np.where(m >= CLOSE, 1.0, np.interp(m, xs, ys, left=ys[0]))

    R["z3"] = (R.cum / frac_v3(R.m.to_numpy()) - R["mean"]) / R["std"]
    early = R[R.m < OPEN + 40]

    def desc(x):
        x = x.dropna()
        return {"max": round(float(x.max()), 1), "p99": round(float(x.quantile(.99)), 1),
                "p90": round(float(x.quantile(.9)), 1), "median": round(float(x.median()), 2),
                "ge3": round(float((x >= 3).mean()), 3)}

    cmp_ = {"장 초반 09:05~09:40": {"v2": desc(early.z2), "v3": desc(early.z3)},
            "하루 전체": {"v2": desc(R.z2), "v3": desc(R.z3)}}
    by_t = []
    for lo, hi in ((545, 560), (560, 600), (600, 660), (660, 780), (780, 900), (900, 931)):
        g = R[(R.m >= lo) & (R.m < hi)]
        if len(g):
            by_t.append({"구간": f"{lo // 60:02d}:{lo % 60:02d}~{hi // 60:02d}:{hi % 60:02d}",
                         "v2_med": round(float(g.z2.median()), 2), "v3_med": round(float(g.z3.median()), 2),
                         "v2_ge3": round(float((g.z2 >= 3).mean()), 3), "v3_ge3": round(float((g.z3 >= 3).mean()), 3)})
    out = {"made": datetime.now().strftime("%Y-%m-%d %H:%M"), "days": days, "points": pts, "close_ratio": round(end, 3),
           "n_points": int(len(R)), "compare": cmp_, "by_time": by_t,
           "note": "points = [장 시작 후 분(0시 기준 분), 마감 대비 누적 비율]. 15:30 이후 1. 같은 4일로 만들고 같은 4일로 비교함(표본 내)."}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"\n마감(15:30) 시점 누적 ÷ 그날 일봉 거래량 중앙값: {end:.3f}  (1 근처면 같은 거래량을 세는 것)")
    show = [p for p in pts if p[0] in (545, 550, 560, 570, 600, 630, 660, 720, 780, 840, 900, 925)]
    print("평소 누적 비율 (곡선 vs v2 선형 가정):")
    for m, r in show:
        print(f"   {m // 60:02d}:{m % 60:02d}  곡선 {r:6.1%}   선형 {max(0.05, (m - OPEN) / 390):6.1%}")
    for k, v in cmp_.items():
        print(f"{k}: v2 최대 {v['v2']['max']} · 99% {v['v2']['p99']} · 3↑ {v['v2']['ge3']:.1%}  →  "
              f"v3 최대 {v['v3']['max']} · 99% {v['v3']['p99']} · 3↑ {v['v3']['ge3']:.1%}")
    print("시간대별 중앙값 / 3 이상 비율:")
    for b in by_t:
        print(f"   {b['구간']}  v2 {b['v2_med']:+.2f} ({b['v2_ge3']:.1%})  →  v3 {b['v3_med']:+.2f} ({b['v3_ge3']:.1%})")
    print(f"\n저장: {OUT}\n다음: python tools\\server_patches\\patch_pfs_volz.py  (미리 보기) → --apply")


if __name__ == "__main__":
    main()
