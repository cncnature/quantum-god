"""혜안 추천 추적 장부 — 매일 실제로 카드에 오른 종목(점화·대기·근접)의 그 뒤 성적을 쌓고,
어떤 조건이 '실전에서' 통하는지 찾는다.

  기록: state/hyean_track/YYYY-MM-DD.json  (저녁 판정 때 카드 스냅샷 — 이후 절대 수정하지 않음)
  채점: 판정 다음 날 시가 진입 → 1~5일 뒤 종가 수익(비용 뺀), 다음 날 장중 고가·저가, 5일 최대 상승·최대 하락
  결과: docs/data/hyean_track.json  (조건별 성적 + 최근 카드 결과)

조건 찾기의 규칙 (데이터 뒤지기로 '우연히 좋아 보이는 조건'을 고르지 않도록):
  · 조건 목록은 미리 정해 둔 것만 시험 (카드 종류·등급·프/본·넥스트 장후·항목 만점 여부·RSI·변동폭)
  · 날짜 단위로 묶어 확신도 t 계산 (같은 날 종목끼리는 독립이 아님)
  · 여러 조건을 동시에 보므로 BH-FDR 10% 로 보정, 그리고 추적 60거래일 이상 + t ≥ 2.8 일 때만 '유력'
  · 비교 기준은 같은 날 카드 전체 평균 (조건이 카드 안에서 더 나은지) 과 0 (비용 뺀 뒤 돈이 되는지) 둘 다
"""
from __future__ import annotations

import json
from math import erf, sqrt

import numpy as np

from . import stats
from .config import CFG
from .data import Panel, dump_json

DIR = CFG.state_dir / "hyean_track"
DAYS = (1, 2, 3, 4, 5)
MIN_DAYS = 60
T_MIN = 2.8


def snapshot(H: dict):
    """저녁 판정 카드를 그날 장부에 기록 (같은 날 다시 돌면 덮어씀 — 아침 확인은 기록하지 않음)."""
    DIR.mkdir(parents=True, exist_ok=True)
    keep = []
    for c in H.get("cards", []):
        pt, fc = c.get("pts") or {}, c.get("forecast") or {}
        keep.append({"code": c["code"], "name": c["name"], "kind": c["kind"], "close": c["close"],
                     "total": pt.get("total"), "grade": pt.get("grade"),
                     "parts": {x["k"]: x["got"] / x["max"] for x in pt.get("parts", [])},
                     "minus": [m["why"] for m in pt.get("minus", [])],
                     "venue": c.get("venue"), "nxt": (c.get("nxt") or {}).get("chg"),
                     "rsi": c.get("rsi"), "sigma5": fc.get("sigma"), "stages": c.get("stages"),
                     "ichi": c.get("score"), "absorb": c.get("absorb"), "defend": c.get("defend")})
    (DIR / f"{H['asof']}.json").write_text(json.dumps({"asof": H["asof"], "cards": keep}, ensure_ascii=False, indent=1),
                                           encoding="utf-8")


def _load() -> list[dict]:
    if not DIR.exists():
        return []
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(DIR.glob("*.json"))]


def _outcome(p: Panel, cost: float, d: str, code: str) -> dict | None:
    idx = {str(x.date()): i for i, x in enumerate(p.dates)}
    if d not in idx or code not in p.codes:
        return None
    i, j = idx[d], p.codes.index(code)
    if i + 1 >= p.T:
        return None                                     # 아직 다음 날 시가 없음
    o = p["open"][i + 1, j]
    if not np.isfinite(o) or o <= 0:
        return None
    out = {"entry": float(o), "ret": {}}
    for k in DAYS:
        if i + k < p.T and np.isfinite(p["close"][i + k, j]):
            out["ret"][k] = float(p["close"][i + k, j] / o - 1 - cost)
    out["d1_high"] = float(p["high"][i + 1, j] / o - 1)
    out["d1_low"] = float(p["low"][i + 1, j] / o - 1)
    e = min(p.T, i + 6)
    out["mfe5"] = float(np.nanmax(p["high"][i + 1:e, j]) / o - 1)
    out["mae5"] = float(np.nanmin(p["low"][i + 1:e, j]) / o - 1)
    out["done"] = len(out["ret"]) == len(DAYS)
    return out


CONDITIONS = [
    ("모든 카드", lambda c: True),
    ("🔥 점화", lambda c: c["kind"] == "final"),
    ("⏳ 대기", lambda c: c["kind"] == "watch"),
    ("👀 근접", lambda c: c["kind"] == "near"),
    ("점수 S·A (70점↑)", lambda c: (c.get("total") or 0) >= 70),
    ("점수 B 이하 (70점 미만)", lambda c: (c.get("total") or 0) < 70),
    ("프 (넥스트 거래대상)", lambda c: c.get("venue") == "pre"),
    ("본 (정규장만)", lambda c: c.get("venue") == "main"),
    ("넥스트 장후 −3% 이하", lambda c: c.get("nxt") is not None and c["nxt"] <= -0.03),
    ("넥스트 장후 +3% 이상", lambda c: c.get("nxt") is not None and c["nxt"] >= 0.03),
    ("수급 만점", lambda c: (c.get("parts") or {}).get("supply", 0) >= 0.99),
    ("수급 0점", lambda c: (c.get("parts") or {}).get("supply", 1) <= 0.01),
    ("응축 만점", lambda c: (c.get("parts") or {}).get("tight", 0) >= 0.99),
    ("점화 만점", lambda c: (c.get("parts") or {}).get("fire", 0) >= 0.99),
    ("일목 9개 중 8개↑", lambda c: (c.get("ichi") or 0) >= 8),
    ("RSI 75 이상 (과열)", lambda c: (c.get("rsi") or 0) >= 75),
    ("RSI 60 미만", lambda c: (c.get("rsi") or 100) < 60),
    ("변동폭 큼 (5일 ±8%↑)", lambda c: (c.get("sigma5") or 0) >= 0.08),
    ("변동폭 작음 (5일 ±5%↓)", lambda c: 0 < (c.get("sigma5") or 0) <= 0.05),
    # 선행 신호 (2026-12-15 사전 등록)
    ("선행: 조용한 흡수 (10일 중 3일↑)", lambda c: (c.get("absorb") or 0) >= 0.3),
    ("선행: 하락장 저가 방어 (70%↑)", lambda c: (c.get("defend") or 0) >= 0.7),
]


