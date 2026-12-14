"""실제 장부(모의) + 리스크 관리 + 주문 생성.

체결: 장 마감 후 계산한 주문은 '대기'로 저장 → 다음 실행 때 그날 시가(+슬리피지)로 체결.
리스크:
- 고점 대비 −10% → 노출 절반, −15% → 전량 현금(킬 스위치, state/kill.json 삭제 시 재개)
- 전일 손실 −3% 초과 → 오늘 신규 매수 금지
- 하락·급변 국면 → 노출 70%
"""
from __future__ import annotations

import json
import math

import numpy as np

from .config import CFG
from .data import Panel


class PaperBook:
    def __init__(self, path=None):
        self.path = path or (CFG.state_dir / "book.json")
        if self.path.exists():
            self.b = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.b = {"cash": CFG.equity, "pos": {}, "pending": [], "equity": [], "fills": [], "peak": CFG.equity}

    def save(self):
        self.path.write_text(json.dumps(self.b, ensure_ascii=False, indent=1, default=float), encoding="utf-8")

    def _px(self, p: Panel, code: str, field: str, t: int) -> float:
        i = p.codes.index(code) if code in p.codes else -1
        if i < 0:
            return float("nan")
        return float(p[field][t, i])

    def fill_pending(self, p: Panel):
        """대기 주문을 '주문일 다음 거래일 시가'로 체결."""
        left = []
        for o in self.b["pending"]:
            dates = [str(d.date()) for d in p.dates]
            if o["date"] not in dates:
                left.append(o)
                continue
            t = dates.index(o["date"]) + 1
            if t >= p.T:
                left.append(o)
                continue
            px = self._px(p, o["code"], "open", t)
            if not math.isfinite(px) or px <= 0:
                continue
            slip = 1 + CFG.slippage if o["side"] == "buy" else 1 - CFG.slippage
            fpx = px * slip
            q = o["qty"]
            fee = fpx * q * (CFG.cost_roundtrip / 2)
            pos = self.b["pos"].setdefault(o["code"], {"qty": 0, "avg": 0.0, "name": o["name"]})
            if o["side"] == "buy":
                cost = fpx * q + fee
                if cost > self.b["cash"]:
                    q = int((self.b["cash"] - fee) // fpx)
                    if q <= 0:
                        continue
                    cost = fpx * q + fee
                pos["avg"] = (pos["avg"] * pos["qty"] + fpx * q) / (pos["qty"] + q)
                pos["qty"] += q
                self.b["cash"] -= cost
            else:
                q = min(q, pos["qty"])
                self.b["cash"] += fpx * q - fee
                pos["qty"] -= q
                if pos["qty"] <= 0:
                    self.b["pos"].pop(o["code"], None)
            self.b["fills"].append({**o, "fill_date": str(p.dates[t].date()), "px": round(fpx, 1), "qty": q})
        self.b["fills"] = self.b["fills"][-500:]
        self.b["pending"] = left

    def mark(self, p: Panel) -> float:
        t = p.T - 1
        val = self.b["cash"]
        for code, pos in self.b["pos"].items():
            px = self._px(p, code, "close", t)
            if math.isfinite(px):
                pos["last"] = px
            val += pos["qty"] * pos.get("last", pos["avg"])
        d = str(p.dates[t].date())
        eq = self.b["equity"]
        if eq and eq[-1][0] == d:
            eq[-1] = [d, val]
        else:
            eq.append([d, val])
        self.b["peak"] = max(self.b.get("peak", val), val)
        return val

    def risk_scale(self, regime_now: str) -> tuple[float, list[str]]:
        notes = []
        eq = self.b["equity"]
        val = eq[-1][1] if eq else CFG.equity
        dd = val / self.b.get("peak", val) - 1
        kill = CFG.state_dir / "kill.json"
        scale = 1.0
        if kill.exists():
            notes.append("비상 정지 중 — state/kill.json 을 지우면 다시 운용")
            return 0.0, notes
        if dd <= -CFG.dd_flat:
            kill.write_text(json.dumps({"reason": f"낙폭 {dd:.1%}", "date": eq[-1][0] if eq else ""}), encoding="utf-8")
            notes.append(f"고점 대비 {dd:.1%} 하락 → 비상 정지, 전부 현금화")
            return 0.0, notes
        if dd <= -CFG.dd_half:
            scale *= 0.5
            notes.append(f"고점 대비 {dd:.1%} 하락 → 투자 비중 절반으로")
        if regime_now == "bear_vol":
            scale *= 0.7
            notes.append("급락장 → 투자 비중 70%로 줄임")
        return scale, notes

    def no_new_buys(self) -> bool:
        eq = self.b["equity"]
        return len(eq) >= 2 and eq[-1][1] / eq[-2][1] - 1 < -CFG.daily_loss_limit

    def make_orders(self, p: Panel, targets: dict, equity: float) -> list[dict]:
        t = p.T - 1
        d = str(p.dates[t].date())
        orders = []
        want = targets["weights"]
        block_buys = self.no_new_buys()
        codes = set(want) | set(self.b["pos"])
        for code in sorted(codes):
            i = p.codes.index(code) if code in p.codes else -1
            if i < 0:
                continue
            px = float(p["close"][t, i])
            if not math.isfinite(px) or px <= 0:
                continue
            cur = self.b["pos"].get(code, {}).get("qty", 0)
            tgt = int(want.get(code, 0) * equity // px)
            diff = tgt - cur
            if abs(diff) * px < max(200_000, equity * 0.002):        # 자잘한 조정은 생략 (회전율 절감)
                continue
            if diff > 0 and block_buys:
                continue
            orders.append({"date": d, "code": code, "name": p.names[i], "side": "buy" if diff > 0 else "sell",
                           "qty": abs(diff), "ref_px": px, "target_w": round(want.get(code, 0), 4)})
        self.b["pending"] = orders
        return orders

    def positions(self) -> list[dict]:
        out = []
        for code, pos in self.b["pos"].items():
            last = pos.get("last", pos["avg"])
            out.append({"code": code, "name": pos.get("name", code), "qty": pos["qty"], "avg": round(pos["avg"], 1),
                        "last": last, "pnl": last / pos["avg"] - 1 if pos["avg"] else 0.0,
                        "value": pos["qty"] * last})
        return sorted(out, key=lambda x: -x["value"])
