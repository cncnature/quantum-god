"""단타의 신 서버(app.py) — 혜안 카드 종목을 장중 DB(micro_features) 감시 대상에 넣는 패치.

구조: 장중 DB 는 별도 감시 목록이 없고, 체결강도·호가를 '조회한' 종목이 메모리(_micro_db)에 쌓이고
      5분마다 _pfs_snapshot() 이 그것을 micro_features.db 에 저장한다.
수정: 평일 09:00~15:30 매분, 퀀텀의 신 혜안 카드(C:\\quantum-god\\docs\\data\\hyean.json) 종목의
      체결강도·호가를 한 번씩 조회해 같은 경로로 기록한다. 기존 기능·목록은 건드리지 않는다.
  · 조회 함수는 서버가 이미 쓰는 것 그대로: _fetch_execution_strength → 키움 호가 → KIS 호가 → KIS 총잔량
  · 최대 20종목, 체결강도 조회 실패(0)는 기록하지 않음 (서버의 af_stage1 규칙과 같음)
  · 스케줄 등록은 기존 _pfs_snapshot 등록 바로 아래에 같은 스케줄러로 한 줄 추가

사용 (서버 PC):
  python tools\\server_patches\\patch_hyean_watch.py            # 미리 보기
  python tools\\server_patches\\patch_hyean_watch.py --apply    # 백업 후 적용 → v9_server_core.py 재시작
  (혜안 파일 위치가 다르면 서버 .env 또는 환경변수 QG_HYEAN_JSON=경로)
"""
from __future__ import annotations

import argparse
import py_compile
import shutil
import sys
import time
from pathlib import Path

APP = Path(r"C:\kr-stock-server\app.py")
MARK = "def _qg_hyean_watch("
V2 = "patch_hyean_watch v2"
HEAD = "# ★ quantum-god patch_hyean_watch"

