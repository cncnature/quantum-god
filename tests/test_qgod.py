"""핵심 성질 시험: 미래정보 없음 · 무신호 시장에선 아무것도 승격 안 됨 · 심어 둔 신호는 찾음 · 실전 잠금."""
import os
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QG_DATA", "synthetic")

from qgod import backtest, data, evolve, features, regime, stats  # noqa: E402
from qgod.genome import Genome  # noqa: E402


def build(effect, n_days=1600, seed=11):
    p = data.load_synthetic(effect=effect, n_days=n_days, seed=seed)
    F = features.compute(p)
    R = features.rank_all(F)
    lab = backtest.Lab(p, R, regime.classify(p))
    return p, F, R, lab


def test_no_lookahead():
    p, F, _, _ = build(0.0, n_days=600)
    t = 400
    q = p.upto(t + 1)
    G = features.compute(q)
    for k in F:
        a, b = F[k][t], G[k][t]
        m = np.isfinite(a) & np.isfinite(b)
        assert np.allclose(a[m], b[m], atol=1e-4), k


def test_daily_engine_matches_period_engine():
    _, _, _, lab = build(0.0004, n_days=1400)
    g = Genome((("frgn_hold", 1, 1),), 0.2, 10)
    per = np.mean([lab.evaluate(g, 840, 1190, o)["ex"].mean() for o in range(10)]) / 10
    day = lab.daily(g, 840, 1190)["ex"].mean()
    assert abs(per - day) < 2e-4


def run_court(effect, n_days, seed=11):
    _, _, R, lab = build(effect, n_days, seed)
    led, vs = {}, {}
    ev = evolve.Evolver(lab, list(R), led, [], [], seed=3)
    c = ev.run(10, 32, log=lambda *a: None)
    return evolve.court(lab, c, led, vs, evolve.pbo_pool(ev)) if c else {"rows": []}


def test_null_market_promotes_nothing():
    res = run_court(0.0, 1800)
    assert not any(r["promote"] for r in res["rows"])


@pytest.mark.slow
def test_planted_signal_is_found():
    res = run_court(0.0004, 2600)
    winners = [r for r in res["rows"] if r["promote"]]
    assert winners, "심어 둔 신호를 찾지 못함"
    assert all(any(g[0] == "frgn_hold" for g in r["genome"]["genes"]) for r in winners)


def test_dsr_baseline_rises_with_trials():
    assert stats.expected_max_sr(1000, 0.5) > stats.expected_max_sr(10, 0.5)


def test_pbo_on_noise_is_high():
    rng = np.random.default_rng(0)
    M = rng.normal(0, 1, (64, 20))
    assert stats.pbo_cscv(M)["pbo"] > 0.3


def test_live_lock(monkeypatch, tmp_path):
    monkeypatch.setenv("KIS_APP_KEY", "x")
    monkeypatch.setenv("KIS_APP_SECRET", "x")
    monkeypatch.setenv("KIS_ACCOUNT", "12345678")
    from qgod.broker import kis
    from qgod.config import CFG
    monkeypatch.setattr(CFG, "state_dir", tmp_path)
    monkeypatch.setattr(CFG, "live_confirm", "")
    b = kis.KISBroker("live")
    with pytest.raises(PermissionError):
        b.order("005930", 1, "buy")
    monkeypatch.setattr(CFG, "live_confirm", kis.LIVE_PHRASE)
    with pytest.raises(PermissionError):           # 잠금 ③ 파일 없음
        b.order("005930", 1, "buy")


