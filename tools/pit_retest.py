"""생존편향 제거 재검증 — '그 당시' 시총 상위 종목(나중에 상장폐지된 종목 포함)으로 대탐색 통과 조건을 다시 시험.

  python tools\\pit_retest.py           # 서버 PC (KRX_ID/KRX_PW 가 .env 에 있어야 함, pykrx 필요)

사전 등록 (2026-12-15, 대탐색 결과를 보고 고정 — 여기서 다시 고르지 않음):
  조건1  최근 5일 하락폭 상위20% & 거래 한산함(Amihud) 상위20%            · 20일 보유 (대탐색 C 통과)
  조건2  [급락장] 구름 위 거리 하위20%                                    · 20일 보유 (대탐색 C 미달, 참고)
  유니버스  매월 말 코스피·코스닥 각각 시총 상위 300 (우선주 제외) → 다음 달 거래일에 적용
  비용     왕복 0.35% / 0.6% / 1.0% 세 가지
  판정     기간 A(~2020)·B(2021~2023-06)·C(2023-07~) 모두 '비용 뺀 평균 > 0, 초과 > 0', C 확신도 ≥ 2 → 통과

자료: 시총 목록 data/pit/membership.csv.gz · 지금 상위 600 밖 종목 시세 data/pit/px/<코드>.csv (끊겨도 이어서)
  · 네이버(수정주가) 먼저, 상장폐지로 없으면 한국거래소 원시 시세 + ±31% 넘는 하루 변화는 액면분할로 보고 과거 가격 보정
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from qgod import features, regime  # noqa: E402
from qgod.backtest import Lab  # noqa: E402
from qgod.config import CFG  # noqa: E402
from qgod.data import NaverSource, _to_panel, dump_json  # noqa: E402
import mine_conditions as MC  # noqa: E402

PIT = ROOT / "data" / "pit"
START = pd.Timestamp("2014-06-01")
TOP = 300
COSTS = (0.0035, 0.006, 0.010)


def quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*a, **k)


def membership(stock) -> pd.DataFrame:
    PIT.mkdir(parents=True, exist_ok=True)
    path = PIT / "membership.csv.gz"
    old = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"]) if path.exists() else pd.DataFrame()
    have = set(old["date"].dt.strftime("%Y-%m")) if len(old) else set()
    months = pd.date_range(START, pd.Timestamp.now(), freq="ME")
    rows = [old] if len(old) else []
    todo = [m for m in months if m.strftime("%Y-%m") not in have]
    if stock is None:                                   # KRX 로그인 실패 → 받아 둔 목록만
        if todo:
            print(f"  KRX 없이 진행: 최근 {len(todo)}개월 목록은 빠집니다", flush=True)
        return old
    print(f"월말 시총 목록: {len(months)}개월 중 {len(todo)}개월 받기", flush=True)
    for i, m in enumerate(todo, 1):
        try:
            d = quiet(stock.get_nearest_business_day_in_a_week, m.strftime("%Y%m%d"))
        except Exception:
            d = m.strftime("%Y%m%d")
        for mk in ("KOSPI", "KOSDAQ"):
            try:
                x = quiet(stock.get_market_cap_by_ticker, d, market=mk)
            except Exception as e:
                print(f"  {d} {mk} 실패: {type(e).__name__}", flush=True)
                continue
            if x is None or x.empty or "시가총액" not in x:
                continue
            x = x[[str(c).endswith("0") for c in x.index]]                 # 우선주 제외
            x = x.sort_values("시가총액", ascending=False).head(TOP)
            rows.append(pd.DataFrame({"date": pd.Timestamp(d), "code": x.index.astype(str), "market": mk,
                                      "mktcap": x["시가총액"].to_numpy()}))
            time.sleep(0.3)
        if i % 12 == 0:
            pd.concat(rows, ignore_index=True).to_csv(path, index=False, compression="gzip")
            print(f"  {i}/{len(todo)}개월", flush=True)
    out = pd.concat(rows, ignore_index=True)
    PIT.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, index=False, compression="gzip")
    return out


def _adjust_splits(df: pd.DataFrame) -> pd.DataFrame:
    """원시 시세: 하루 변화가 ±31% 를 넘으면(가격제한폭 밖) 액면분할·병합으로 보고 그 전 가격을 보정."""
    df = df.astype(float).copy()
    r = df["close"] / df["close"].shift(1)
    for t in df.index[(r > 1.31) | (r < 0.69)]:
        k = float(r.loc[t])
        before = df.index < t
        for c in ("open", "high", "low", "close"):
            df.loc[before, c] = df.loc[before, c] * k
        df.loc[before, "volume"] = df.loc[before, "volume"] / k
    return df


def prices(stock, codes: list[str]) -> dict[str, pd.DataFrame]:
    src = NaverSource()
    (PIT / "px").mkdir(parents=True, exist_ok=True)
    out, n_naver, n_krx, n_fail = {}, 0, 0, 0
    need_days = (pd.Timestamp.now() - START).days * 5 // 7 + 60
    for i, code in enumerate(codes, 1):
        cache = CFG.cache_dir / f"{code}.csv"
        pit = PIT / "px" / f"{code}.csv"
        df = None
        for f in (cache, pit):
            if f.exists():
                try:
                    df = pd.read_csv(f, index_col=0, parse_dates=True)
                    if len(df) > 200 and df.index.min() <= START + pd.Timedelta(days=60):
                        break
                    if f == pit:
                        break
                    df = None
                except Exception:
                    df = None
        if df is None:
            try:
                df = src.ohlcv(code, need_days)
                n_naver += 1 if len(df) else 0
            except Exception:
                df = pd.DataFrame()
            if (df is None or len(df) < 60) and stock is not None:      # 상장폐지 → 한국거래소 원시 시세
                frames = []
                s, e = START, pd.Timestamp.now()
                while s <= e:
                    t = min(e, s + pd.DateOffset(years=2) - pd.Timedelta(days=1))
                    try:
                        x = quiet(stock.get_market_ohlcv_by_date, s.strftime("%Y%m%d"), t.strftime("%Y%m%d"), code,
                                  adjusted=False)
                        if x is not None and len(x):
                            frames.append(x)
                    except Exception:
                        pass
                    time.sleep(0.25)
                    s = t + pd.Timedelta(days=1)
                if frames:
                    x = pd.concat(frames)
                    x = x[~x.index.duplicated()].sort_index()
                    m = {"시가": "open", "고가": "high", "저가": "low", "종가": "close", "거래량": "volume"}
                    df = x.rename(columns=m)[[c for c in m.values() if c in x.rename(columns=m)]]
                    df = df[df["close"] > 0]
                    df = _adjust_splits(df)
                    n_krx += 1
            if df is not None and len(df) >= 60:
                df.to_csv(pit)
            else:
                n_fail += 1
                df = None
        if df is not None:
            out[code] = df[df.index >= START - pd.Timedelta(days=400)]
        if i % 50 == 0:
            print(f"  시세 {i}/{len(codes)} (네이버 새로 {n_naver} · 거래소 {n_krx} · 실패 {n_fail})", flush=True)
    print(f"시세 준비: {len(out)}/{len(codes)}종목 (네이버 새로 {n_naver}, 거래소 원시 {n_krx}, 실패 {n_fail})", flush=True)
    return out


def _names(stock, codes: list[str]) -> dict[str, str]:
    """종목명 (ETF·리츠·스팩 걸러내기용). 상장폐지 종목은 이름을 못 받을 수 있어 빈칸으로 둔다."""
    path = PIT / "names.csv"
    have = pd.read_csv(path, dtype=str, keep_default_na=False).set_index("code")["name"].to_dict() if path.exists() else {}
    for c in codes:
        if c in have or stock is None:
            continue
        try:
            n = quiet(stock.get_market_ticker_name, c)
            have[c] = n if isinstance(n, str) else ""
        except Exception:
            have[c] = ""
    pd.DataFrame({"code": list(have), "name": list(have.values())}).to_csv(path, index=False)
    return {c: have.get(c, "") or "" for c in codes}


def build_panel(stock):
    """그 당시 유니버스 패널 → (패널, in_uni(T×N), 지금 상위 600 여부(N))."""
    mem = membership(stock)
    codes = sorted(mem["code"].unique())
    cur = {p.stem for p in CFG.cache_dir.glob("*.csv")}
    print(f"그 당시 상위였던 종목 {len(codes)}개 (지금 상위 600 에 없는 종목 {len(set(codes) - cur)}개)", flush=True)
    px = prices(stock, codes)
    names = _names(stock, list(px))
    # 시장 지수 (일목 '시장 구름'용) — 기존 패널과 같은 방식
    src, idx = NaverSource(), {}
    for sym in ("KOSPI", "KOSDAQ"):
        try:
            ix = src.ohlcv(sym, (pd.Timestamp.now() - START).days * 5 // 7 + 500)["close"]
            if len(ix) > 100:
                idx[sym] = ix
        except Exception as e:
            print(f"  {sym} 지수 실패: {type(e).__name__}", flush=True)
    meta = {}
    for c, df in px.items():
        mk = mem.loc[mem.code == c, "market"].iloc[-1]
        meta[c] = (names.get(c, ""), mk)
        if mk in idx:
            px[c] = df.assign(mkt_close=idx[mk].reindex(df.index).ffill())
    p = _to_panel(px, meta)
    # 그 당시 유니버스: 월말 목록 → 다음 달 거래일
    mem = mem.sort_values("date")
    snaps = sorted(mem["date"].unique())
    cidx = {c: j for j, c in enumerate(p.codes)}
    in_uni = np.zeros((p.T, p.N), bool)
    for k, sd in enumerate(snaps):
        lo = pd.Timestamp(sd)
        hi = pd.Timestamp(snaps[k + 1]) if k + 1 < len(snaps) else p.dates[-1] + pd.Timedelta(days=1)
        rows = np.asarray((p.dates > lo) & (p.dates <= hi))
        cols = [cidx[c] for c in mem.loc[mem.date == sd, "code"] if c in cidx]
        in_uni[np.ix_(rows, cols)] = True
    cur_mask = np.array([c in cur for c in p.codes])
    print(f"패널 {p.T}일 × {p.N}종목 · 하루 평균 유니버스 {in_uni.sum(1)[in_uni.sum(1) > 0].mean():.0f}종목", flush=True)
    return p, in_uni, cur_mask


def main():
    if not os.environ.get("KRX_ID"):
        sys.exit("KRX_ID / KRX_PW 가 .env 에 없습니다.")
    from pykrx import stock
    p, in_uni, cur_mask = build_panel(stock)

    F = features.compute(p)
    for k in F:                                                         # 순위는 그 당시 유니버스 안에서만
        F[k] = np.where(in_uni, F[k], np.nan)
    R = features.rank_all(F)
    labels = regime.classify(p)
    lab = Lab(p, R, labels)
    d = p.dates
    period_idx = {"A": np.asarray(d < MC.A_END), "B": np.asarray((d >= MC.A_END) & (d < MC.B_END)),
                  "C": np.asarray(d >= MC.B_END)}
    conds = {"조건1 최근 5일 하락폭↑ & 거래 한산함↑": (R["rev_5"] >= 0.8) & (R["illiq"] >= 0.8),
             "조건2 [급락장] 구름 위 거리 하위20%": (R["ichi_cloud"] <= 0.2) & (labels == "bear_vol")[:, None],
             "기준선 (유니버스 전체)": in_uni.copy()}
    universes = {"그 당시 상위 (생존편향 제거)": lab.elig & in_uni,
                 "지금 상위 600 만 (기존 방식, 비교용)": lab.elig & in_uni & cur_mask[None, :]}
    res = {}
    for cost in COSTS:
        nets = {}
        for h in MC.HOLDS:
            lab.ensure_hold(h)
            nets[h] = (lab.R[h] - cost).astype(np.float32)
        for un, el in universes.items():
            for cn, m in conds.items():
                res[f"{cost:.2%}|{un}|{cn}"] = MC.evaluate(np.asarray(m, bool), el, nets, lab, d, period_idx)
    rep = {"asof": pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d %H:%M"), "n_codes": p.N,
           "n_not_current": int((~cur_mask).sum()), "results": res}
    verdict = {}
    for cost in COSTS:
        r = res[f"{cost:.2%}|그 당시 상위 (생존편향 제거)|조건1 최근 5일 하락폭↑ & 거래 한산함↑"][20]
        ok = all(r[k].get("events") and r[k]["net"] > 0 and r[k]["excess"] > 0 for k in "ABC") and r["C"].get("t_ex", 0) >= 2
        verdict[f"{cost:.2%}"] = bool(ok)
    rep["verdict_cond1"] = verdict
    (CFG.state_dir / "pit_retest.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    dump_json(rep, CFG.docs_data / "pit_retest.json")
    print("\n결과 (20일 보유 · 비용 뺀 평균 / 시장 대비 초과 / 확신도)")
    for cost in COSTS:
        print(f"\n[왕복 비용 {cost:.2%}]")
        for un in universes:
            print(f"  ── {un}")
            for cn in conds:
                r = res[f"{cost:.2%}|{un}|{cn}"][20]
                cell = lambda x: (f"{x['net']:+.2%}/{x['excess']:+.2%}/t{x['t_ex']}" if x.get("events") else "표본 부족")
                print(f"    {cn:<32} A {cell(r['A'])} | B {cell(r['B'])} | C {cell(r['C'])}")
    print(f"\n조건1 통과(비용별): {verdict}")
    print("저장: state/pit_retest.json, docs/data/pit_retest.json")


if __name__ == "__main__":
    main()