HELPER = r'''
# ★ quantum-god patch_hyean_watch v2: 혜안 카드 종목 장중 감시 (micro_features 에 쌓이도록)
# ★ quantum-god block-begin hyean
#   v2: 서버 풀·시세관리자에 없는 종목은 (1) 네이버 실시간 시세로 체결강도 추정 힌트를 주고
#       (2) _pfs_snapshot 의 가격 확인에서 빠지므로 5분마다 직접 micro_features 에 저장한다.
_QG_HYEAN_CACHE = {"mtime": 0.0, "codes": [], "names": {}}
_QG_HYEAN_LOGGED = {}


def _qg_hyean_codes():
    p = os.environ.get("QG_HYEAN_JSON", r"C:\quantum-god\docs\data\hyean.json")
    try:
        mt = os.path.getmtime(p)
        if mt != _QG_HYEAN_CACHE["mtime"]:
            with open(p, encoding="utf-8") as f_:
                js = json.load(f_)
            cards = [c for c in js.get("cards", []) if c.get("code")]
            codes = [str(c["code"]).zfill(6) for c in cards]
            _QG_HYEAN_CACHE.update(mtime=mt, codes=list(dict.fromkeys(codes))[:20],
                                   names={str(c["code"]).zfill(6): c.get("name", "") for c in cards})
    except Exception as e:
        log.info(f"[qg-hyean] 카드 읽기 실패: {e}")
    return _QG_HYEAN_CACHE["codes"]


def _qg_naver_quotes(codes):
    out = {}
    try:
        import requests as _rq
        r = _rq.get("https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes),
                    timeout=5, headers={"User-Agent": "Mozilla/5.0"})
        for d in (r.json().get("datas") or []):
            def _n(k):
                try:
                    return float(str(d.get(k, "")).replace(",", ""))
                except Exception:
                    return None
            out[d.get("itemCode")] = {"price": _n("closePriceRaw") or _n("closePrice"),
                                      "chg_rate": _n("fluctuationsRatioRaw") or _n("fluctuationsRatio"),
                                      "volume": _n("accumulatedTradingVolumeRaw") or _n("accumulatedTradingVolume"),
                                      "name": d.get("stockName", "")}
    except Exception as e:
        log.info(f"[qg-hyean] 네이버 시세 실패: {e}")
    return out


def _qg_hyean_watch():
    # 평일 09:00~15:30 매분: 혜안 카드 종목 체결강도·호가 기록, 서버가 저장 못 하는 종목은 5분마다 직접 저장
    now = datetime.now()
    if now.weekday() >= 5:
        return
    t = now.hour * 60 + now.minute
    if not (9 * 60 <= t <= 15 * 60 + 30):
        return
    codes = _qg_hyean_codes()
    day = now.strftime("%Y-%m-%d")
    if not codes:
        if not _QG_HYEAN_LOGGED.get("empty" + day):
            _QG_HYEAN_LOGGED["empty" + day] = True
            log.info("[qg-hyean] 혜안 카드 종목을 못 읽음 — QG_HYEAN_JSON 경로 확인")
        return
    nq = _qg_naver_quotes(codes)
    diag, direct = [], []
    for code in codes:
        q = nq.get(code) or {}
        s, obi, mp = 0.0, None, 0
        try:
            hint = {"code": code, "price": q.get("price"), "chg_rate": q.get("chg_rate"),
                    "volume": q.get("volume"), "name": q.get("name")} if q.get("price") else None
            try:
                es = _fetch_execution_strength(code, stock_hint=hint) or {}
            except TypeError:
                es = _fetch_execution_strength(code) or {}
            s = float(es.get("strength", 0) or 0)
            if s > 0:
                _micro_record_strength(code, s)
            ob = _fetch_kiwoom_orderbook(code) or _kis_fetch_orderbook(code) or _kis_orderbook_fallback(code)
            if ob:
                obi = float(ob.get("obi_norm", 0) or 0)
                _micro_record_obi(code, obi)
            try:
                mp = float((_mgr_price(code, "KR") or {}).get("price", 0) or 0)
            except Exception:
                mp = 0
        except Exception as e:
            log.info(f"[qg-hyean] {code}: {e}")
        diag.append(f"{code} 강도 {s:.0f} 호가 {'O' if obi is not None else 'X'} 서버가격 {'O' if mp > 0 else 'X'}")
        if mp <= 0 or s <= 0:
            direct.append((code, s, obi, q))
    # 서버 저장(_pfs_snapshot)에서 빠지는 종목: 5분마다 직접 저장 (가격은 네이버 실시간)
    if direct and now.minute % 5 == 2:
        try:
            import sqlite3
            _pfs_init()
            conn = sqlite3.connect(_PFS_DB)
            ts = time.time()
            n = 0
            for code, s, obi, q in direct:
                if not q.get("price"):
                    continue
                vz = None
                try:
                    vz = _pfs_vol_z(code, {"acc_volume": q.get("volume")}, now)
                except Exception:
                    pass
                conn.execute("INSERT OR REPLACE INTO features (obs_time, obs_date, code, name, strength, ofi, vol_z, "
                             "strength_signal, price_at_obs, change_rate, labeled) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                             (ts, day, code, q.get("name") or _QG_HYEAN_CACHE["names"].get(code, ""),
                              s if s > 0 else None, obi, vz, "QG_DIRECT", q["price"], q.get("chg_rate") or 0))
                n += 1
            conn.commit()
            conn.close()
            if n and not _QG_HYEAN_LOGGED.get("direct" + day):
                _QG_HYEAN_LOGGED["direct" + day] = True
                log.info(f"[qg-hyean] 서버 저장에서 빠지는 {n}종목 직접 저장 시작 (strength_signal=QG_DIRECT)")
        except Exception as e:
            log.info(f"[qg-hyean] 직접 저장 실패: {e}")
    k = "diag" + day + str(now.hour) + str(now.minute // 30)
    if not _QG_HYEAN_LOGGED.get(k):
        _QG_HYEAN_LOGGED[k] = True
        log.info(f"[qg-hyean] 혜안 {len(codes)}종목 감시 · " + " | ".join(diag))

'''


