"""특징(유전자 후보) 라이브러리.

규칙: t 행의 값은 t일 장 마감까지 공개된 정보만 쓴다. 매매는 t+1 시가에 들어가므로 미래 정보 누수가 없다.
모든 특징은 '클수록 매수'라는 가설로 정의하지만, 부호(±)는 진화가 정한다 — 가설을 강요하지 않는다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import Panel

# 이름 → (설명, 근거 문헌)
CATALOG: dict[str, tuple[str, str]] = {
    "mom_12_1":   ("250~21일 전 수익률", "Jegadeesh & Titman (1993) JF 48(1)"),
    "mom_3_1":    ("60~5일 전 수익률", "Jegadeesh & Titman (1993)"),
    "rev_5":      ("최근 5일 수익률의 음수 (단기 반전)", "Lehmann (1990) QJE; Jegadeesh (1990) JF"),
    "low_vol":    ("20일 변동성의 음수", "Ang, Hodrick, Xing & Zhang (2006) JF; Frazzini & Pedersen (2014) JFE"),
    "anti_max":   ("20일 중 최대 일간 수익의 음수 (복권주 회피)", "Bali, Cakici & Whitelaw (2011) JFE"),
    "pos_52w":    ("52주 범위 내 위치", "George & Hwang (2004) JF"),
    "trend":      ("20일선/60일선 − 1", "Brock, Lakonishok & LeBaron (1992) JF"),
    "vol_surge":  ("거래량 / 20일 평균", "Gervais, Kaniel & Mingelgrin (2001) JF"),
    "illiq":      ("Amihud 비유동성 (|수익|/거래대금, 20일)", "Amihud (2002) JFM"),
    "vcp":        ("52주 고점권 × ATR(10)/ATR(50) 수축", "Minervini (2013) — ai-trade-desk 검증에선 탈락"),
    "range_comp": ("20일 고저폭/종가의 음수 (변동성 수축)", "Bollinger 수축 계열"),
    "close_loc":  ("5일 평균 종가 위치 (고가 근처 마감 = 매집)", "Williams %R 계열"),
    "obv_slope":  ("OBV 20일 변화 / 거래량 합", "Granville (1963)"),
    "dist_ma20":  ("종가/20일선 − 1", "—"),
    "gap":        ("오늘 시가 갭 (시가/전일종가 − 1)", "—"),
    "frgn_hold":  ("외국인 보유율 수준", "Choe, Kho & Stulz (1999) JFE — ai-trade-desk 검증 통과(확인 t 2.16)"),
    "frgn_chg":   ("외국인 보유율 20일 변화", "Choe, Kho & Stulz (1999)"),
    "flow_5d":    ("외국인+기관 5일 순매수 / 20일 평균거래량", "Grinblatt & Keloharju (2000) JFE"),
    "frgn_streak": ("외국인 연속 순매수 일수", "ai-trade-desk streak_test: 5일·1일 보유 t 3.66"),
    "ichi_score": ("일목 판정 점수 (9개 체크 합)", "Hosoda(1969) 일목균형표 + 블로그 체크리스트; Deng et al. (2021) IJFE"),
    "ichi_cloud": ("구름 상단 대비 종가 거리", "일목균형표 구름대"),
    "ichi_tk": ("전환선/기준선 − 1", "일목균형표 전환·기준선"),
    "ichi_future": ("앞쪽 구름 선행1/선행2 − 1 (양운 정도)", "일목균형표 선행스팬"),
    "ichi_week": ("주봉 구름 위 여부", "다중 시간대 확인"),
    "hyean": ("혜안 깔때기 통과 단계 수 (수급·응축·일목·점화)", "본 시스템 혜안 엔진"),
    "short_bal": ("공매도 잔고 비중 (상장주식 대비 %)", "Rapach, Ringgenberg & Zhou (2016) JFE — 공매도는 정보거래자; KRX T+2 공시라 2일 늦춰 사용"),
    "short_bal_chg": ("공매도 잔고 비중 20일 변화 (%p)", "공매도 세력 이탈 = 잔고 감소 (2026-12-15 등록)"),
    "short_vol5": ("공매도 거래 비중 5일 평균", "한국 일간 공매도 거래량 비율의 수익률 예측력 (KAIST 2021 석사논문)"),
    "absorb": ("최근 10일 중 '거래량 1.2배↑ + 등락 ±1% 이내' 흡수일 비율", "Collin-Dufresne & Fos (2015) JF — 정보거래자는 유동성 좋은 날 지정가로 조용히 매집"),
    "defend": ("최근 10일 시장 하락일 중 전일 저가를 지킨 비율", "매집 구간 하방 방어 (2026-12-15 사전 등록)"),
    # 외부 연동(실시간만 존재 — '전방 전용 유전자', forward.py 에서 표본을 쌓은 뒤 법정에 오른다)
    "ext_atd":     ("AI Trade Desk 오늘 후보 여부", "cncnature/ai-trade-desk"),
    "ext_filter8": ("단타의 신 8중 필터 점수", "신 시리즈 :5000"),
    "ext_ignition": ("점화 레이더 IGNITION 점수", "신 시리즈 :5001"),
    "ext_scout":   ("차트 스카우트 점수", "신 시리즈 :5003"),
    "ext_export":  ("관련 품목 수출 YoY>20% & 3개월 연속 증가", "kr-dividend-calendar backtest_exports: 3개월 AR +3.46%, t 5.25"),
    "ext_divrun":  ("배당락 3~15거래일 전 (배당월 프리미엄)", "Hartzmark & Solomon (2013) JFE"),
    "ext_insider": ("최대주주·임원 장내매수 공시 후 20일", "kr-dividend-calendar: 5억 이상 20일 AR +4.1%"),
    "ext_buyback": ("자사주 취득 결정(발행주식 1%↑) 후 20일", "kr-dividend-calendar: 20일 AR +2.15%"),
    "ext_godshand": ("단타의 신 '신의 손' 종합 점수", "신 시리즈 godshand_log.db"),
    "ext_ofi": ("장중 주문흐름 불균형(OFI) 일평균", "Cont, Kukanov & Stoikov (2014) J. Financial Econometrics"),
    "ext_strength": ("장중 체결강도 일평균", "단타의 신 micro_features.db"),
}
FORWARD_ONLY = [k for k in CATALOG if k.startswith("ext_")]

# 화면·알림용 쉬운 이름 (전문용어 대신)
KO: dict[str, str] = {
    "mom_12_1": "1년 상승세", "mom_3_1": "3개월 상승세", "rev_5": "최근 5일 하락폭", "low_vol": "주가 안정성",
    "anti_max": "급등일 없음", "pos_52w": "52주 고점 근접도", "trend": "이동평균 정배열", "vol_surge": "거래량 급증",
    "illiq": "거래 한산함", "vcp": "변동폭 수축", "range_comp": "가격폭 좁아짐", "close_loc": "고가 근처 마감",
    "obv_slope": "거래량 실린 상승", "dist_ma20": "20일선 위 거리", "gap": "시가 갭 상승", "frgn_hold": "외국인 보유율",
    "frgn_chg": "외국인 보유율 증가", "flow_5d": "외국인·기관 순매수", "frgn_streak": "외국인 연속 순매수",
    "ext_atd": "AI 트레이드 데스크 추천", "ext_filter8": "8중 필터 점수", "ext_ignition": "점화 레이더 점수",
    "ext_scout": "차트 스카우트 점수", "ext_export": "수출 호조 업종", "ext_divrun": "배당락 직전",
    "ext_insider": "임원·대주주 매수 공시", "ext_buyback": "자사주 매입 공시",
    "ichi_score": "일목 판정 점수", "ichi_cloud": "구름 위 거리", "ichi_tk": "전환선 우위", "ichi_future": "앞쪽 양운",
    "ichi_week": "주봉 구름 위", "hyean": "혜안 단계 수", "absorb": "조용한 흡수일", "defend": "하락장 저가 방어",
    "short_bal": "공매도 잔고 비중", "short_bal_chg": "공매도 잔고 증가", "short_vol5": "공매도 거래 비중",
    "ext_godshand": "신의 손 점수", "ext_ofi": "장중 주문흐름", "ext_strength": "장중 체결강도",
}


def _df(a, p: Panel):
    return pd.DataFrame(a, index=p.dates)


def compute(p: Panel) -> dict[str, np.ndarray]:
    c, o, h, l, v = (_df(p[k], p) for k in ("close", "open", "high", "low", "volume"))
    val = _df(p["value"], p)
    r = c.pct_change(fill_method=None)
    out: dict[str, pd.DataFrame] = {}
    out["mom_12_1"] = c.shift(21) / c.shift(250) - 1
    out["mom_3_1"] = c.shift(5) / c.shift(60) - 1
    out["rev_5"] = -(c / c.shift(5) - 1)
    out["low_vol"] = -r.rolling(20, min_periods=15).std()
    out["anti_max"] = -r.rolling(20, min_periods=15).max()
    hi52, lo52 = h.rolling(250, min_periods=120).max(), l.rolling(250, min_periods=120).min()
    out["pos_52w"] = (c - lo52) / (hi52 - lo52).replace(0, np.nan)
    out["trend"] = c.rolling(20).mean() / c.rolling(60).mean() - 1
    out["vol_surge"] = v / v.rolling(20, min_periods=15).mean()
    out["illiq"] = (r.abs() / val.replace(0, np.nan)).rolling(20, min_periods=15).mean() * 1e9
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()]).groupby(level=0).max()
    atr10, atr50 = tr.rolling(10).mean(), tr.rolling(50).mean()
    out["vcp"] = (out["pos_52w"] > 0.75).astype(float) * (1 - atr10 / atr50)
    out["range_comp"] = -(h.rolling(20).max() - l.rolling(20).min()) / c
    out["close_loc"] = ((c - l) / (h - l).replace(0, np.nan)).rolling(5).mean()
    obv = (np.sign(r.fillna(0)) * v).cumsum()
    out["obv_slope"] = (obv - obv.shift(20)) / v.rolling(20).sum()
    out["dist_ma20"] = c / c.rolling(20).mean() - 1
    out["gap"] = o / c.shift() - 1
    if p.has("frgn_hold"):
        fh = _df(p["frgn_hold"], p)
        out["frgn_hold"] = fh
        out["frgn_chg"] = fh - fh.shift(20)
    if p.has("frgn_net") and p.has("inst_net"):
        fn, inn = _df(p["frgn_net"], p), _df(p["inst_net"], p)
        out["flow_5d"] = (fn + inn).rolling(5).sum() / v.rolling(20).mean()
        pos = (fn.to_numpy() > 0).astype(np.float32)
        stk = np.zeros_like(pos)
        for t in range(1, len(pos)):
            stk[t] = (stk[t - 1] + 1) * pos[t]
        out["frgn_streak"] = pd.DataFrame(stk, index=p.dates).where(fn.notna())
    if p.has("short_bal_pct"):              # 공매도 (KRX T+2 공시 → 2일 늦춰 미래 정보 차단)
        sb = pd.DataFrame(p["short_bal_pct"], index=p.dates).shift(2)
        out["short_bal"] = sb
        out["short_bal_chg"] = sb - sb.shift(20)
    if p.has("short_vol_pct"):
        out["short_vol5"] = pd.DataFrame(p["short_vol_pct"], index=p.dates).shift(2).rolling(5).mean()
    try:                                    # 일목·혜안 기준 (진화 후보)
        from . import hyean, ichimoku
        I = ichimoku.compute(p)
        out["ichi_score"] = I["score"]
        out["ichi_cloud"] = I["dist"]
        out["ichi_tk"] = I["tenkan"] / I["kijun"] - 1
        out["ichi_future"] = I["a_raw"] / I["b_raw"] - 1
        out["ichi_week"] = I["wk_above"].astype(float).where(I["score"].notna())
        S = hyean.stages(p, I)
        out["hyean"] = sum(S[k].astype(float) for k in ("s1", "s2", "s3", "s4")).where(I["score"].notna())
        try:                                # 선행 신호는 따로 — 실패해도 일목 유전자는 살린다
            A = hyean.absorption(p)
            out["absorb"], out["defend"] = A["absorb"], A["defend"]
        except Exception as e:
            print("  선행 신호 특징 실패:", type(e).__name__, e)
    except Exception as e:                  # 일목 계산 실패해도 나머지는 돌아가야 한다
        print("  일목 특징 실패:", type(e).__name__, e)
    res = {}
    for k, d in out.items():
        a = np.array(d.to_numpy(dtype=np.float32), copy=True)
        a[~np.isfinite(a)] = np.nan
        res[k] = a
    return res


def xrank(a: np.ndarray) -> np.ndarray:
    """날짜별 횡단면 백분위(0~1). NaN 은 NaN 유지."""
    df = pd.DataFrame(a)
    return df.rank(axis=1, pct=True).to_numpy(dtype=np.float32)


def rank_all(feats: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    return {k: xrank(v) for k, v in feats.items()}
