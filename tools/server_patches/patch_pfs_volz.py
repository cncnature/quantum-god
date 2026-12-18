"""단타의 신 서버(app.py) 장중 DB 거래량 이상치(vol_z) 수정 패치.

문제: _pfs_snapshot() 이 micro_features.db 에 저장할 때 vol_z 자리에 상수 0 을 넣고 있었다.
수정: 시간대를 보정한 장중 거래량 z 값을 계산해 저장한다.
  vol_z = (지금까지 누적거래량 ÷ 장 경과 비율 − 최근 20일 일평균) ÷ 20일 표준편차
  · 장 경과 비율 = (지금 − 09:00) ÷ 390분, 15:30 이후는 1 (09:05 이전은 계산하지 않음 → 빈 값)
  · v3 (2026-12-18): 선형 가정 대신 실제 '시간대별 평소 누적 비율 곡선'(U자형)을 쓴다.
    곡선은 tools\volz_curve.py 가 장중 DB 로 만든 state\volz_curve.json 에서 읽어 패치에 그대로 넣는다.
  · 20일 평균·표준편차는 종목별로 하루 한 번만 조회해 기억 (한 번에 최대 150종목씩 채움)
  · 누적거래량을 모르면 0 이 아니라 빈 값(NULL) 으로 저장 — '0 = 평소와 같음' 으로 오해하지 않게

사용 (서버 PC):
  python tools\\volz_curve.py                                   # (v3) 곡선 먼저 만들기
  python tools\\server_patches\\patch_pfs_volz.py              # 미리 보기 (바꾸지 않음)
  python tools\\server_patches\\patch_pfs_volz.py --apply      # 백업 후 적용
  그 뒤 단타의 신 서버(v9_server_core.py) 재시작.
되돌리기: 같은 폴더에 생긴 app.py.bak_volz_날짜 파일을 app.py 로 되돌려 놓으면 된다.
"""
from __future__ import annotations

import argparse
import json
import py_compile
import shutil
import sys
import time
from pathlib import Path

APP = Path(r"C:\kr-stock-server\app.py")
MARK = "_pfs_vol_z("
V2 = "patch_pfs_volz v2"
V3 = "patch_pfs_volz v3"
HEAD = "# ★ quantum-god patch_pfs_volz"          # v1·v2·v3 공통 머리
CURVE = Path(__file__).resolve().parents[2] / "state" / "volz_curve.json"

