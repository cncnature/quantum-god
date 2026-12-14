"""외부 감각기관 — 사용자의 기존 시스템과 공시를 '후보 유전자'로 끌어온다.

원칙: 외부 신호도 믿지 않는다. 과거 이력이 없는 신호는 '전방 전용 유전자'로 매일 기록만 하다가
      표본이 쌓이면 전방 법정(forward court)에서 같은 기준으로 판정받는다.
      예외는 '거부권(veto)': 사용자의 DART 백테스트에서 뚜렷이 나빴던 위험 공시는 즉시 매수 대상에서 뺀다.

연결 대상
- ai-trade-desk  docs/data/latest.json  (검증 게이트 통과 후보)
- kr-dividend-calendar  site/data.json (배당락) · data/exports.json (수출 추세)
- 신 시리즈 로컬 서버 :5000 8중 필터 · :5001 점화 레이더 · :5003 차트 스카우트 (서버 PC에서 실행 시)
- OpenDART list.json (자사주 취득·임원 소유보고·위험 공시)
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from .config import CFG

# kr-dividend-calendar backtest_report.md (2024-12~2026-12) 기준 20일 비용차감 AR 이 뚜렷이 음수인 공시
VETO_KEYWORDS = {
    "최대주주변경": -4.58, "최대주주 변경": -4.58, "교환사채": -3.70, "횡령": -2.17, "배임": -2.17,
    "감사의견": -1.57, "불성실공시": -2.0, "거래정지": -5.0,
}


def _get_json(url: str, timeout=12):
    import requests
    r = requests.get(url, timeout=timeout, headers={"User-Agent": "quantum-god/1.0"})
    r.raise_for_status()
    return r.json()


def _scores_from_any(js, name2code: dict | None = None) -> dict[str, float]:
    """로컬 서버 응답 형식을 몰라도 {종목코드: 점수} 를 뽑아낸다.
    응답 안을 끝까지 뒤져 '6자리 종목코드가 든 dict 목록' 중 가장 긴 것을 고르고,
    점수는 score·점수·prob·rank 계열 숫자 필드 → 없으면 목록 순서(위일수록 높음)."""
    import re as _re
    code_re = _re.compile(r"^A?(\d{6})$")
    score_keys = ("score", "total_score", "final_score", "ignition", "apex", "prob", "probability", "점수", "rank_score", "strength")

    def code_of(d):
        for k in ("code", "symbol", "ticker", "stock_code", "종목코드", "shcode", "isin"):
            v = d.get(k)
            if isinstance(v, (str, int)) and code_re.match(str(v).zfill(6) if isinstance(v, int) else str(v)):
                return code_re.match(str(v).zfill(6) if isinstance(v, int) else str(v)).group(1)
        for v in d.values():
            if isinstance(v, str) and code_re.match(v):
                return code_re.match(v).group(1)
        if name2code:                      # 종목코드 없이 이름만 주는 응답 (예: 단타의 신 8중 필터)
            for k in ("name", "stock_name", "종목명", "nm"):
                v = d.get(k)
                if isinstance(v, str) and v.strip() in name2code:
                    return name2code[v.strip()]
        return None

    lists = []

    def walk(x, depth=0):
        if depth > 6:
            return
        if isinstance(x, list):
            if x and all(isinstance(i, dict) for i in x[:20]):
                hits = sum(code_of(i) is not None for i in x[:50])
                if hits:
                    lists.append((hits, x))
            for i in x[:200]:
                walk(i, depth + 1)
        elif isinstance(x, dict):
            # {"005930": {...}, ...} 형태
            keyed = [k for k in x if isinstance(k, str) and code_re.match(k)]
            if len(keyed) >= 3:
                lists.append((len(keyed), [dict(v, code=k) if isinstance(v, dict) else {"code": k, "score": v} for k, v in x.items() if k in keyed]))
            for v in x.values():
                walk(v, depth + 1)

    walk(js)
    if not lists:
        return {}
    items = max(lists, key=lambda t: (t[0], len(t[1])))[1]
    out = {}
    for i, it in enumerate(items):
        c = code_of(it)
        if not c:
            continue
        sc = None
        for k in score_keys:
            for kk, v in it.items():
                if kk.lower() == k and isinstance(v, (int, float)) and not isinstance(v, bool):
                    sc = float(v)
                    break
            if sc is not None:
                break
        if sc is None:
            for kk, v in it.items():
                if any(t in kk.lower() for t in ("score", "점수", "prob")) and isinstance(v, (int, float)):
                    sc = float(v)
                    break
        out[c] = sc if sc is not None else float(len(items) - i)
    return out


def collect(codes: list[str], asof: date | None = None, names: list[str] | None = None) -> dict:
    """오늘의 외부 신호 스냅샷 {source: {code: score}} 과 연결 상태."""
    asof = asof or date.today()
    snap, status = {}, {}
    name2code = dict(zip(names, codes)) if names else {}

    def attempt(name, fn):
        try:
            snap[name] = fn()
            status[name] = {"ok": True, "n": len(snap[name])}
        except Exception as e:
            status[name] = {"ok": False, "err": f"{type(e).__name__}: {str(e)[:80]}"}

    def atd():
        js = _get_json(CFG.atd_latest_url)
        picks = js.get("picks") or []
        return {str(p.get("code")): float(len(picks) - i) for i, p in enumerate(picks) if isinstance(p, dict)}

    def divrun():
        js = _get_json(CFG.divcal_url)
        out = {}
        for ev in js.get("events", []):
            try:
                ex = datetime.fromisoformat(ev["ex_date"]).date()
            except Exception:
                continue
            bd = int(np.busday_count(asof, ex))
            if 3 <= bd <= 15:
                out[ev["code"]] = 1.0
        return out

    def exports():
        js = _get_json(CFG.exports_url)
        out = {}
        for it in js.get("items", []):
            if (it.get("yoy") or 0) > 20 and (it.get("streak_up") or 0) >= 3:
                for c in (it.get("stocks") or {}):
                    out[c] = max(out.get(c, 0), float(it["yoy"]))
        return out

    attempt("ext_atd", atd)
    attempt("ext_divrun", divrun)
    attempt("ext_export", exports)
    # 8중 필터는 종목 수백 개를 계산해서 응답에 수십 초 걸린다 → 넉넉히 기다림 (QG_LOCAL_TIMEOUT 초)
    for name, url, tmo in (("ext_filter8", CFG.filter8_url, CFG.local_timeout), ("ext_ignition", CFG.ignition_url, 30),
                           ("ext_scout", CFG.scout_url, 30)):
        attempt(name, lambda u=url, t=tmo: _scores_from_any(_get_json(u, timeout=t), name2code))
    if CFG.dart_key:
        attempt("dart", lambda: dart_events(asof))
    return {"date": asof.isoformat(), "snap": snap, "status": status}


def dart_events(asof: date) -> dict:
    """최근 30일 공시 → 이벤트 유전자(자사주·내부자) + 거부권 목록."""
    import requests
    bgn = (asof - timedelta(days=30)).strftime("%Y%m%d")
    out = {"ext_buyback": {}, "ext_insider": {}, "veto": {}}
    for page in range(1, 11):
        r = requests.get("https://opendart.fss.or.kr/api/list.json", timeout=15, params={
            "crtfc_key": CFG.dart_key, "bgn_de": bgn, "end_de": asof.strftime("%Y%m%d"),
            "page_no": page, "page_count": 100})
        js = r.json()
        for it in js.get("list", []):
            code, nm, d = it.get("stock_code") or "", it.get("report_nm", ""), it.get("rcept_dt", "")
            if not code:
                continue
            age = (asof - datetime.strptime(d, "%Y%m%d").date()).days
            if "자기주식취득결정" in nm.replace(" ", "") and age <= 28:
                out["ext_buyback"][code] = 1.0
            if "임원ㆍ주요주주특정증권등소유상황보고서" in nm and age <= 28:
                out["ext_insider"][code] = 1.0
            for kw, ar in VETO_KEYWORDS.items():
                if kw in nm and age <= 20:
                    out["veto"][code] = {"report": nm, "date": d, "ar20": ar}
        if page >= int(js.get("total_page", 1)):
            break
    return out


def log_snapshot(snap: dict):
    """전방 전용 유전자 기록 — state/forward/YYYY-MM-DD.json"""
    d = CFG.state_dir / "forward"
    d.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in snap["snap"].items() if k.startswith("ext_")}
    if "dart" in snap["snap"]:
        keep.update({k: v for k, v in snap["snap"]["dart"].items() if k.startswith("ext_")})
    f = d / f"{snap['date']}.json"
    if f.exists():                      # 같은 날 서버 PC·GitHub 가 둘 다 돌면 합친다 (한쪽만 받은 신호를 지우지 않음)
        try:
            old = json.loads(f.read_text(encoding="utf-8"))
            for k, v in keep.items():          # 이미 기록된 신호(서버 DB 원본 등)는 지우지도 덮어쓰지도 않음
                if v and not old.get(k):
                    old[k] = v
            keep = old
        except Exception:
            pass
    f.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")


def forward_arrays(dates: pd.DatetimeIndex, codes: list[str]) -> dict[str, np.ndarray]:
    """기록된 스냅샷을 (T, N) 배열로. 기록 전 날짜는 NaN, 기록이 있는 날 신호 없는 종목은 0."""
    d = CFG.state_dir / "forward"
    if not d.exists():
        return {}
    idx = {str(x.date()): i for i, x in enumerate(dates)}
    col = {c: j for j, c in enumerate(codes)}
    arrs: dict[str, np.ndarray] = {}
    for f in sorted(d.glob("*.json")):
        i = idx.get(f.stem)
        if i is None:
            continue
        js = json.loads(f.read_text(encoding="utf-8"))
        for name, m in js.items():
            a = arrs.setdefault(name, np.full((len(dates), len(codes)), np.nan, np.float32))
            a[i] = 0.0
            for c, v in m.items():
                if c in col:
                    a[i, col[c]] = float(v)
    return arrs


def veto_codes(snap: dict) -> dict:
    return (snap.get("snap", {}).get("dart") or {}).get("veto", {})