def test_hyean_no_lookahead():
    """일목·혜안 판정이 미래 데이터에 영향받지 않는지: t일까지만 준 결과와 전체 결과의 t행이 같아야 한다."""
    from qgod import hyean, ichimoku
    p = data.load_synthetic(effect=0.0, n_days=700, seed=3)
    t = 500
    I_full, I_cut = ichimoku.compute(p), ichimoku.compute(p.upto(t + 1))
    S_full, S_cut = hyean.stages(p, I_full), hyean.stages(p.upto(t + 1), I_cut)
    for k in ("c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "wk_above"):
        assert (I_full[k].iloc[t].to_numpy() == I_cut[k].iloc[t].to_numpy()).all(), k
    for k in S_full:
        assert (S_full[k].iloc[t].to_numpy() == S_cut[k].iloc[t].to_numpy()).all(), k


def test_nxt_parse():
    from qgod import nxt
    js = {"datas": [
        {"itemCode": "A", "closePriceRaw": "10000", "overMarketPriceInfo": {"overPrice": "9,600", "localTradedAt": "2026-12-14T19:59:00"}},
        {"itemCode": "B", "closePriceRaw": "10000", "overMarketPriceInfo": {"overPrice": "10,600", "localTradedAt": "2026-12-14T19:59:00"}},
        {"itemCode": "C", "closePriceRaw": "10000", "overMarketPriceInfo": {"overPrice": "9,000", "localTradedAt": "2026-12-11T19:59:00"}},
        {"itemCode": "D", "closePriceRaw": "10000"}]}
    r = nxt.parse(js, "2026-12-14")
    assert r["A"]["warn"] == "down" and abs(r["A"]["chg"] + 0.04) < 1e-9
    assert r["B"]["warn"] == "hot" and "C" not in r and "D" not in r
    v = nxt.venues(js)
    assert v["A"] and v["C"] and not v["D"]


def test_track_entry_is_next_open(tmp_path):
    """추적 채점은 판정일 다음 날 시가에 진입해야 한다 (판정 당일 종가 사용 금지)."""
    import qgod.hyean_track as T
    from qgod import pipeline
    p, *_ , lab, feats = pipeline.build(None)
    d, j = str(p.dates[-10].date()), 0
    o = T._outcome(p, 0.0, d, p.codes[j])
    assert abs(o["entry"] - float(p["open"][p.T - 9, j])) < 1e-6
    assert abs(o["ret"][1] - (float(p["close"][p.T - 9, j]) / o["entry"] - 1)) < 1e-6
    assert T._outcome(p, 0.0, str(p.dates[-1].date()), p.codes[j]) is None


def test_ichimoku_and_lead_features_present():
    """일목·혜안·선행 신호 유전자가 조용히 빠지면 안 된다 (pandas 버전 차이로 한 번 빠졌던 적 있음)."""
    from qgod import features, pipeline
    p, *_ = pipeline.build(None)
    fx = features.compute(p)
    for k in ("ichi_score", "ichi_cloud", "hyean", "absorb", "defend"):
        assert k in fx and np.isfinite(fx[k]).mean() > 0.3, k


def test_mining_pit_universe_masks(tmp_path, monkeypatch):
    """그 당시 유니버스 탐색: 적격은 유니버스 안만, 지금 종목만 있는 자료(수급·공매도)는 빠져야 한다."""
    import sys
    import pandas as pd
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import mine_conditions as MC
    from qgod.data import load_synthetic, save_panel_npz
    p = load_synthetic(n_stocks=60, n_days=500, seed=1)
    p.dates = pd.bdate_range("2018-01-02", periods=p.T)
    in_uni = np.zeros((p.T, p.N), bool)
    in_uni[150:, :15] = True                       # 실제처럼: 앞쪽은 유니버스 없음, 하루 대상은 전체의 일부
    in_uni[300:, 10:] = ~in_uni[300:, 10:] & (np.arange(p.N)[10:] < 25)
    d = tmp_path / "data" / "mine_pit"
    d.mkdir(parents=True)
    save_panel_npz(p, d / "panel.npz")
    np.savez_compressed(d / "universe.npz", in_uni=in_uni, cur_mask=np.ones(p.N, bool))
    monkeypatch.setattr(MC, "ROOT", tmp_path)
    monkeypatch.setattr(MC, "UNI", "pit")
    p2, F, R, labels, lab, elig, feats, nets = MC.context()
    assert not (elig & ~in_uni).any()
    assert not any(k.startswith(("frgn_", "flow_", "short_")) for k in F)
    assert len(feats) >= 10                        # 커버리지 문턱 때문에 특징이 다 빠지면 안 됨 (2026-12-15 실제로 발생)
    k = feats[0]
    assert not np.isfinite(R[k][~in_uni]).any()


def test_crash_track_forward(tmp_path, monkeypatch):
    """급락장 추적: 급락장 날만 기록, 다음 날 시가 진입·20일 채점, 상장폐지는 마지막 종가로 (빼지 않음)."""
    import qgod.crash_track as CT
    from qgod import pipeline
    p, F, R, labels, lab, feats = pipeline.build(None)
    monkeypatch.setattr(CT, "DIR", tmp_path / "ct")
    monkeypatch.setattr(CT, "REGISTERED", "1900-01-01")
    monkeypatch.setattr(CT.CFG, "docs_data", tmp_path)
    lb = labels.copy()
    lb[:] = "bull_calm"
    i = p.T - 30
    # 직접 스냅샷: 급락장 마지막 날 기준 신호
    lb2 = lb.copy(); lb2[-1] = "bear_vol"
    s = CT.picks_today(p, R, lb2, lab)
    assert s["picks"] and len(s["universe"]) > len(s["picks"])
    lb2[-1] = "bull_calm"
    assert CT.picks_today(p, R, lb2, lab)["picks"] == []
    s["asof"] = str(p.dates[i].date())
    CT.snapshot(s)
    j = p.codes.index(s["picks"][0]["code"])
    p["close"][i + 5:, j] = np.nan                     # 보유 중 상장폐지
    r = CT.evaluate(p)
    d = [x for x in r["days"] if x["asof"] == s["asof"]][0]
    assert d["done"] and np.isfinite(d["excess"])
    assert r["variants"]["상위 20"]["days"][0]["n"] == min(20, len(s["picks"]))
    ret, done, el = CT._ret(p, i, j)
    assert done and abs(ret - (p["close"][i + 4, j] / p["open"][i + 1, j] - 1)) < 1e-6


def test_regime_mask_excludes_outside_universe():
    """'그 당시' 유니버스 패널: 유니버스 밖 종목은 장세 지수에 섞이면 안 된다."""
    from qgod import regime
    from qgod.data import load_synthetic
    p = load_synthetic(n_stocks=40, n_days=400, seed=2)
    m = np.zeros((p.T, p.N), bool)
    m[:, :20] = True
    a = regime.market_index(p, m)
    p["close"][:, 20:] = p["close"][:, 20:] * np.linspace(1, 0.1, p.T)[:, None]   # 밖 종목만 폭락
    b = regime.market_index(p, m)
    assert np.allclose(a.to_numpy(), b.to_numpy())
    assert not np.allclose(regime.market_index(p).to_numpy(), a.to_numpy())