HELPER = '''
# ★ quantum-god patch_pfs_volz v2: 장중 거래량 z (시간대 보정) — 이전에는 상수 0 저장
#   v2: 서버 시세(_mgr_price)에 누적거래량이 없어서, 네이버 실시간 시세에서 여러 종목을 한 번에 받아 쓴다
_PFS_VOLSTAT = {}          # (code, 날짜) → (20일 평균, 표준편차) — 하루 한 번 조회
_PFS_VOLSTAT_BUDGET = {}   # 날짜 → 이번 회차 새 조회 수 (과부하 방지)
_PFS_VOLKEY_LOGGED = {}
_PFS_ACCVOL = {"bucket": None, "vol": {}}


def _pfs_accvol(code):
    """네이버 실시간 시세의 누적거래량 (4분 단위로 _micro_db 전체 종목을 한 번에 받아 기억)."""
    bucket = int(time.time() // 240)
    if _PFS_ACCVOL["bucket"] != bucket:
        _PFS_ACCVOL["bucket"], vol = bucket, {}
        try:
            import requests as _rq
            codes = [c for c in list(_micro_db().keys()) if isinstance(c, str) and len(c) == 6]
            for i in range(0, len(codes), 50):
                try:
                    r = _rq.get("https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes[i:i + 50]),
                                timeout=5, headers={"User-Agent": "Mozilla/5.0"})
                    for d in (r.json().get("datas") or []):
                        v = None
                        for k in ("accumulatedTradingVolumeRaw", "accumulatedTradingVolume"):
                            if d.get(k) not in (None, ""):
                                try:
                                    v = float(str(d[k]).replace(",", ""))
                                    break
                                except Exception:
                                    pass
                        if v and d.get("itemCode"):
                            vol[d["itemCode"]] = v
                except Exception as e:
                    log.debug(f"[pfs] accvol batch: {e}")
            log.info(f"[pfs] vol_z 누적거래량(네이버) {len(vol)}/{len(codes)}종목 수신")
        except Exception as e:
            log.debug(f"[pfs] accvol: {e}")
        _PFS_ACCVOL["vol"] = vol
    return _PFS_ACCVOL["vol"].get(code)


def _pfs_vol_z(code, pr, now):
    """누적거래량 ÷ 장 경과 비율 을 최근 20일 일평균과 비교한 z 값. 모르면 None (0 아님)."""
    try:
        t = now.hour * 60 + now.minute
        if t < 9 * 60 + 5:
            return None
        frac = 1.0 if t >= 15 * 60 + 30 else max(0.05, (t - 9 * 60) / 390.0)
        today = now.strftime("%Y-%m-%d")
        cum = None
        for k in ("acc_volume", "accumulated_volume", "acml_vol", "volume", "trade_volume", "total_volume"):
            v = pr.get(k) if isinstance(pr, dict) else None
            try:
                v = float(str(v).replace(",", "")) if v not in (None, "") else None
            except Exception:
                v = None
            if v and v > 0:
                cum = v
                break
        if cum is None:
            cum = _pfs_accvol(code)
        if not _PFS_VOLKEY_LOGGED.get(today):
            _PFS_VOLKEY_LOGGED[today] = True
            log.info(f"[pfs] vol_z 누적거래량 키 확인: {sorted(pr.keys()) if isinstance(pr, dict) else type(pr)} → {cum}")
        if cum is None:
            return None
        key = (code, today)
        st = _PFS_VOLSTAT.get(key)
        if st is None:
            run_key = (today, int(time.time() // 240))
            if _PFS_VOLSTAT_BUDGET.get(run_key, 0) >= 150:
                return None
            _PFS_VOLSTAT_BUDGET[run_key] = _PFS_VOLSTAT_BUDGET.get(run_key, 0) + 1
            daily = _fetch_naver_daily_ohlcv(code, days=25) or []
            tk = today.replace("-", "")
            vols = []
            for d in daily:
                ds = str(d.get("date", d.get("dt", ""))).replace("-", "").replace(".", "")[:8]
                if ds == tk:
                    continue                      # 오늘(진행 중) 줄은 기준에서 뺌
                vv = d.get("volume", 0) or 0
                if vv > 0:
                    vols.append(float(vv))
            vols = vols[-20:]
            if len(vols) < 10:
                _PFS_VOLSTAT[key] = (None, None)
                return None
            import statistics
            st = (statistics.mean(vols), statistics.pstdev(vols) or None)
            _PFS_VOLSTAT[key] = st
        mean_v, std_v = st
        if not mean_v or not std_v:
            return None
        return round((cum / frac - mean_v) / std_v, 2)
    except Exception as e:
        log.debug(f"[pfs] vol_z {code}: {e}")
        return None

'''


def helper_v3(points) -> str:
    """v2 도우미에서 장 경과 비율만 곡선 보간으로 바꾼 것."""
    h = HELPER.replace("# ★ quantum-god patch_pfs_volz v2: 장중 거래량 z (시간대 보정) — 이전에는 상수 0 저장",
                       "# ★ quantum-god patch_pfs_volz v3: 장중 거래량 z (시간대 보정, 실제 U자 누적 곡선) — v2 는 선형 가정")
    curve = "_PFS_CURVE = " + repr([tuple(p) for p in points]) + "   # (0시 기준 분, 마감 대비 평소 누적 비율)\n"
    fn = (
        "\n\ndef _pfs_frac(t):\n"
        "    \"\"\"평소 이 시각까지 하루 거래량의 몇 % 가 쌓이는지 (곡선 직선 보간).\"\"\"\n"
        "    if t >= 15 * 60 + 30:\n"
        "        return 1.0\n"
        "    pts = _PFS_CURVE\n"
        "    if t <= pts[0][0]:\n"
        "        return max(0.02, pts[0][1])\n"
        "    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):\n"
        "        if x0 <= t <= x1:\n"
        "            return max(0.02, y0 + (y1 - y0) * (t - x0) / max(1, x1 - x0))\n"
        "    return 1.0\n")
    h = h.replace("_PFS_ACCVOL = {\"bucket\": None, \"vol\": {}}\n",
                  "_PFS_ACCVOL = {\"bucket\": None, \"vol\": {}}\n" + curve, 1)
    h = h.replace("\n\ndef _pfs_vol_z(code, pr, now):", fn + "\n\ndef _pfs_vol_z(code, pr, now):", 1)
    old = "        frac = 1.0 if t >= 15 * 60 + 30 else max(0.05, (t - 9 * 60) / 390.0)\n"
    assert old in h
    h = h.replace(old, "        frac = _pfs_frac(t)\n", 1)
    return h


