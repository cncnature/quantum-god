"""증권사 주문 실행 (내 PC 전용). 장 시작 직후(09:01~) 실행.
docs/data/latest.json 의 목표 비중을 실제 계좌 잔고와 비교해 차이만 시장가 주문.

  QG_MODE=kis_mock python run_live.py            # KIS 모의투자
  QG_MODE=live QG_LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY python run_live.py   (+ state/live_armed.json 직접 생성)
  --dry  : 주문 없이 계획만 출력
"""
from __future__ import annotations

import argparse
import json

from qgod import notify
from qgod.broker.kis import KISBroker
from qgod.config import CFG


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    latest = json.loads((CFG.docs_data / "latest.json").read_text(encoding="utf-8"))
    if latest.get("risk", {}).get("kill"):
        print("킬 스위치 작동 중 — 주문하지 않음")
        return
    br = KISBroker()
    bal = br.balance()
    total = bal["total"] or bal["cash"]
    want = {t["code"]: t["w"] for t in latest["targets"]}
    plan = []
    for code in sorted(set(want) | set(bal["holdings"])):
        px = br.price(code)
        if px <= 0:
            continue
        tgt = int(want.get(code, 0) * total // px)
        diff = tgt - bal["holdings"].get(code, 0)
        if abs(diff) * px < max(200_000, total * 0.002):
            continue
        plan.append((code, diff, px))
    sells = [x for x in plan if x[1] < 0]
    buys = [x for x in plan if x[1] > 0]
    log = []
    for code, diff, px in sells + buys:                         # 매도 먼저 → 현금 확보 후 매수
        side = "buy" if diff > 0 else "sell"
        if a.dry:
            log.append(f"[계획] {side} {code} {abs(diff)}주 @~{px:,.0f}")
            continue
        r = br.order(code, abs(diff), side)
        log.append(f"{'✅' if r['ok'] else '❌'} {side} {code} {abs(diff)}주 {r['msg']}")
    print("\n".join(log) or "주문 없음")
    if log and not a.dry:
        notify.send(f"🏦 퀀텀의 신 주문 실행 ({CFG.mode})\n" + "\n".join(log[:30]))


if __name__ == "__main__":
    main()
