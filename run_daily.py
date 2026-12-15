"""매일 장 마감 후: 외부 신호 수집 → 전략 수명주기 → 배분 → 모의 주문 → 대시보드 JSON → 알림.
python run_daily.py [--no-notify]"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date

import numpy as np

from qgod import allocator, bridges, crash_track, evolve, features, hyean, notify, pipeline, regime
from qgod.arena import STATUS_KO, Arena
from qgod.config import CFG
from qgod.data import dump_json
from qgod.portfolio import PaperBook


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-notify", action="store_true")
    a = ap.parse_args()
    daily(None, not a.no_notify)


def daily(panel=None, send=True, quiet=False):
    CFG.ensure_dirs()
    t0 = time.time()
    p, F, R, labels, lab, feats = pipeline.build(panel)
    last = str(p.dates[-1].date())
    reg_now = str(labels[-1])

    snap = {"date": last, "snap": {}, "status": {}}
    if CFG.data_source != "synthetic":
        snap = bridges.collect(p.codes, names=p.names)
        bridges.log_snapshot(snap)
    veto = bridges.veto_codes(snap)

    arena = Arena()
    events = arena.daily_review(lab, last)
    fwd = evolve.forward_court(lab, arena.ledger)
    new_fwd = arena.admit({"rows": [r for r in fwd if r.get("promote")]}, last) if fwd else []

    book = PaperBook()
    book.fill_pending(p)
    equity = book.mark(p)
    scale, risk_notes = book.risk_scale(reg_now)
    alive = arena.alive()
    iso = p.dates[-1].isocalendar()
    seed = iso[0] * 100 + iso[1]                       # 주 단위로 고정 — 같은 주에는 같은 표본 (매일 들락날락 방지)
    alloc = allocator.thompson_weights(alive, seed)
    targets = allocator.build_targets(lab, alive, alloc, scale)
    for c in list(targets["weights"]):
        if c in veto:
            targets["weights"].pop(c)
            risk_notes.append(f"위험 공시로 매수 제외: {c} {veto[c]['report']}")
    orders = book.make_orders(p, targets, equity)
    if book.no_new_buys():
        risk_notes.append("어제 손실이 한도(−3%)를 넘어 오늘은 새로 사지 않음")
    book.save()
    arena.save()

    # 벤치마크: 동일가중 지수를 장부 시작일에 맞춰 정규화
    idx = regime.market_index(p)
    eq = book.b["equity"]
    bench = []
    if eq:
        base_d = np.datetime64(eq[0][0])
        base = float(idx[idx.index >= base_d].iloc[0]) if (idx.index >= base_d).any() else float(idx.iloc[-1])
        bench = [[str(d.date()), float(v / base * CFG.equity)] for d, v in idx[idx.index >= base_d].items()]
    name = dict(zip(p.codes, p.names))
    out = {
        "asof": last, "generated": time.strftime("%Y-%m-%d %H:%M"), "source": CFG.data_source, "mode": CFG.mode,
        "universe": p.N, "regime": {"now": reg_now, "ko": regime.KO[reg_now],
                                    "recent": [[str(p.dates[i].date()), str(labels[i])] for i in range(max(0, p.T - 120), p.T)]},
        "risk": {"scale": scale, "notes": risk_notes, "peak": book.b.get("peak"), "kill": (CFG.state_dir / "kill.json").exists()},
        "equity": eq[-500:], "bench": bench[-500:], "cash": book.b["cash"], "equity_now": equity,
        "positions": book.positions(), "orders": orders, "fills": book.b["fills"][-30:],
        "targets": [{"code": c, "name": name.get(c, c), "w": w} for c, w in sorted(targets["weights"].items(), key=lambda x: -x[1])],
        "gross": targets["gross"],
        "alloc": [{"gid": g, **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()},
                   **targets["per_strategy"].get(g, {})} for g, r in alloc.items()],
        "strategies": arena.summary(), "events": events, "forward_genes": [
            {k: v for k, v in r.items() if k in ("gene", "days", "hold", "side", "t", "ann", "both", "status")} for r in fwd],
        "bridges": snap.get("status", {}), "veto": veto,
        "graveyard": arena.s["graveyard"][-20:], "vault": arena.vault,
        "trials": {"raw": arena.ledger.get("n", 0), "clusters": len(arena.ledger.get("clusters", []))},
        "catalog": [{"key": k, "ko": features.KO.get(k, k), "desc": d, "ref": r, "forward_only": k.startswith("ext_")} for k, (d, r) in features.CATALOG.items()],
        "sec": round(time.time() - t0, 1),
    }
    dump_json(out, CFG.docs_data / "latest.json")
    try:                                                     # 혜안: 차트 판정 종목 카드 + 실측 확률
        H = hyean.run(p, lab, veto)
        # 서버 PC 의 혜안 전용 실행(넥스트 시세·프/본 포함)이 같은 날짜로 이미 썼으면 덮어쓰지 않는다
        try:
            old = json.loads((CFG.docs_data / "hyean.json").read_text(encoding="utf-8"))
        except Exception:
            old = {}
        if old.get("mode") and old.get("asof") >= H["asof"]:
            print("혜안: 서버 PC 판정이 이미 있어 덮어쓰지 않음")
        else:
            dump_json(H, CFG.docs_data / "hyean.json")
    except Exception as e:
        H = None
        print("혜안 실패:", type(e).__name__, e)
    try:                                                     # 급락장 낙폭주 묶음 — 전진 추적 (2026-12-15 등록)
        CT = crash_track.run(p, R, labels, lab)
    except Exception as e:
        CT = None
        print("급락장 추적 실패:", type(e).__name__, e)
    if not quiet:
        print(f"완료 · 자산 {equity:,.0f} · 주문 {len(orders)}건 · 생존 전략 {len(alive)} · {out['sec']}초")
    if send:
        lines = [f"⚛️ 퀀텀의 신 ({last}) · 시장 {regime.KO[reg_now]}",
                 f"자산 {equity:,.0f}원 · 투자 비중 {targets['gross']:.0%} · 운용 전략 {len(alive)}개"]
        lines += [f"• {e['label'][:40]}: {STATUS_KO[e['from']]} → {STATUS_KO[e['to']]}" for e in events]
        lines += [f"🧪 외부 신호 시험 운용 시작: {g}" for g in new_fwd]
        lines += [f"{'🟢' if o['side'] == 'buy' else '🔴'} {o['name']} {o['qty']}주" for o in orders[:12]]
        lines += [f"⚠️ {n}" for n in risk_notes]
        if not alive:
            lines.append("검증을 통과한 전략이 없어 현금으로 대기 중")
        if H:                                              # 혜안 상세 알림은 run_hyean.py (20:05·07:30) 가 따로 보낸다
            lines.append(f"🔭 혜안 카드 {len(H['cards'])}개 (상세는 20:05 저녁 판정에서)")
        if CT and CT["today_signal"].get("picks"):
            pk = CT["today_signal"]["picks"]
            v20 = CT["variants"]["상위 20"]["verdict"]
            lines.append(f"🌊 급락장 낙폭주 묶음 {len(pk)}종목 · 상위 20 판정 {v20} / 전체 판정 {CT['verdict']} "
                         f"(전진 추적 중, 실전 매수 신호 아님): " + ", ".join(x["name"] for x in pk[:5]))
        notify.send("\n".join(lines))
    return out


if __name__ == "__main__":
    main()