def _load_curve():
    if not CURVE.exists():
        sys.exit(f"곡선 파일이 없습니다: {CURVE}\n먼저  python tools\\volz_curve.py  를 실행하세요.")
    c = json.loads(CURVE.read_text(encoding="utf-8"))
    pts = c["points"]
    ys = [p[1] for p in pts]
    if len(pts) < 20 or any(b < a for a, b in zip(ys, ys[1:])) or not (0 < ys[0] < 0.6) or abs(ys[-1] - 1) > 1e-6:
        sys.exit("곡선 모양이 이상합니다 (점 20개 미만·감소 구간·시작값 범위 밖) — 적용하지 않았습니다.")
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--app", default=str(APP))
    a = ap.parse_args()
    app = Path(a.app)
    src = app.read_text(encoding="utf-8")
    if V3 in src:
        print("이미 v3 가 적용돼 있습니다. 곡선을 새로 넣으려면 백업으로 되돌린 뒤 다시 적용하세요.")
        return
    if MARK in src and HEAD in src:                            # v1·v2 → v3 업그레이드: 도우미 블록만 교체
        c = _load_curve()
        a0 = src.index(HEAD)
        a1 = src.index("def _pfs_snapshot(", a0)
        for other in ("# ★ quantum-god patch_hyean_watch", "# ★ quantum-god block-begin"):
            k = src.find(other, a0 + 10, a1)
            if k != -1:
                a1 = min(a1, k)                               # 다른 패치 블록은 건드리지 않음
        out = src[:a0] + helper_v3(c["points"]).lstrip("\n") + "\n" + src[a1:]
        if out.count("def _pfs_vol_z(") != 1 or "def _qg_hyean_watch" in src and "def _qg_hyean_watch" not in out:
            sys.exit("교체 범위가 다른 코드를 건드립니다 — 수정하지 않았습니다.")
        print(f"→ v3 업그레이드: 장 경과 비율을 실제 누적 곡선으로 ({', '.join(c['days'])} 자료)")
        for m, r in c["points"]:
            if m in (545, 560, 600, 660, 780, 900):
                print(f"   {m // 60:02d}:{m % 60:02d}  평소 누적 {r:.1%}  (v2 선형 {max(0.05, (m - 540) / 390):.1%})")
        _write(app, out, a.apply)
        return
    i = src.find("def _pfs_snapshot(")
    if i < 0:
        sys.exit("_pfs_snapshot 함수를 찾지 못했습니다 — 수정하지 않았습니다.")
    j = src.find("\ndef ", i + 10)
    body = src[i:j]
    old = "cur_strength, cur_ofi, 0,"
    if body.count(old) != 1:
        sys.exit(f"저장 줄('{old}')이 함수 안에 정확히 1개가 아닙니다({body.count(old)}개) — 수정하지 않았습니다.")
    new_body = body.replace(old, "cur_strength, cur_ofi, _pfs_vol_z(code, pr, now),")
    out = src[:i] + helper_v3(_load_curve()["points"]).lstrip("\n") + "\n" + new_body + src[j:]
    print("바꿀 내용:")
    print("  1) _pfs_snapshot 앞에 _pfs_vol_z() 함수 추가 (시간대 보정 장중 거래량 z)")
    print(f"  2) 저장 줄  {old}  →  cur_strength, cur_ofi, _pfs_vol_z(code, pr, now),")
    _write(app, out, a.apply)


def _write(app, out, apply):
    if not apply:
        print("\n미리 보기만 했습니다. 적용하려면 --apply 를 붙여 다시 실행하세요.")
        return
    bak = app.with_name(f"{app.name}.bak_volz_{time.strftime('%Y%m%d%H%M')}")
    shutil.copy2(app, bak)
    app.write_text(out, encoding="utf-8")
    try:
        py_compile.compile(str(app), doraise=True)
    except py_compile.PyCompileError as e:
        shutil.copy2(bak, app)
        sys.exit(f"문법 확인 실패 → 원래대로 되돌렸습니다.\n{e}")
    print(f"\n적용 완료 · 백업: {bak}\n단타의 신 서버를 재시작하면 다음 5분 스냅샷부터 vol_z 가 저장됩니다.")


if __name__ == "__main__":
    main()
