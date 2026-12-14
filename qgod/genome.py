"""전략 유전체: 어떤 특징을 어떤 부호·가중치로 섞고, 얼마나 사서, 얼마나 들고, 언제 쉬는지."""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass

HOLDS = (1, 3, 5, 10, 20)
TOPQ = (0.05, 0.10, 0.15, 0.20)
EXITS = ("time", "tp5", "tp8", "tp12")
REGIMES = ("any", "bull", "not_bear_vol", "calm")


@dataclass(frozen=True)
class Genome:
    genes: tuple            # ((feature, sign(+1/-1), weight(1..3)), ...)  특징 이름순 정렬
    top_q: float = 0.10
    hold: int = 10
    exit: str = "time"
    regime: str = "any"
    origin: str = "random"  # random | prior | child | mutant

    @property
    def gid(self) -> str:
        key = json.dumps([sorted(self.genes), self.top_q, self.hold, self.exit, self.regime])
        return "G" + hashlib.sha1(key.encode()).hexdigest()[:10]

    @property
    def features(self) -> frozenset:
        return frozenset(g[0] for g in self.genes)

    @property
    def complexity(self) -> int:
        return len(self.genes) + (self.exit != "time") + (self.regime != "any")

    def label(self) -> str:
        """예: 외국인 보유율↑×3 + 시가 갭 상승↓ · 상위 15% · 20일 보유"""
        from .features import KO
        gs = " + ".join(f"{KO.get(f, f)}{'↑' if s > 0 else '↓'}{'×' + str(w) if w > 1 else ''}" for f, s, w in self.genes)
        extra = [f"상위 {int(self.top_q * 100)}%", f"{self.hold}일 보유"]
        if self.exit != "time":
            extra.append(f"{self.exit[2:]}% 오르면 매도")
        if self.regime != "any":
            extra.append({"bull": "상승장에만", "not_bear_vol": "급락장엔 쉼", "calm": "잔잔한 장에만"}[self.regime])
        return f"{gs} · {' · '.join(extra)}"

    def to_dict(self):
        d = asdict(self)
        d["genes"] = [list(g) for g in self.genes]
        d["gid"] = self.gid
        d["label"] = self.label()
        return d

    @staticmethod
    def from_dict(d) -> "Genome":
        return Genome(tuple(tuple(g) for g in d["genes"]), d["top_q"], d["hold"], d["exit"], d["regime"],
                      d.get("origin", "random"))


def _norm(genes) -> tuple:
    best = {}
    for f, s, w in genes:
        best[f] = (f, s, w)
    return tuple(sorted(best.values()))


def random_genome(feats: list[str], rng: random.Random, max_genes=4) -> Genome:
    k = rng.randint(1, min(max_genes, 3))
    genes = [(f, rng.choice((1, -1)), rng.randint(1, 3)) for f in rng.sample(feats, k)]
    return Genome(_norm(genes), rng.choice(TOPQ), rng.choice(HOLDS), rng.choice(EXITS) if rng.random() < .3 else "time",
                  rng.choice(REGIMES) if rng.random() < .3 else "any", "random")


def mutate(g: Genome, feats: list[str], rng: random.Random, max_genes=4) -> Genome:
    genes = list(g.genes)
    top_q, hold, exit_, regime = g.top_q, g.hold, g.exit, g.regime
    op = rng.choice(("add", "drop", "swap", "sign", "weight", "hold", "topq", "exit", "regime"))
    if op == "add" and len(genes) < max_genes:
        f = rng.choice([x for x in feats if x not in g.features] or feats)
        genes.append((f, rng.choice((1, -1)), rng.randint(1, 3)))
    elif op == "drop" and len(genes) > 1:
        genes.pop(rng.randrange(len(genes)))
    elif op == "swap":
        i = rng.randrange(len(genes))
        f = rng.choice([x for x in feats if x not in g.features] or feats)
        genes[i] = (f, genes[i][1], genes[i][2])
    elif op == "sign":
        i = rng.randrange(len(genes))
        genes[i] = (genes[i][0], -genes[i][1], genes[i][2])
    elif op == "weight":
        i = rng.randrange(len(genes))
        genes[i] = (genes[i][0], genes[i][1], rng.randint(1, 3))
    elif op == "hold":
        hold = rng.choice(HOLDS)
    elif op == "topq":
        top_q = rng.choice(TOPQ)
    elif op == "exit":
        exit_ = rng.choice(EXITS)
    else:
        regime = rng.choice(REGIMES)
    return Genome(_norm(genes), top_q, hold, exit_, regime, "mutant")


def crossover(a: Genome, b: Genome, rng: random.Random, max_genes=4) -> Genome:
    pool = list({g[0]: g for g in a.genes + b.genes}.values())
    k = rng.randint(1, min(max_genes, len(pool)))
    genes = rng.sample(pool, k)
    pick = lambda x, y: x if rng.random() < .5 else y
    return Genome(_norm(genes), pick(a.top_q, b.top_q), pick(a.hold, b.hold), pick(a.exit, b.exit),
                  pick(a.regime, b.regime), "child")


def similarity(a: Genome, b: Genome) -> float:
    """구조 유사도: 특징 집합 자카드 × 부호 일치 + 보유기간 근접. 0~1."""
    fa, fb = a.features, b.features
    if not fa or not fb:
        return 0.0
    inter = fa & fb
    jac = len(inter) / len(fa | fb)
    sa, sb = {f: s for f, s, _ in a.genes}, {f: s for f, s, _ in b.genes}
    agree = sum(sa[f] == sb[f] for f in inter) / max(1, len(inter))
    hold_close = 1.0 if a.hold == b.hold else 0.6
    return jac * agree * hold_close


# 사용자 기존 시스템에서 이미 검증된 근거 → 초기 개체군의 '근거 사전(prior)' 씨앗
EVIDENCE_PRIORS = [
    Genome((("frgn_hold", 1, 1),), 0.20, 10, "time", "any", "prior"),        # ai-trade-desk 통과 팩터
    Genome((("frgn_hold", 1, 1),), 0.20, 20, "time", "any", "prior"),        # hold_test: 20일/연장이 더 좋음
    Genome((("frgn_streak", 1, 1),), 0.10, 1, "time", "any", "prior"),       # streak_test 5일·1일 t 3.66
    Genome((("frgn_hold", 1, 2), ("low_vol", 1, 1)), 0.15, 10, "time", "any", "prior"),
    Genome((("rev_5", 1, 1),), 0.10, 3, "time", "any", "prior"),             # 단기 반전 (문헌)
    Genome((("anti_max", 1, 1), ("mom_12_1", 1, 1)), 0.15, 20, "time", "any", "prior"),
]