def _stmt_end(src: str, start: int) -> int:
    """start 위치의 함수 호출 문장이 끝나는 줄의 끝 위치 (괄호 짝 맞춤)."""
    depth, i = 0, src.index("(", start)
    while i < len(src):
        ch = src[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return src.index("\n", i)
        i += 1
    raise ValueError("괄호 짝을 찾지 못함")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--app", default=str(APP))
    a = ap.parse_args()
    app = Path(a.app)
    src = app.read_text(encoding="utf-8")
    if V2 in src:
        print("이미 v2 가 적용돼 있습니다. 할 일 없음.")
        return
    if MARK in src and HEAD in src:                   # v1 → v2: 혜안 블록만 교체
        a0 = src.index(HEAD)
        a1 = src.index("def _pfs_snapshot(", a0)
        out = src[:a0] + HELPER.lstrip("\n") + "\n" + src[a1:]
        print("v1 → v2 업그레이드: 서버 풀에 없는 종목도 네이버 시세로 체결강도 힌트 + 서버 저장에서 빠지면 5분마다 직접 저장")
        _write(app, out, a.apply)
        return
    REG = "_qg_hyean_watch, trigger="
    if REG in src:                                   # 복구: 등록 줄은 있는데 함수가 지워진 상태 (volz v2 업그레이드 부작용)
        i = src.index("def _pfs_snapshot(")
        out = src[:i] + HELPER.lstrip("\n") + "\n" + src[i:]
        print("복구: 스케줄 등록은 남아 있고 _qg_hyean_watch 함수만 없어진 상태 → 함수를 다시 넣습니다 (등록 줄은 그대로)")
        _write(app, out, a.apply)
        return
    for fn in ("_pfs_init", "_PFS_DB", "_mgr_price", "_fetch_execution_strength", "_fetch_kiwoom_orderbook", "_kis_fetch_orderbook",
               "_kis_orderbook_fallback", "_micro_record_strength", "_micro_record_obi", "def _pfs_snapshot("):
        if fn not in src:
            sys.exit(f"'{fn}' 를 찾지 못했습니다 — 서버 버전이 달라 수정하지 않았습니다.")
    key = "scheduler.add_job(_pfs_snapshot,"
    if src.count(key) != 1:
        sys.exit(f"스케줄 등록 줄('{key}')이 정확히 1개가 아닙니다({src.count(key)}개) — 수정하지 않았습니다.")
    k = src.index(key)
    line_start = src.rindex("\n", 0, k) + 1
    indent = src[line_start:k]
    if indent.strip():
        sys.exit("스케줄 등록 줄 모양이 예상과 다릅니다 — 수정하지 않았습니다.")
    end = _stmt_end(src, k)
    add = (f"\n{indent}scheduler.add_job(_qg_hyean_watch, trigger=\"cron\", day_of_week=\"mon-fri\", "
           f"hour=\"9-15\", minute=\"*\", id=\"qg_hyean_watch\", replace_existing=True)  # ★ quantum-god")
    out = src[:end] + add + src[end:]
    i = out.index("def _pfs_snapshot(")
    out = out[:i] + HELPER.lstrip("\n") + "\n" + out[i:]
    print("바꿀 내용:")
    print("  1) _pfs_snapshot 앞에 _qg_hyean_watch() 함수 추가 (혜안 카드 최대 20종목, 평일 09:00~15:30 매분)")
    print("  2) 스케줄 등록 추가 (기존 _pfs_snapshot 등록 바로 아래):")
    print("     " + add.strip())
    _write(app, out, a.apply)


def _write(app, out, apply):
    if not apply:
        print("\n미리 보기만 했습니다. 적용하려면 --apply 를 붙여 다시 실행하세요.")
        return
    bak = app.with_name(f"{app.name}.bak_hyean_{time.strftime('%Y%m%d%H%M')}")
    shutil.copy2(app, bak)
    app.write_text(out, encoding="utf-8")
    try:
        py_compile.compile(str(app), doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(bak, app)
        sys.exit(f"문법 확인 실패 → 원래대로 되돌렸습니다.\n{e}")
    print(f"\n적용 완료 · 백업: {bak}\n단타의 신 서버(v9_server_core.py)를 재시작하세요. "
          f"09:00 이후 서버 로그에 '[qg-hyean] 혜안 카드 n종목 장중 감시 시작' 이 보이면 정상입니다.")


if __name__ == "__main__":
    main()