def _p_two(t: float) -> float:
    return float(2 * (1 - 0.5 * (1 + erf(abs(t) / sqrt(2)))))


def _test(rows: list[tuple[str, float, float]]) -> dict:
    """rows: (날짜, 수익, 같은 날 카드 평균) → 0 대비·카드 평균 대비 확신도 (날짜 묶음)."""
    if not rows:
        return {"n": 0}
    by: dict[str, list] = {}
    for d, r, m in rows:
        by.setdefault(d, []).append((r, r - m))
    raw = np.array([np.mean([x[0] for x in v]) for v in by.values()])
    rel = np.array([np.mean([x[1] for x in v]) for v in by.values()])
    t0 = stats.tstat_nw(raw, 1) if len(raw) >= 10 else None
    t1 = stats.tstat_nw(rel, 1) if len(rel) >= 10 else None
    r_all = np.array([r for _, r, _ in rows])
    return {"n": len(rows), "days": len(by), "mean": float(r_all.mean()), "win": round(float((r_all > 0).mean()), 3),
            "vs_cards": float(rel.mean()), "t": round(t0, 2) if t0 is not None else None,
            "t_vs_cards": round(t1, 2) if t1 is not None else None}


def evaluate(p: Panel, cost: float, recent: int = 40) -> dict:
    snaps = _load()
    graded = []
    for s in snaps:
        for c in s["cards"]:
            oc = _outcome(p, cost, s["asof"], c["code"])
            graded.append({**c, "asof": s["asof"], "out": oc})
    days_tracked = len({g["asof"] for g in graded if g["out"]})
    res = {"asof": str(p.dates[-1].date()), "snap_days": len(snaps), "days_tracked": days_tracked, "cost": cost,
           "min_days": MIN_DAYS, "t_min": T_MIN, "conditions": [], "recent": []}
    for hd in DAYS:
        day_mean: dict[str, float] = {}
        for d in {g["asof"] for g in graded}:
            v = [g["out"]["ret"][hd] for g in graded if g["asof"] == d and g["out"] and hd in g["out"]["ret"]]
            if v:
                day_mean[d] = float(np.mean(v))
        for name, f in CONDITIONS:
            rows = [(g["asof"], g["out"]["ret"][hd], day_mean[g["asof"]]) for g in graded
                    if g["out"] and hd in g["out"]["ret"] and f(g)]
            st = _test(rows)
            st.update({"cond": name, "hold": hd})
            res["conditions"].append(st)
    # 다중 비교 보정 (조건 × 보유일 전체, 카드 평균 대비 확신도 기준)
    ps = [(_p_two(c["t_vs_cards"]) if c.get("t_vs_cards") is not None else 1.0) for c in res["conditions"]]
    keep = stats.bh_fdr(ps, 0.10) if ps else []
    for c, k in zip(res["conditions"], keep):
        c["fdr_pass"] = bool(k)
        c["verdict"] = ("유력" if k and c.get("days", 0) >= MIN_DAYS and abs(c.get("t_vs_cards") or 0) >= T_MIN
                        else "표본 부족" if c.get("days", 0) < MIN_DAYS else "근거 없음")
    # 다음 날 장중 (시가 진입 기준) 요약
    d1 = [g["out"] for g in graded if g["out"]]
    if d1:
        res["d1"] = {"n": len(d1), "high_med": float(np.median([x["d1_high"] for x in d1])),
                     "low_med": float(np.median([x["d1_low"] for x in d1])),
                     "p_up2": round(float(np.mean([x["d1_high"] >= 0.02 for x in d1])), 3),
                     "p_dn2": round(float(np.mean([x["d1_low"] <= -0.02 for x in d1])), 3)}
    for g in sorted(graded, key=lambda g: g["asof"], reverse=True)[:recent]:
        o = g["out"] or {}
        res["recent"].append({"asof": g["asof"], "code": g["code"], "name": g["name"], "kind": g["kind"],
                              "total": g.get("total"), "grade": g.get("grade"), "venue": g.get("venue"),
                              "ret": o.get("ret", {}), "mfe5": o.get("mfe5"), "mae5": o.get("mae5"),
                              "d1_high": o.get("d1_high"), "d1_low": o.get("d1_low"), "pending": not o})
    dump_json(res, CFG.docs_data / "hyean_track.json")
    return res
