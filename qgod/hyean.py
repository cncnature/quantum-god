"""혜안(慧眼) — '곧 오를 타이밍' 종목을 4단계 깔때기로 좁히고, 같은 셋업의 과거 실측 성과를 함께 보여 준다.

  600종목 ─① 수급 매집─▶ ─② 에너지 응축─▶ ─③ 일목 구조─▶ ─④ 점화(오늘)─▶  최종 후보
                                                          └ ①②③ 만 충족 = '점화 대기' 관찰 목록

문턱값은 결과를 보고 고르지 않았다 (교과서·기존 검증 기준으로 사전 고정):
 ① 수급 매집 (자료 있는 항목 중 2개 이상, 수급 자료 없으면 d 만)
    a 외국인+기관 5일·20일 순매수 모두 플러스        (Grinblatt & Keloharju 2000)
    b 외국인 보유율 20일 증가                         (Choe·Kho·Stulz 1999; ai-trade-desk 통과)
    c 외국인 3일 이상 연속 순매수                      (ai-trade-desk streak_test t 3.66)
    d 조용한 매집: OBV 20일 상승 & 20일 수익 ±8% 이내 (Granville 1963)
 ② 에너지 응축: (볼린저 폭이 최근 120일 하위 25% 를 5일 안에 기록 또는 ATR10/ATR60 ≤ 0.8)
               그리고 종가가 60일 고점의 93% 이상 (고점 아래에서 눌려 있음)
 ③ 일목 구조: 일목 점수 ≥ 6 이고 구름 위
 ④ 점화: 종가 > 직전 20일 최고가, 거래량 ≥ 20일 평균 × 1.5, 종가가 당일 범위 상단 40% 안,
         당일 상승률 +2% ~ +15% (상한가 추격 제외)

실측(사건 연구): 셋업이 나온 날 다음 날 시가 매수 → 1·3·5·10·20일 뒤 종가 매도, 비용 차감,
같은 기간 투자 가능 전 종목 평균(비용 없음) 대비 초과수익. 같은 날 여러 종목은 하루 평균으로 묶어
날짜 단위 t 값을 계산 (같은 날 사건끼리 독립이 아니므로).
설계 기간(~2022) 과 확인 기간(2023~) 을 나눠 보고한다.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from . import ichimoku, stats
from .backtest import Lab
from .config import CFG
from .data import Panel

HOLDS = (1, 2, 3, 4, 5, 10, 20)
FC_DAYS = (1, 2, 3, 4, 5)          # 카드의 1~5일 예상
BASE = "아무 종목 (기준선)"
SPLIT = pd.Timestamp("2023-01-01")

# ETF·ETN·리츠·스팩은 '수급 매집 → 응축 → 점화' 구조가 성립하지 않는다 (채권 ETF 는 늘 '응축' 상태로 보임)
_FUND = re.compile(r"^(KODEX|TIGER|KBSTAR|RISE|ACE|SOL|HANARO|KOSEF|ARIRANG|PLUS|KIWOOM|1Q|TIMEFOLIO|WON|BNK|"
                   r"KoAct|TRUSTON|마이다스|파워|히어로즈|에셋플러스|UNICORN|VITA|DAISHIN343|FOCUS|TREX|마이티|"
                   r"신한|삼성|미래에셋|KB|NH|한투|하나|메리츠|대신|키움)\s.*(ETN|ETF|선물|채권|국채|통안|레버리지|인버스|액티브|TR|커버드콜|\(H\))"
                   r"|^(KODEX|TIGER|KBSTAR|RISE|ACE|SOL|HANARO|KOSEF|ARIRANG|PLUS|KIWOOM|1Q|TIMEFOLIO|WON|BNK|KoAct|TRUSTON)\b"
                   r"|ETN|스팩|리츠$|리츠\b|인프라$")


def stock_mask(p: Panel) -> np.ndarray:
    """보통 주식만 True (ETF·ETN·스팩·리츠 제외)."""
    return np.array([not _FUND.search(str(n or "")) for n in p.names], bool)


def stages(p: Panel, I: dict) -> dict[str, pd.DataFrame]:
    df = lambda k: pd.DataFrame(p[k], index=p.dates)
    c, h, l, v = df("close"), df("high"), df("low"), df("volume")
    r = c.pct_change(fill_method=None)
    # ① 수급 매집
    obv = (np.sign(r.fillna(0)) * v).cumsum()
    d = (obv > obv.shift(20)) & ((c / c.shift(20) - 1).abs() <= 0.08)
    votes, avail = d.astype(float), pd.DataFrame(1.0, index=c.index, columns=c.columns)
    if p.has("frgn_net") and p.has("inst_net"):
        fn, inn = df("frgn_net"), df("inst_net")
        tot = fn + inn
        a = (tot.rolling(5).sum() > 0) & (tot.rolling(20).sum() > 0)
        pos = (fn.to_numpy() > 0).astype(np.int16)
        stk = np.zeros_like(pos)
        for t in range(1, len(pos)):
            stk[t] = (stk[t - 1] + 1) * pos[t]
        cc = pd.DataFrame(stk >= 3, index=c.index, columns=c.columns)
        has = tot.notna()
        votes = votes + (a & has).astype(float) + (cc & has).astype(float)
        avail = avail + 2 * has.astype(float)
        if p.has("frgn_hold"):
            fh = df("frgn_hold")
            b = (fh - fh.shift(20)) > 0
            votes = votes + (b & fh.notna()).astype(float)
            avail = avail + fh.notna().astype(float)
    s1 = np.where(avail > 1, votes >= 2, d)
    s1 = pd.DataFrame(s1, index=c.index, columns=c.columns)
    # ② 에너지 응축
    ma, sd = c.rolling(20).mean(), c.rolling(20).std()
    bbw = (4 * sd / ma)
    low_bbw = bbw <= bbw.rolling(120, min_periods=60).quantile(0.25)
    squeeze = low_bbw.rolling(5, min_periods=1).max().astype(bool)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()]).groupby(level=0).max()
    contr = tr.rolling(10).mean() / tr.rolling(60).mean() <= 0.8
    near_high = c >= h.rolling(60, min_periods=40).max() * 0.93
    s2 = (squeeze | contr) & near_high
    # ③ 일목 구조
    s3 = (I["score"] >= 6) & I["c1"]
    # ④ 점화 (오늘)
    prev_hi = h.shift(1).rolling(20, min_periods=15).max()
    rng = (h - l).replace(0, np.nan)
    s4 = (c > prev_hi) & (v >= v.rolling(20).mean() * 1.5) & ((c - l) / rng >= 0.6) & (r >= 0.02) & (r <= 0.15)
    ret_ok = (r >= 0.02) & (r <= 0.15)
    return {"s1": s1.fillna(False).astype(bool), "s2": s2.fillna(False), "s3": s3.fillna(False), "s4": s4.fillna(False),
            # 점수용 세부 조건
            "_votes": votes.where(avail > 1, d.astype(float)), "_avail": avail.where(avail > 1, 1.0),
            "_tight": (squeeze | contr).fillna(False), "_nearhi": near_high.fillna(False),
            "_brk": (c > prev_hi).fillna(False), "_vol": (v >= v.rolling(20).mean() * 1.5).fillna(False),
            "_loc": ((c - l) / rng >= 0.6).fillna(False), "_ret": ret_ok.fillna(False)}


# ── 선행 신호: 조용한 흡수 (2026-12-15 사전 등록) ─────────────────────────────
# 근거: 정보거래자는 유동성 좋은 날 지정가로 매집해 가격 충격을 숨긴다 (Collin-Dufresne & Fos 2015 JF).
#       → 거래량은 늘었는데 가격은 거의 안 움직인 날이 반복되고, 시장이 빠지는 날에도 저가를 지킨다.
ABSORB_REGISTERED = "2026-12-15"


def absorption(p: Panel) -> dict[str, pd.DataFrame]:
    df = lambda k: pd.DataFrame(p[k], index=p.dates)
    c, l, v = df("close"), df("low"), df("volume")
    r = c.pct_change(fill_method=None)
    quiet = ((v >= v.rolling(20).mean() * 1.2) & (r.abs() <= 0.01)).astype(float)
    absorb = quiet.rolling(10).mean().where(r.notna())
    stk = stock_mask(p)
    mret = r.loc[:, stk].clip(-0.3, 0.3).mean(axis=1)
    down = (mret < 0).astype(float)
    hold = (l >= l.shift(1)).astype(float)
    n_down = down.rolling(10).sum()
    enough = pd.DataFrame(np.repeat((n_down.to_numpy() >= 3)[:, None], c.shape[1], 1), index=c.index, columns=c.columns)
    defend = (hold.mul(down, axis=0).rolling(10).sum()).div(n_down, axis=0).where(enough)
    return {"absorb": absorb, "defend": defend.where(r.notna())}


# ── 판정 점수 (100점) ───────────────────────────────────────────────────────────
# 배점은 결과를 보고 맞춘 값이 아니라 4단계 구조를 그대로 옮긴 설계값이다 (확률이 아님).
# 점수대별 과거 실측은 run() 의 score_studies 로 함께 보고한다.
PARTS = (("supply", "수급 매집", 25), ("tight", "에너지 응축", 20), ("ichi", "일목 구조", 30), ("fire", "점화", 25))
GRADES = ((85, "S", "매우 강함"), (70, "A", "강함"), (55, "B", "보통"), (40, "C", "약함"), (0, "D", "미흡"))


def _f(x):
    try:
        x = float(x)
        return round(x, 3) if np.isfinite(x) else None
    except Exception:
        return None


def grade_of(total: float) -> tuple[str, str]:
    for lo, g, w in GRADES:
        if total >= lo:
            return g, w
    return "D", "미흡"


def score_panel(S: dict, I: dict) -> dict[str, pd.DataFrame]:
    f = lambda x: x.astype(float)
    supply = 25 * (S["_votes"] / S["_avail"]).clip(0, 1)
    tight = 10 * f(S["_tight"]) + 10 * f(S["_nearhi"])
    ichi = 25 * (I["score"].fillna(0) / 9) + 5 * f(I["wk_above"])
    fire = 10 * f(S["_brk"]) + 7 * f(S["_vol"]) + 4 * f(S["_loc"]) + 4 * f(S["_ret"])
    rsi = I["rsi"]
    minus = -(5 * f(rsi >= 75) + 5 * f(rsi >= 85))                       # 단기 과열
    mkt = I["mkt_above"]
    minus = minus - 5 * f(~mkt.astype(bool))                              # 시장 자체가 구름 아래
    total = (supply + tight + ichi + fire + minus).clip(0, 100)
    return {"supply": supply, "tight": tight, "ichi": ichi, "fire": fire, "minus": minus, "total": total}


def card_points(P: dict, I: dict, t: int, j: int, market_above: bool, mk: str = "") -> dict:
    parts = [{"k": k, "name": nm, "got": round(float(P[k].iloc[t, j]), 1), "max": mx} for k, nm, mx in PARTS]
    minus = []
    rsi = float(I["rsi"].iloc[t, j])
    if rsi >= 85:
        minus.append({"why": f"RSI {rsi:.0f} 극단 과열", "pts": -10})
    elif rsi >= 75:
        minus.append({"why": f"RSI {rsi:.0f} 단기 과열", "pts": -5})
    if not market_above:
        nm = {"KOSPI": "코스피", "KOSDAQ": "코스닥"}.get(mk, "시장")
        minus.append({"why": f"{nm} 지수가 구름 아래", "pts": -5})
    return finish_points({"parts": parts, "minus": minus})


def forecast(base: dict | None, sig_d: float, hd: int = 5) -> dict | None:
    """5일 예상 수익: 가운데 = 과거 같은 점수대의 중앙값(비용 뺀), 폭 = 이 종목 최근 60일 변동성 × √5 (±1σ ≈ 68%).
    방향을 맞히는 모델이 아니라 '과거 분포 + 이 종목의 흔들림'으로 그린 범위다."""
    if not base or not base.get("dist") or not np.isfinite(sig_d) or sig_d <= 0:
        return None
    d = base["dist"]
    s5 = sig_d * np.sqrt(hd)
    return {"h": hd, "center": round(d["q50"], 4), "mean": round(d["mean"], 4), "lo": round(d["q50"] - s5, 4),
            "hi": round(d["q50"] + s5, 4), "sigma": round(float(s5), 4), "p_pos": d["p_pos"], "p_up5": d["p_up5"],
            "p_dn5": d["p_dn5"], "band_q25": round(d["q25"], 4), "band_q75": round(d["q75"], 4), "n": base["n_events"]}


def finish_points(pt: dict) -> dict:
    total = sum(p["got"] for p in pt["parts"]) + sum(m["pts"] for m in pt["minus"])
    pt["total"] = int(round(max(0, min(100, total))))
    pt["grade"], pt["word"] = grade_of(pt["total"])
    return pt


def event_study(lab: Lab, mask: np.ndarray, label: str, E: np.ndarray | None = None) -> dict:
    E = lab.elig if E is None else E
    """mask (T,N) 사건 → 보유기간별 초과수익 통계 (날짜 평균 기준)."""
    out = {"label": label, "events": int(mask.sum()), "days": int(mask.any(axis=1).sum()), "by_hold": {}}
    dates = lab.p.dates
    for hd in HOLDS:
        lab.ensure_hold(hd)
        R = lab.R[hd] - lab.drag
        B = np.where(E, lab.R[hd], np.nan)
        with np.errstate(all="ignore"):
            bench = np.nanmean(np.where(np.isfinite(B), B, np.nan), axis=1)
        ok = mask & E & np.isfinite(R)
        if ok.sum() < 5:
            out["by_hold"][hd] = None
            continue
        ex = R - bench[:, None]
        rows = np.flatnonzero(ok.any(axis=1))
        daily = np.array([np.nanmean(ex[t][ok[t]]) for t in rows])
        win = float((ex[ok] > 0).mean())
        # 겹치는 보유기간 → Newey-West 로 자기상관 보정
        t_all = stats.tstat_nw(daily, hd) if len(daily) >= 10 and label != BASE else None
        per = {}
        for nm, sel in (("설계", dates[rows] < SPLIT), ("확인", dates[rows] >= SPLIT)):
            dd = daily[sel]
            per[nm] = {"n_days": int(sel.sum()), "mean": float(dd.mean()) if len(dd) else None,
                       "t": round(stats.tstat_nw(dd, hd), 2) if len(dd) >= 10 else None}
        net = R[ok]                                                        # 비용 뺀 실제 수익률 (사건 단위)
        qs = np.percentile(net, [10, 25, 50, 75, 90])
        dist = {"q10": float(qs[0]), "q25": float(qs[1]), "q50": float(qs[2]), "q75": float(qs[3]), "q90": float(qs[4]),
                "mean": float(np.mean([np.nanmean(R[t][ok[t]]) for t in rows])),
                "p_pos": round(float((net > 0).mean()), 3), "p_up5": round(float((net >= 0.05).mean()), 3),
                "p_dn5": round(float((net <= -0.05).mean()), 3)}
        out["by_hold"][hd] = {"mean": float(daily.mean()), "median": float(np.median(ex[ok])), "win": round(win, 3), "dist": dist,
                              "t": round(t_all, 2) if t_all is not None else None, "n_events": int(ok.sum()), "n_days": int(len(rows)), "split": per}
    return out


def run(p: Panel, lab: Lab, names_veto: dict | None = None, n_cards: int = 12) -> dict:
    I = ichimoku.compute(p)
    S = stages(p, I)
    P = score_panel(S, I)
    s1, s2, s3, s4 = (S[k].to_numpy() for k in ("s1", "s2", "s3", "s4"))
    stk = stock_mask(p)
    elig = lab.elig & stk[None, :]
    L1 = s1 & elig
    L2 = L1 & s2
    L3 = L2 & s3
    L4 = L3 & s4
    blog = (I["c1"] & I["c2"] & I["c3"] & I["c4"]).to_numpy() & elig        # 블로그 체크리스트 4개
    ichi_strong = (I["score"].to_numpy() >= 8) & I["wk_above"].to_numpy() & elig
    studies = [event_study(lab, elig, BASE, elig),
               event_study(lab, L1, "① 수급 매집", elig),
               event_study(lab, L2, "①+② 에너지 응축", elig),
               event_study(lab, L3, "①+②+③ 일목 구조 (점화 대기)", elig),
               event_study(lab, L4, "①+②+③+④ 점화 = 최종 후보", elig),
               event_study(lab, s4 & elig, "④ 점화 단독", elig),
               event_study(lab, blog, "블로그 체크리스트 4개 충족", elig),
               event_study(lab, ichi_strong, "일목 강한 상승 (8점↑·주봉 구름 위)", elig)]
    try:                                                    # 선행 신호 (사전 등록 2026-12-15) — 12년 실측 + 이후 추적
        A = absorption(p)
        ab, dfd = A["absorb"].to_numpy(), A["defend"].to_numpy()
        studies += [event_study(lab, (ab >= 0.3) & elig, "선행: 조용한 흡수 (10일 중 3일↑)", elig),
                    event_study(lab, (dfd >= 0.7) & elig, "선행: 하락장 저가 방어 (70%↑)", elig),
                    event_study(lab, (ab >= 0.3) & (dfd >= 0.7) & elig, "선행: 흡수 + 저가 방어", elig)]
    except Exception as e:
        print("선행 신호 실패:", type(e).__name__, e)
        A = None
    if p.has("short_bal_pct"):                              # 공매도 잔고 감소 (사전 등록 2026-12-15, T+2 → 2일 늦춤)
        sb = pd.DataFrame(p["short_bal_pct"], index=p.dates).shift(2)
        dch = (sb - sb.shift(20)).to_numpy()
        studies += [event_study(lab, (dch <= -0.3) & elig, "선행: 공매도 잔고 20일 급감 (−0.3%p↓)", elig),
                    event_study(lab, (dch >= 0.3) & elig, "선행: 공매도 잔고 20일 급증 (+0.3%p↑)", elig)]
    tot = P["total"].to_numpy()
    BINS = [(85, 101), (70, 85), (55, 70), (40, 55), (0, 40)]
    score_studies = []
    for lo, hi in BINS:
        g, w = grade_of(lo)
        st = event_study(lab, (tot >= lo) & (tot < hi) & elig, f"{g} {w} ({lo}~{min(hi - 1, 100)}점)", elig)
        st.update({"lo": lo, "hi": hi, "grade": g})
        score_studies.append(st)
    t = p.T - 1
    veto = names_veto or {}
    # 오늘 판정용 투자 가능 종목 (내일 시가는 아직 없으므로 lab.elig 대신 유동성·가격만)
    et = (lab._val20[t] >= CFG.min_value_krw) & np.isfinite(p["close"][t]) if lab.elig.mean() > 0.06 else np.isfinite(p["close"][t])
    et = et & stk
    T1 = s1[t] & et
    T2, T3 = T1 & s2[t], T1 & s2[t] & s3[t]
    T4 = T3 & s4[t]
    L3, L4 = L3.copy(), L4.copy()
    L3[t], L4[t] = T3, T4
    funnel = {"universe": int(et.sum()), "s1": int(T1.sum()), "s2": int(T2.sum()), "s3": int(T3.sum()), "s4": int(T4.sum())}
    score_t = I["score"].iloc[t]
    tot_t = P["total"].iloc[t]
    pick_rank = lambda js: sorted(js, key=lambda j: (-float(tot_t.iloc[j]), -float(p["value"][t, j])))
    mkt_row = I["mkt_above"].iloc[t].to_numpy()

    def bin_study(v, hd=5):
        for st in score_studies:
            if st["lo"] <= v < st["hi"]:
                return st["by_hold"].get(hd)
        return None
    finals = pick_rank([j for j in np.flatnonzero(L4[t]) if p.codes[j] not in veto])
    watch = pick_rank([j for j in np.flatnonzero(L3[t] & ~L4[t]) if p.codes[j] not in veto])
    st_final = studies[4]["by_hold"].get(5) or studies[3]["by_hold"].get(5)
    st_watch = studies[3]["by_hold"].get(5)

    def card(j, kind):
        chk = {k: bool(I[k].iloc[t, j]) for k, _ in ichimoku.CHECKS}
        sc = float(score_t.iloc[j]) if np.isfinite(score_t.iloc[j]) else None
        stg = {k: bool(S[k].iloc[t, j]) for k in ("s1", "s2", "s3", "s4")}
        return {"code": p.codes[j], "name": p.names[j], "kind": kind, "score": sc,
                "grade": ichimoku.grade(sc if sc is not None else float("nan"), chk["c1"], chk["c2"], bool(I["wk_above"].iloc[t, j])),
                "checks": chk, "wk_above": bool(I["wk_above"].iloc[t, j]), "stages": stg,
                "close": float(p["close"][t, j]), "chg": float(p["close"][t, j] / p["close"][t - 1, j] - 1),
                "value_eok": round(float(p["value"][t, j]) / 1e8, 1),
                "rsi": round(float(I["rsi"].iloc[t, j]), 1), "adx": round(float(I["adx"].iloc[t, j]), 1),
                "base": st_final if kind == "final" else st_watch,
                "pts": card_points(P, I, t, j, bool(mkt_row[j]), p.market[j]),
                "absorb": _f(A["absorb"].iloc[t, j]) if A else None,
                "defend": _f(A["defend"].iloc[t, j]) if A else None,
                "chart": ichimoku.chart_payload(p, I, j)}

    cards = [card(j, "final") for j in finals[:n_cards]] + [card(j, "watch") for j in watch[:max(0, n_cards - len(finals))]]
    # 셋업 완성 종목이 적은 날: 4단계 중 2개 이상 + 구름 위인 '근접' 종목으로 채운다 (과거 실측 비교 대상은 아님)
    n_near = 0
    if len(cards) < 6:
        taken = {c["code"] for c in cards}
        cnt = sum(S[k].iloc[t].to_numpy().astype(int) for k in ("s1", "s2", "s3", "s4"))
        near = [j for j in np.flatnonzero(et & (cnt >= 2) & I["c1"].iloc[t].to_numpy())
                if p.codes[j] not in veto and p.codes[j] not in taken]
        near = pick_rank(near)[:6 - len(cards)]
        n_near = len(near)
        for j in near:
            cc = card(j, "near"); cc["base"] = None; cards.append(cc)
    lr = np.log(p["close"][-61:] / p["close"][-62:-1])                   # 최근 60일 일간 변동성
    with np.errstate(all="ignore"):
        sig = np.nanstd(lr, axis=0)
    idx = {cd: j for j, cd in enumerate(p.codes)}
    for c in cards:
        c["pts"]["base"] = bin_study(c["pts"]["total"])
        sg = float(sig[idx[c["code"]]])
        c["forecast"] = forecast(c["pts"]["base"], sg)
        c["forecasts"] = {hd: forecast(bin_study(c["pts"]["total"], hd), sg, hd) for hd in FC_DAYS}
    grades = pd.Series([ichimoku.grade(float(score_t.iloc[j]), bool(I["c1"].iloc[t, j]), bool(I["c2"].iloc[t, j]),
                                       bool(I["wk_above"].iloc[t, j])) for j in range(p.N) if et[j]]).value_counts()
    mi = {k: bool(v.iloc[t]) for k, v in (I.get("mkt_index_above") or {}).items()}
    return {"asof": str(p.dates[t].date()), "market_above_cloud": all(mi.values()) if mi else bool(mkt_row.mean() >= 0.5),
            "market_clouds": mi,
            "funnel": funnel, "n_final": len(finals), "n_watch": len(watch), "n_near": n_near, "cards": cards,
            "grades": grades.to_dict(), "studies": studies, "score_studies": score_studies,
            "score_parts": [{"k": k, "name": nm, "max": mx} for k, nm, mx in PARTS], "checks": ichimoku.CHECKS,
            "flow_from": str(p.dates[int(np.argmax(np.isfinite(p["frgn_net"]).any(axis=1)))].date()) if p.has("frgn_net") else None}
