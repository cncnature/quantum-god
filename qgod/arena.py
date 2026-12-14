"""투기장(Arena) — 전략 수명주기 관리.

  배아(법정 통과) → 🥚 incubating(그림자 매매) → ⚔️ active(실제 자금) ⇄ ⚠️ probation(감액) → ⚰️ retired(무덤)

- 전방(forward) 성과는 상태를 저장하지 않고 매일 처음부터 다시 계산한다: Lab.daily(g, 탄생일, 오늘).
  → 장부가 어긋나거나 재부팅으로 기록이 꼬이는 일이 없다.
- 드리프트: '실제 − 법정 기대' 일별 차이에 Page–Hinkley 를 걸어 평균이 꺾이면 경보.
- 무덤: 죽은 전략은 지워지지 않고 다음 진화의 '무덤 유사도' 감점에 쓰인다 (같은 실수 반복 금지).
"""
from __future__ import annotations

import json
from datetime import date

import numpy as np

from . import stats
from .backtest import Lab
from .config import CFG
from .genome import Genome, similarity

STATUS_KO = {"incubating": "시험 운용", "active": "실전 운용", "probation": "감시 중", "retired": "퇴출"}
MAX_ALIVE = 8
MAX_PROMOTE_PER_RUN = 2


class Arena:
    def __init__(self, path=None):
        self.path = path or (CFG.state_dir / "arena.json")
        if self.path.exists():
            self.s = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.s = {"strategies": {}, "graveyard": [], "ledger": {}, "vault": {"peeks": 0}, "runs": []}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.s, ensure_ascii=False, indent=1, default=float), encoding="utf-8")

    # ── 조회 ────────────────────────────────────────────────
    @property
    def ledger(self) -> dict:
        return self.s.setdefault("ledger", {})

    @property
    def vault(self) -> dict:
        return self.s.setdefault("vault", {"peeks": 0})

    def alive(self) -> dict[str, dict]:
        return {k: v for k, v in self.s["strategies"].items() if v["status"] != "retired"}

    def alive_genomes(self) -> list[Genome]:
        return [Genome.from_dict(v["genome"]) for v in self.alive().values()]

    def dead_genomes(self) -> list[Genome]:
        return [Genome.from_dict(d["genome"]) for d in self.s["graveyard"]]

    # ── 금고 열람 예산: 새 데이터가 120거래일 쌓이면 다시 채움 ─────────
    def refresh_vault(self, last_date: str, n_days_since: int):
        v = self.vault
        if v.get("since") is None:
            v["since"] = last_date
        if n_days_since >= 120:
            v.update(peeks=0, since=last_date)

    # ── 승격 ────────────────────────────────────────────────
    def admit(self, court_res: dict, today: str, corr_fn=None, max_corr: float = 0.7) -> list[str]:
        alive = self.alive_genomes()
        admitted = []
        rows = sorted([r for r in court_res["rows"] if r["promote"]], key=lambda r: -r["dsr"])
        for r in rows:
            g = Genome.from_dict(r["genome"])
            if g.gid in self.s["strategies"]:
                continue
            if any(similarity(g, a) > 0.5 for a in alive):        # 구조가 비슷한 전략이 이미 살아 있음
                r["reasons"].append("운용 중인 전략과 구성이 비슷함")
                continue
            if corr_fn is not None:
                rho = corr_fn(g, alive)
                r["max_corr"] = round(rho, 2)
                if rho > max_corr:                                 # 수익 흐름이 같은 전략 (쏠림)
                    r["reasons"].append(f"운용 중인 전략과 수익 흐름이 {rho:.0%} 겹침")
                    continue
            if len(self.alive()) >= MAX_ALIVE or len(admitted) >= MAX_PROMOTE_PER_RUN:
                break
            self.s["strategies"][g.gid] = {
                "genome": g.to_dict(), "status": "incubating", "born": today, "born_idx_date": today,
                "court": {k: r[k] for k in ("court_ann", "court_t", "court_sr", "dsr", "court_daily_mean",
                                            "court_daily_sd", "explore_t")},
                "vault": r["vault"], "history": [[today, "incubating", "검증·최종 확인 통과"]],
            }
            alive.append(g)
            admitted.append(g.gid)
        return admitted

    def bury(self, gid: str, cause: str, today: str):
        st = self.s["strategies"][gid]
        st["status"] = "retired"
        st["history"].append([today, "retired", cause])
        self.s["graveyard"].append({"gid": gid, "genome": st["genome"], "cause": cause, "date": today})
        self.s["graveyard"] = self.s["graveyard"][-300:]

    # ── 매일: 전방 성과 재계산 + 수명주기 전이 ─────────────────────
    def daily_review(self, lab: Lab, today: str) -> list[dict]:
        dates = lab.p.dates
        events = []
        for gid, st in self.alive().items():
            g = Genome.from_dict(st["genome"])
            born = np.searchsorted(dates.values, np.datetime64(st["born"]), side="right")
            fwd = lab.daily(g, born, lab.T) if lab.T - born >= 20 else {"n": 0, "ex": np.array([]), "days": []}
            ex = fwd["ex"]
            exp_mean = 0.5 * st["court"]["court_daily_mean"]          # 승자의 저주: 법정 성과를 절반으로 할인
            ph = stats.PageHinkley(CFG.ph_delta / g.hold, CFG.ph_lambda)
            alarm = False
            for x in ex:
                alarm = ph.update(x - exp_mean) or alarm
            st["forward"] = {"days": int(len(ex)), "ann": float(ex.mean() * 250) if len(ex) else 0.0,
                             "t": round(stats.tstat_nw(ex, g.hold), 2) if len(ex) >= 10 else 0.0,
                             "cum": float(np.prod(1 + ex) - 1) if len(ex) else 0.0, "ph_alarm": bool(alarm),
                             "curve": [[str(dates[d].date()), round(float(v), 5)]
                                       for d, v in zip(fwd["days"], np.cumsum(ex))][-260:]}
            prev = st["status"]
            recent = ex[-3 * g.hold:] if len(ex) else ex
            if prev == "incubating" and len(ex) >= max(CFG.incubate_days, g.hold):
                se = st["court"]["court_daily_sd"] / max(1, np.sqrt(len(ex)))
                if ex.mean() >= exp_mean - 2 * se * np.sqrt(g.hold) and not alarm:
                    st["status"] = "active"
                elif alarm:
                    self.bury(gid, "시험 운용 중 성과가 꺾임", today)
            elif prev == "active" and alarm:
                st["status"] = "probation"
            elif prev == "probation":
                if len(recent) >= g.hold and recent.mean() < 0 and alarm:
                    self.bury(gid, "성과 꺾임이 계속됨 — 수익원 소멸", today)
                elif not alarm or (len(recent) and recent.mean() > 0):
                    st["status"] = "active"
            if st["status"] != prev:
                if st["status"] != "retired":                      # 퇴역은 bury() 가 사유와 함께 기록
                    st["history"].append([today, st["status"], "성과에 따라 자동 변경"])
                events.append({"gid": gid, "label": g.label(), "from": prev, "to": st["status"]})
        return events

    def summary(self) -> list[dict]:
        out = []
        for gid, st in self.s["strategies"].items():
            out.append({"gid": gid, "label": st["genome"]["label"], "status": st["status"],
                        "status_ko": STATUS_KO[st["status"]], "born": st["born"], "court": st["court"],
                        "vault": st.get("vault"), "forward": st.get("forward", {}),
                        "history": st["history"][-6:], "genome": st["genome"]})
        order = {"active": 0, "probation": 1, "incubating": 2, "retired": 3}
        return sorted(out, key=lambda x: (order[x["status"]], -x["court"]["dsr"]))


def today_str() -> str:
    return date.today().isoformat()
