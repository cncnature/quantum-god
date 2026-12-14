"""혜안 차트 판정만 따로 돌린다 (서버 PC 작업 스케줄러가 하루 두 번 실행).

  python run_hyean.py --mode evening   # 평일 20:05 — 수급 확정치로 내일 볼 종목 판정 (본 판정)
  python run_hyean.py --mode morning   # 평일 07:30 — 밤사이 바뀐 것만 다시 확인 (공시 거부권·수급 늦은 갱신)

아침 판정은 같은 종가 자료를 쓰므로 대부분 저녁과 같다. 그래서 아침 알림은 '바뀐 점'만 보낸다.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date

from qgod import bridges, hyean, hyean_track, notify, nxt, pipeline
from qgod.config import CFG
from qgod.data import dump_json

TAG = {"final": "🔥점화", "watch": "⏳대기", "near": "👀근접"}


def _load_prev() -> dict | None:
    try:
        return json.loads((CFG.docs_data / "hyean.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def _veto() -> dict:
    """오늘 날짜까지의 공시로 거부권 목록 (저녁·밤 공시까지 포함)."""
    if CFG.data_source == "synthetic" or not CFG.dart_key:
        return {}
    try:
        return bridges.dart_events(date.today()).get("veto", {})
    except Exception as e:
        print("공시 확인 실패:", type(e).__name__, e)
        return {}


def _attach_nxt(H: dict, prev: dict | None, mode: str):
    """카드마다 넥스트 거래대상 여부(프/본)와 장후 시세. 아침에는 장후 거래가 끝났으므로 시세는 어젯밤 값을 이어 쓴다."""
    got, ven = {}, {}
    if CFG.data_source != "synthetic":
        got, ven = nxt.fetch([c["code"] for c in H["cards"]], H["asof"])
        if mode == "morning":
            got = {c["code"]: c["nxt"] for c in (prev or {}).get("cards", [])
                   if c.get("nxt") and prev.get("asof") == H["asof"]}
    for c in H["cards"]:
        c["nxt"] = got.get(c["code"])
        c["venue"] = None if c["code"] not in ven else ("pre" if ven[c["code"]] else "main")
    H["nxt_n"] = sum(1 for c in H["cards"] if c.get("nxt"))
    for c in H["cards"]:                                   # 넥스트 장후 감점 → 총점·등급 다시 계산
        x = c.get("nxt") or {}
        pt = c.get("pts")
        if not pt:
            continue
        pt["minus"] = [m for m in pt["minus"] if not m.get("nxt")]
        if x.get("warn") == "down":
            pt["minus"].append({"why": f"넥스트 장후 {x['chg']:+.1%} 밀림", "pts": -5, "nxt": True})
        elif x.get("warn") == "hot":
            pt["minus"].append({"why": f"넥스트 장후 {x['chg']:+.1%} 급등 (추격 위험)", "pts": -3, "nxt": True})
        base = pt.get("base")
        hyean.finish_points(pt)
        pt["base"] = base


def _nxt_txt(c: dict) -> str:
    x = c.get("nxt")
    v = {"pre": " [프]", "main": " [본]"}.get(c.get("venue"), "")
    if not x:
        return v
    mark = " ⚠️밀림" if x["warn"] == "down" else " ⚠️갭 추격 주의" if x["warn"] == "hot" else ""
    return f"{v} · 넥스트 {x['chg']:+.1%}{mark}"


def run(mode: str = "evening", send: bool = True) -> dict:
    CFG.ensure_dirs()
    t0 = time.time()
    prev = _load_prev()
    p, F, R, labels, lab, feats = pipeline.build(None)
    veto = _veto()
    H = hyean.run(p, lab, veto)
    H["mode"], H["run_at"] = mode, time.strftime("%Y-%m-%d %H:%M")
    H["veto_today"] = {c: v for c, v in veto.items() if c in set(p.codes)}
    _attach_nxt(H, prev, mode)
    dump_json(H, CFG.docs_data / "hyean.json")
    track = None
    try:                                                   # 추천 추적 장부: 저녁 판정만 기록, 채점은 매번
        if mode == "evening":
            hyean_track.snapshot(H)
        track = hyean_track.evaluate(p, float(lab.drag))
    except Exception as e:
        print("추적 장부 실패:", type(e).__name__, e)
    f = H["funnel"]
    print(f"혜안 {mode} · {H['asof']} · {f} · 카드 {len(H['cards'])} · {time.time() - t0:.0f}초")

    if not send:
        return H
    if mode == "morning":
        lines = [f"☀️ 혜안 아침 확인 ({H['asof']} 종가 기준)"]
        old = {c["code"]: c for c in (prev or {}).get("cards", [])} if prev and prev.get("asof") == H["asof"] else None
        new = {c["code"]: c for c in H["cards"]}
        if old is None:
            lines.append("어제 저녁 판정이 없어 전체를 보냅니다.")
            lines += [f"{TAG[c['kind']]} {c['name']} {(c.get('pts') or {}).get('total', '-')}점" + _nxt_txt(c) for c in H["cards"][:6]]
        else:
            add = [c for k, c in new.items() if k not in old]
            gone = [c for k, c in old.items() if k not in new]
            moved = [c for k, c in new.items() if k in old and old[k]["kind"] != c["kind"]]
            for c in add:
                lines.append(f"➕ 새로 들어옴: {TAG[c['kind']]} {c['name']}")
            for c in gone:
                why = veto.get(c["code"], {}).get("report")
                lines.append(f"➖ 빠짐: {c['name']}" + (f" (위험 공시: {why})" if why else ""))
            for c in moved:
                lines.append(f"🔁 {c['name']}: {TAG[old[c['code']]['kind']]} → {TAG[c['kind']]}")
            if not (add or gone or moved):
                lines.append(f"어젯밤 판정과 같습니다 · 카드 {len(new)}개 · 밤사이 위험 공시 없음")
    else:
        lines = [f"🔭 혜안 저녁 판정 ({H['asof']} · 수급 확정치)",
                 f"{f['universe']}종목 → 수급 {f['s1']} → 응축 {f['s2']} → 일목 {f['s3']} → 점화 {f['s4']}"]
        for c in H["cards"][:6]:
            b = c.get("base") or {}
            pt = c.get("pts") or {}
            fc = c.get("forecast") or {}
            lines.append(f"{TAG[c['kind']]} {c['name']} {pt.get('total', '-')}점({pt.get('grade', '-')}) 일목 {int(c['score'] or 0)}/9"
                         + (f" · 5일 예상 {fc['center']:+.1%} (범위 {fc['lo']:+.0%}~{fc['hi']:+.0%})" if fc else "")
                         + (f" · 과거 5일 뒤 시장보다 오른 비율 {b['win']:.0%}" if b else "") + _nxt_txt(c))
        if not H["cards"]:
            lines.append("오늘은 조건에 맞는 종목이 없습니다.")
        if track:
            allc = next((c for c in track["conditions"] if c["cond"] == "모든 카드" and c["hold"] == 5), {})
            good = [c for c in track["conditions"] if c.get("verdict") == "유력"]
            lines.append(f"\n📒 추천 추적 {track['days_tracked']}일째 (판단은 {track['min_days']}일부터)"
                         + (f" · 카드 5일 평균 {allc['mean']:+.1%} 승률 {allc['win']:.0%}" if allc.get("n") else ""))
            for c in good[:3]:
                lines.append(f"  ✅ 유력 조건: {c['cond']} ({c['hold']}일, 카드 평균보다 {c['vs_cards']:+.1%}, t {c['t_vs_cards']})")
    lines.append("(차트 판정 참고용 — 자동매매는 검증 통과 전략만 삽니다)")
    notify.send("\n".join(lines))
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["evening", "morning"], default="evening")
    ap.add_argument("--no-notify", action="store_true")
    a = ap.parse_args()
    run(a.mode, not a.no_notify)


if __name__ == "__main__":
    main()
