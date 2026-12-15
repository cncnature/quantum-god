"""급락장 낙폭주 묶음 — 전진 추적 장부 (2026-12-15 사전 등록, 앞으로의 실제 결과로만 판정).

근거: '그 당시' 유니버스(생존편향 제거) 12년 실측에서 급락 에피소드 21개 중 19개가 시장보다 나았음
      (20일 보유 평균 초과 +1.51%p, 가장 좋은 에피소드 빼도 +1.37%p, 2020년 전·후 모두 플러스 — tools/crash_episodes.py).
      다만 이 주제는 대탐색 결과를 보고 고른 것이라, 과거 숫자만으로는 확정할 수 없음 → 여기서 전진 검증.

규칙 (고정 — 결과를 보고 바꾸지 않음):
  신호일   regime.classify 가 'bear_vol'(급락장)인 날의 장 마감 뒤
  종목     낙폭 지표 4개(구름 위 거리·3개월 상승세·이동평균 정배열·52주 고점 근접도) 순위 평균을
           그날 매수 가능 종목(거래대금 3억↑, ETF·ETN·리츠·스팩 제외) 안에서 다시 순위 → 하위 20%
  진입·청산  다음 날 시가 진입, 20거래일 뒤 종가 청산, 왕복 비용 0.35%
  비교     같은 날 매수 가능 종목 전체 평균 (기록해 둔 목록 기준)
  상장폐지  보유 중 시세가 끊기면 마지막 종가로 청산한 것으로 계산 (빼지 않음)
  변형     '상위 20' (2026-12-15 20:20 추가 등록, 결과 보기 전): 묶음 순위가 가장 낮은(가장 많이 빠진) 20종목만 같은 금액씩
           — 실전에서 110종목을 다 살 수 없어서. 판정 기준은 전체 묶음과 같음
  판정     급락 에피소드(10거래일 이하 끊김은 묶음) 단위
           · 끝난 에피소드 3개 이상 & 시장보다 나은 에피소드 2/3 이상 & 평균 초과 > 0 & 비용 뺀 평균 > 0 → '유력'
           · 끝난 에피소드 3개 이상인데 평균 초과 ≤ 0 → '탈락'
           · 그 전에는 '추적 중' (급락장은 1년에 1~2번 — 판정까지 시간이 걸림)
  기록     state/crash_track/YYYY-MM-DD.json (같은 날 다시 돌면 덮어씀, 지난 날짜는 고치지 않음)
결과: docs/data/crash_track.json
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import features, hyean
from .config import CFG
from .data import Panel, dump_json

REGISTERED = "2026-12-15"
DIR = CFG.state_dir / "crash_track"
LEGS = ("ichi_cloud", "mom_3_1", "trend", "pos_52w")
HOLD, COST, GAP = 20, 0.0035, 10


def picks_today(p: Panel, R: dict, labels, lab) -> dict:
    """오늘 신호 (급락장이 아니면 picks 빈 목록)."""
    t = p.T - 1
    # 오늘 장 마감 뒤 판정 → 내일 시가는 아직 없음. lab.elig 는 다음 날 시가를 요구하므로 여기서는 직접 계산
    val20 = pd.DataFrame(p["value"]).rolling(20, min_periods=10).mean().to_numpy()[t]
    c = p["close"][t]
    elig = (val20 >= CFG.min_value_krw) & np.isfinite(c) & (c > 0)
    if elig.mean() < 0.05:                                   # 가상시장 보호 (backtest.Lab 와 같은 규칙)
        elig = np.isfinite(c) & (c > 0)
    elig = elig & hyean.stock_mask(p)
    out = {"asof": str(p.dates[t].date()), "regime": str(labels[t]), "picks": [], "universe": [],
           "registered": REGISTERED}
    if any(k not in R for k in LEGS):
        out["error"] = "특징 없음: " + ",".join(k for k in LEGS if k not in R)
        return out
    if str(labels[t]) != "bear_vol":
        return out
    out["universe"] = [p.codes[j] for j in np.flatnonzero(elig)]       # 비교 기준 (신호일에만 기록)
    comp = np.nanmean(np.stack([R[k][t] for k in LEGS]), axis=0)
    comp = np.where(elig, comp, np.nan)
    rc = features.xrank(comp[None, :])[0]
    sel = np.flatnonzero(rc <= 0.2)
    sel = sel[np.argsort(rc[sel])]
    out["picks"] = [{"code": p.codes[j], "name": p.names[j], "close": float(c[j]), "rank": round(float(rc[j]), 3)}
                    for j in sel]
    return out


def snapshot(sig: dict):
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{sig['asof']}.json").write_text(json.dumps(sig, ensure_ascii=False, indent=1), encoding="utf-8")


def _ret(p: Panel, i: int, j: int) -> tuple[float | None, bool, int]:
    """(다음 날 시가 진입 → 20일 뒤 또는 지금까지 종가 수익, 끝났는지, 지난 거래일 수). 시세가 끊기면 마지막 종가."""
    if i + 1 >= p.T:
        return None, False, 0
    e = float(p["open"][i + 1, j])
    if not np.isfinite(e) or e <= 0:
        return None, False, 0
    end = min(i + HOLD, p.T - 1)
    cc = p["close"][i + 1:end + 1, j]
    ok = np.flatnonzero(np.isfinite(cc))
    if not len(ok):
        return None, False, 0
    done = i + HOLD <= p.T - 1
    return float(cc[ok[-1]] / e - 1), done, int(end - i)


VARIANTS = {"전체 묶음": None, "상위 20": 20}


def _variant(p: Panel, snaps: list[dict], top: int | None) -> dict:
    idx = {str(d.date()): i for i, d in enumerate(p.dates)}
    col = {c: j for j, c in enumerate(p.codes)}
    days = []
    for s in snaps:
        if not s.get("picks") or s["asof"] not in idx:
            continue
        i = idx[s["asof"]]
        pk = s["picks"][:top] if top else s["picks"]
        pr = [_ret(p, i, col[x["code"]]) for x in pk if x["code"] in col]
        ur = [_ret(p, i, col[c]) for c in s.get("universe", []) if c in col]
        pr = [r for r in pr if r[0] is not None]
        ur = [r for r in ur if r[0] is not None]
        if not pr or not ur:
            days.append({"asof": s["asof"], "n": len(pk), "status": "진입 전"})
            continue
        g = float(np.mean([r[0] for r in pr]))
        b = float(np.mean([r[0] for r in ur]))
        days.append({"asof": s["asof"], "i": i, "n": len(pk), "done": pr[0][1], "elapsed": pr[0][2],
                     "net": g - COST, "excess": g - b, "top": [x["name"] for x in pk[:5]]})
    eps, cur = [], []
    for d in [x for x in days if "i" in x]:
        if cur and d["i"] - cur[-1]["i"] > GAP + 1:
            eps.append(cur)
            cur = []
        cur.append(d)
    if cur:
        eps.append(cur)
    ep_rows = [{"start": e[0]["asof"], "end": e[-1]["asof"], "signal_days": len(e),
                "done": all(x["done"] for x in e) and e[-1]["i"] + GAP + 1 < p.T,
                "net": float(np.mean([x["net"] for x in e])), "excess": float(np.mean([x["excess"] for x in e]))}
               for e in eps]
    fin = [e for e in ep_rows if e["done"]]
    n, k = len(fin), sum(e["excess"] > 0 for e in fin)
    if n >= 3 and k / n >= 2 / 3 and np.mean([e["excess"] for e in fin]) > 0 and np.mean([e["net"] for e in fin]) > 0:
        verdict = "유력"
    elif n >= 3 and np.mean([e["excess"] for e in fin]) <= 0:
        verdict = "탈락"
    else:
        verdict = "추적 중"
    return {"episodes": ep_rows, "finished": n, "wins": k, "verdict": verdict, "days": days[-120:]}


def evaluate(p: Panel, sig: dict | None = None) -> dict:
    snaps = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(DIR.glob("*.json"))] if DIR.exists() else []
    var = {nm: _variant(p, snaps, top) for nm, top in VARIANTS.items()}
    last = snaps[-1] if snaps else {}
    main = var["전체 묶음"]
    rep = {"registered": REGISTERED, "rule": __doc__.split("규칙")[1].split("결과:")[0].strip(),
           "today": {"asof": last.get("asof"), "regime": last.get("regime"), "n": len(last.get("picks", [])),
                     "picks": last.get("picks", [])[:30]},
           **main, "variants": var,
           "today_signal": {k_: v for k_, v in (sig or {}).items() if k_ != "universe"}}
    dump_json(rep, CFG.docs_data / "crash_track.json")
    return rep


def run(p: Panel, R: dict, labels, lab) -> dict:
    sig = picks_today(p, R, labels, lab)
    if pd.Timestamp(sig["asof"]) >= pd.Timestamp(REGISTERED):    # 등록일 이전 기록은 만들지 않음 (전진 전용)
        snapshot(sig)
    return evaluate(p, sig)
