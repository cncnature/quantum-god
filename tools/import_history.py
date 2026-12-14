"""신 시리즈 과거 기록 → 퀀텀의 신 '전방 기록'(state/forward/날짜.json) 으로 한 번에 옮기기.  (서버 PC 전용, 읽기만 함)

  python tools/import_history.py            # 옮기기
  python tools/import_history.py --dry      # 몇 날짜·몇 종목이 옮겨질지만 보기

가져오는 것 (모두 '그날 장 마감 전까지 알 수 있던 값'만 — 미래 정보 금지)
  ext_ignition  차트의 신 점화 레이더  chart_god.db  engine_scan_cache.mean_score   (2026-07-01~)
  ext_scout     차트 스카우트          scout.db      recs.score (실시간 판정만)       (2026-09-17~)
                └ date=d 판정은 다음 날 07:53 에 나온다 → 다음 날 시가 매수라 미래 정보 아님
  ext_godshand  단타의 신 '신의 손'    godshand_log.db gh_log.total (그날 마지막 실행)  (2026-10-07~)
  ext_ofi       장중 주문흐름 불균형   micro_features.db 15:20 이전 관측 평균 ofi        (2026-07-07~)
  ext_strength  장중 체결강도          micro_features.db 15:20 이전 관측 평균 strength

이미 있는 날짜 파일은 합친다. 위 5개 신호는 서버 DB 값이 원본이라 덮어쓰고, 나머지(8중 필터·배당·수출·공시)는 그대로 둔다.
매일 운용 전에 pc/run_daily.ps1 이 자동으로 실행한다.
"""
import argparse
import json
import os
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "state" / "forward"
SRC = {
    "chart_god": r"C:\kr-stock-server\chart_god.db",
    "scout": r"C:\chart-scout\scout.db",
    "godshand": r"C:\kr-stock-server\godshand_log.db",
    "micro": r"C:\kr-stock-server\micro_features.db",
}


def ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def iso(d):
    d = str(d)
    return d if "-" in d else f"{d[:4]}-{d[4:6]}-{d[6:8]}"


def ok_code(c):
    c = str(c).strip().replace("A", "")
    return c if len(c) == 6 and c.isdigit() else None


def load_ignition(data):
    con = ro(SRC["chart_god"])
    n = 0
    for code, d, sc in con.execute("select code, scan_date, mean_score from engine_scan_cache where mean_score is not null"):
        c = ok_code(code)
        if c:
            data[iso(d)]["ext_ignition"][c] = float(sc)
            n += 1
    con.close()
    return n


def load_scout(data):
    con = ro(SRC["scout"])
    n = 0
    for d, sym, sc in con.execute("select date, symbol, score from recs where src='실시간' and score is not null"):
        c = ok_code(sym)
        if c:
            data[iso(d)]["ext_scout"][c] = float(sc)
            n += 1
    con.close()
    return n


def load_godshand(data):
    con = ro(SRC["godshand"])
    n = 0
    q = """select g.d, g.code, g.total from gh_log g
           join (select d, max(run_ts) mx from gh_log group by d) m on g.d = m.d and g.run_ts = m.mx
           where g.total is not null"""
    for d, code, tot in con.execute(q):
        c = ok_code(code)
        if c:
            data[iso(d)]["ext_godshand"][c] = float(tot)
            n += 1
    con.close()
    return n


def load_micro(data):
    con = ro(SRC["micro"])
    n = 0
    # obs_time 은 유닉스 초(UTC) → +9시간 해서 한국 시각 기준 하루 중 초 < 55200(15:20) 인 관측만 (장 마감 전)
    q = """select obs_date, code, avg(ofi), avg(strength) from features
           where ((cast(obs_time as integer) + 32400) % 86400) < 55200
           group by obs_date, code"""
    for d, code, ofi, st in con.execute(q):
        c = ok_code(code)
        if not c:
            continue
        if ofi is not None:
            data[iso(d)]["ext_ofi"][c] = round(float(ofi), 5)
        if st is not None:
            data[iso(d)]["ext_strength"][c] = round(float(st), 3)
        n += 1
    con.close()
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    data = defaultdict(lambda: defaultdict(dict))
    for name, fn in (("점화 레이더", load_ignition), ("차트 스카우트", load_scout),
                     ("신의 손", load_godshand), ("장중 주문흐름·체결강도", load_micro)):
        key = {"점화 레이더": "chart_god", "차트 스카우트": "scout", "신의 손": "godshand"}.get(name, "micro")
        if not os.path.exists(SRC[key]):
            print(f"  {name}: 파일 없음 {SRC[key]}")
            continue
        try:
            print(f"  {name}: {fn(data):,}건 읽음", flush=True)
        except Exception as e:
            print(f"  {name}: 실패 {type(e).__name__}: {str(e)[:150]}")
    days = sorted(data)
    if not days:
        print("옮길 기록 없음")
        return
    per = defaultdict(int)
    for d in days:
        for k in data[d]:
            per[k] += 1
    print(f"\n날짜 {len(days)}일 ({days[0]} ~ {days[-1]})")
    for k, v in sorted(per.items()):
        print(f"  {k}: {v}일치")
    if a.dry:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    for d in days:
        f = OUT / f"{d}.json"
        cur = {}
        if f.exists():
            try:
                cur = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
        for k, m in data[d].items():
            if m:                              # 서버 DB 가 원본 — 같은 신호는 DB 값으로 통일 (API 로 받은 값과 기준이 섞이지 않게)
                cur[k] = m
        f.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    print(f"\n완료 — {OUT} 에 {len(days)}개 날짜 파일 저장. 이어서 run_daily 를 돌리면 60일 넘은 신호부터 효과 판정에 들어갑니다.")


if __name__ == "__main__":
    main()
