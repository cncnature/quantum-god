"""공통 파이프라인: 데이터 → 특징 → 순위 → 국면 → 실험실."""
from __future__ import annotations

import numpy as np

from . import bridges, features, regime
from .backtest import Lab
from .config import CFG
from .data import Panel, load_panel


def build(p: Panel | None = None, with_forward=True):
    p = p or load_panel()
    F = features.compute(p)
    if with_forward and CFG.data_source != "synthetic":
        F.update(bridges.forward_arrays(p.dates, p.codes))
    R = features.rank_all(F)
    labels = regime.classify(p)
    lab = Lab(p, R, labels)
    hist_feats = [k for k, v in R.items() if not k.startswith("ext_") and np.isfinite(v[:int(p.T * .6)]).mean() > 0.4]
    return p, F, R, labels, lab, hist_feats


def coverage(R: dict, T: int) -> dict:
    return {k: round(float(np.isfinite(v).mean()), 3) for k, v in R.items()}
