"""공매도 잔고·공매도 거래 비중 과거분 받기 (한국거래소 정보데이터시스템, pykrx) — 서버 PC 에서 실행.

준비 (한 번):
  1) data.krx.co.kr 회원가입
  2) C:\\quantum-god\\.env 에 두 줄 추가 (GitHub 에 올라가지 않는 파일)
       KRX_ID=아이디
       KRX_PW=비밀번호
  3) pip install pykrx

실행:
  python tools\\backfill_short.py --test      # 로그인·한 종목만 시험
  python tools\\backfill_short.py             # 전체 과거분 (처음 1회, 수십 분)
  python tools\\backfill_short.py --update    # 최근분만 이어 받기 (매일 16:45 PC 운용이 자동 실행)

결과: data/short/short.csv.gz  (date, code, short_bal_pct = 공매도 잔고/상장주식수 %, short_vol_pct = 공매도 거래 비중 %)
  · 한국거래소는 영업일 기준 2일 전(T+2)까지의 데이터를 줍니다.
  · 2020-03~2021-05(대형주 외), 2023-11~2025-03(전 종목) 공매도 금지 기간은 값이 비거나 0 입니다.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qgod.config import CFG  # noqa: E402  (.env 를 읽어 KRX_ID/KRX_PW 를 환경변수로 올림)

OUT = ROOT / "data" / "short" / "short.csv.gz"
START = "20160630"          # 공매도 잔고 공시 시작 무렵
PAUSE = 0.15                # 요청 사이 쉬는 시간 (초)
PART = OUT.parent / "_partial.csv.gz"   # 중간 저장 — 끊겨도 받은 종목은 건너뛰고 이어 받음


def universe() -> list[str]:
    codes = sorted(p.stem for p in CFG.cache_dir.glob("*.csv") if p.stem.isdigit() and len(p.stem) == 6)
    if codes:
        return codes
    from qgod.data import NaverSource
    return [c for c, _, _ in NaverSource().universe(CFG.top_n)]


def _one(stock, code: str, a: str, b: str) -> pd.DataFrame:
    """한 구간 조회 (잔고 비중 + 거래 비중). 자료 없는 종목은 빈 표."""
    df = pd.DataFrame(index=pd.DatetimeIndex([]))
    for fn, col in ((stock.get_shorting_balance_by_date, "short_bal_pct"),
                    (stock.get_shorting_volume_by_date, "short_vol_pct")):
        try:
            x = fn(a, b, code)
        except (KeyError, ValueError, IndexError):        # 거래소가 빈 응답을 주면 pykrx 가 KeyError — 자료 없음으로 처리
            x = None
        time.sleep(PAUSE)
        if x is not None and len(x) and "비중" in x:
            df = df.join(x[["비중"]].rename(columns={"비중": col}), how="outer")
    return df


def fetch(stock, code: str, start: str, end: str) -> pd.DataFrame | None:
    # 1) 전체 기간 한 번에 (빠름) → 2) 너무 짧게 오면 2년씩 나눠 다시
    full = _one(stock, code, start, end)
    span_days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    need_split = span_days > 800 and (full.empty or (full.index.min() - pd.Timestamp(start)).days > 400
                                      and full.index.min() > pd.Timestamp("2017-01-01"))
    frames = [full] if len(full) else []
    if need_split:
        frames = []
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        while s <= e:
            t = min(e, s + pd.DateOffset(years=2) - pd.Timedelta(days=1))
            part = _one(stock, code, s.strftime("%Y%m%d"), t.strftime("%Y%m%d"))
            if len(part):
                frames.append(part)
            s = t + pd.Timedelta(days=1)
    if not frames:
        return None
    out = pd.concat(frames)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out.index.name = "date"
    out["code"] = code
    return out.reset_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--update", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("KRX_ID") or not os.environ.get("KRX_PW"):
        sys.exit("KRX_ID / KRX_PW 가 없습니다 — C:\\quantum-god\\.env 에 두 줄을 넣어 주세요 (README 참고).")
    try:
        from pykrx import stock
    except ImportError:
        sys.exit("pykrx 가 없습니다 — pip install pykrx")
    end = pd.Timestamp.now().strftime("%Y%m%d")
    if a.test:
        df = fetch(stock, "005930", (pd.Timestamp.now() - pd.Timedelta(days=60)).strftime("%Y%m%d"), end)
        if df is None or df.empty:
            sys.exit("시험 실패 — 로그인 정보나 거래소 응답을 확인하세요.")
        print(df.tail(5).to_string(index=False))
        print(f"\n로그인·조회 정상 ({len(df)}행). 이제  python tools\\backfill_short.py  로 전체를 받으세요.")
        return
    old = pd.read_csv(OUT, dtype={"code": str}, parse_dates=["date"]) if OUT.exists() else None
    codes = universe()
    rows, fail, done = [], 0, set()
    if not a.update and PART.exists():                     # 지난번에 끊긴 전체 받기 이어서
        prev = pd.read_csv(PART, dtype={"code": str}, parse_dates=["date"])
        rows.append(prev)
        done = set(prev.code.unique())
    todo = [c for c in codes if c not in done]
    print(f"대상 {len(codes)}종목 · {'이어 받기' if a.update and old is not None else '전체'}"
          + (f" · 지난번 받은 {len(done)}종목 건너뜀" if done else ""), flush=True)
    t0 = time.time()
    for i, code in enumerate(todo, 1):
        start = START
        if a.update and old is not None:
            last = old.loc[old.code == code, "date"].max()
            if pd.notna(last):
                start = (last - pd.Timedelta(days=7)).strftime("%Y%m%d")
        try:
            df = fetch(stock, code, start, end)
            if df is not None:
                rows.append(df)
        except Exception as e:
            fail += 1
            if fail <= 5:
                print(f"  {code} 실패: {type(e).__name__} {e}")
        if i % 25 == 0:
            el = time.time() - t0
            print(f"  {i}/{len(todo)} · 남은 시간 약 {el / i * (len(todo) - i) / 60:.0f}분", flush=True)
            if not a.update and rows:                      # 중간 저장
                PART.parent.mkdir(parents=True, exist_ok=True)
                pd.concat(rows, ignore_index=True).to_csv(PART, index=False, compression="gzip", float_format="%.4f")
    if not rows:
        sys.exit("받은 데이터가 없습니다.")
    new = pd.concat(rows, ignore_index=True)
    allr = pd.concat([old, new], ignore_index=True) if old is not None else new
    allr = allr.drop_duplicates(["date", "code"], keep="last").sort_values(["code", "date"])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    allr.to_csv(OUT, index=False, compression="gzip", float_format="%.4f")
    if PART.exists() and not a.update:
        PART.unlink()
    print(f"저장: {OUT} · {len(allr):,}행 · {allr.code.nunique()}종목 · "
          f"{allr.date.min():%Y-%m-%d} ~ {allr.date.max():%Y-%m-%d} · 실패 {fail}")


if __name__ == "__main__":
    main()
