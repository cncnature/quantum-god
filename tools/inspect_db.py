"""서버 PC 기록 파일 구조 조사 — 표 이름·항목·행 수·기간·예시 1줄만 출력 (내용 전체는 읽지 않음).
python tools/inspect_db.py [파일 ...]   (인자 없으면 신 시리즈 기본 경로)"""
import json
import os
import sqlite3
import sys

DEFAULT = [r"C:\kr-stock-server\chart_god.db", r"C:\chart-scout\scout.db", r"C:\kr-stock-server\micro_features.db",
           r"C:\kr-stock-server\data\filter_history.json", r"C:\kr-stock-server\godshand_log.db"]
DATEISH = ("date", "day", "dt", "ts", "time", "created", "obs", "scan")


def show_db(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    cur = con.cursor()
    tabs = [r[0] for r in cur.execute("select name from sqlite_master where type='table'")]
    for t in tabs:
        cols = [r[1] for r in cur.execute(f'pragma table_info("{t}")')]
        try:
            n = cur.execute(f'select count(*) from "{t}"').fetchone()[0]
        except Exception:
            n = "?"
        print(f"  [표] {t}  ({n}행)")
        print(f"       항목: {', '.join(cols)[:400]}")
        for c in cols:
            if any(k in c.lower() for k in DATEISH):
                try:
                    lo, hi = cur.execute(f'select min("{c}"), max("{c}") from "{t}"').fetchone()
                    print(f"       기간({c}): {lo} ~ {hi}")
                except Exception:
                    pass
                break
        try:
            row = cur.execute(f'select * from "{t}" order by rowid desc limit 1').fetchone()
            print(f"       예시: {str(dict(zip(cols, row)))[:400]}")
        except Exception:
            pass
    con.close()


def show_json(path):
    with open(path, encoding="utf-8") as f:
        js = json.load(f)
    def desc(x, d=0):
        if isinstance(x, dict):
            ks = list(x)[:12]
            return "{" + ", ".join(f"{k}: {desc(x[k], d + 1) if d < 2 else type(x[k]).__name__}" for k in ks) + (", …" if len(x) > 12 else "") + "}"
        if isinstance(x, list):
            return f"[{len(x)}개] " + (desc(x[-1], d + 1) if x and d < 3 else "")
        return repr(x)[:40]
    print("  구조:", desc(js)[:900])


for p in (sys.argv[1:] or DEFAULT):
    print(f"\n=== {p}  ({os.path.getsize(p) / 1e6:.1f}MB)" if os.path.exists(p) else f"\n=== {p}  (없음)")
    if not os.path.exists(p):
        continue
    try:
        show_json(p) if p.lower().endswith(".json") else show_db(p)
    except Exception as e:
        print("  읽기 실패:", type(e).__name__, str(e)[:200])
