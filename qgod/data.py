"""시장 데이터 → Panel (날짜 × 종목 2차원 배열 묶음).

소스
- naver     : 네이버 일봉(fchart) + ai-trade-desk 서버 PC가 올리는 수급 파일(flow.csv.gz)
- synthetic : 정답을 아는 가상 시장 (진화 엔진이 '심어 둔 신호만' 찾는지 시험)

모든 배열은 float32, 모양 (T, N). 값은 '그날 장 마감까지 알 수 있는 정보'만 담는다.
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import CFG

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) quantum-god/1.0"}
FLOW_URL = "https://raw.githubusercontent.com/cncnature/ai-trade-desk/main/data/flow/flow.csv.gz"


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    codes: list[str]
    names: list[str]
    market: list[str]
    f: dict[str, np.ndarray] = field(default_factory=dict)   # open high low close volume value frgn_hold ...

    @property
    def T(self):
        return len(self.dates)

    @property
    def N(self):
        return len(self.codes)

    def __getitem__(self, k):
        return self.f[k]

    def has(self, k):
        return k in self.f and np.isfinite(self.f[k]).mean() > 0.2

    def upto(self, t: int) -> "Panel":
        """t 행까지만 (워크포워드 재생용)."""
        return Panel(self.dates[:t], self.codes, self.names, self.market, {k: v[:t] for k, v in self.f.items()})

    def tail(self, n: int) -> "Panel":
        return Panel(self.dates[-n:], self.codes, self.names, self.market, {k: v[-n:] for k, v in self.f.items()})


def _to_panel(frames: dict[str, pd.DataFrame], meta: dict[str, tuple[str, str]]) -> Panel:
    codes = sorted(frames)
    idx = sorted(set().union(*[set(df.index) for df in frames.values()]))
    dates = pd.DatetimeIndex(idx)
    cols = set().union(*[set(df.columns) for df in frames.values()])
    f = {}
    for c in cols:
        m = pd.DataFrame({code: frames[code][c] if c in frames[code] else np.nan for code in codes}, index=dates)
        f[c] = m.to_numpy(dtype=np.float32)
    if "value" not in f and "close" in f:
        f["value"] = f["close"] * f["volume"]
    return Panel(dates, codes, [meta[c][0] for c in codes], [meta[c][1] for c in codes], f)


# ─────────────────────────────────────────────────────────────
# 네이버 + 서버 PC 수급
# ─────────────────────────────────────────────────────────────
class NaverSource:
    def __init__(self, pause=0.12):
        import requests
        self.s = requests.Session()
        self.s.headers.update(UA)
        self.pause = pause

    def _get(self, url, params=None, enc=None):
        for i in range(3):
            try:
                r = self.s.get(url, params=params, timeout=15)
                r.raise_for_status()
                if enc:
                    r.encoding = enc
                time.sleep(self.pause)
                return r.text
            except Exception:
                if i == 2:
                    raise
                time.sleep(1.5 * (i + 1))

    def universe(self, top_n):
        """시총 상위 종목. 모바일 API → PC 페이지 → ai-trade-desk 가 저장한 목록 순으로 시도 (해외 서버에서 막히는 경우 대비)."""
        for fn in (self._universe_mobile, self._universe_pc, self._universe_atd):
            try:
                out = fn(top_n)
                print(f"  종목 목록: {fn.__name__} → {len(out)}종목", flush=True)
                if len(out) >= min(top_n, 20):
                    return out
            except Exception as e:
                print(f"  종목 목록: {fn.__name__} 실패 {type(e).__name__}: {str(e)[:120]}", flush=True)
        raise RuntimeError("종목 목록을 어느 경로로도 받지 못했습니다 (네이버 차단 또는 네트워크 문제)")

    def _universe_mobile(self, top_n):
        out = []
        for mkt in ("KOSPI", "KOSDAQ"):
            got, page = [], 1
            while len(got) < top_n and page <= 10:
                j = json.loads(self._get(f"https://m.stock.naver.com/api/stocks/marketValue/{mkt}",
                                         {"page": page, "pageSize": 100}))
                rows = j.get("stocks", [])
                if not rows:
                    break
                for r in rows:
                    code, name = r.get("itemCode", ""), r.get("stockName", "")
                    if re.fullmatch(r"\d{6}", code) and "스팩" not in name and "ETN" not in name:
                        got.append((code, name, mkt))
                page += 1
            out += got[:top_n]
        return out

    def _universe_pc(self, top_n):
        out = []
        for mkt, sosok in (("KOSPI", 0), ("KOSDAQ", 1)):
            got, page = [], 1
            while len(got) < top_n and page <= 40:
                html = self._get("https://finance.naver.com/sise/sise_market_sum.naver",
                                 {"sosok": sosok, "page": page}, enc="euc-kr")
                rows = re.findall(r'/item/main\.naver\?code=(\d{6})"[^>]*class="tltle"[^>]*>([^<]+)</a>', html)
                if not rows:
                    break
                got += [(c, n.strip(), mkt) for c, n in rows if "스팩" not in n and "ETN" not in n]
                page += 1
            out += got[:top_n]
        return out

    def _universe_atd(self, top_n):
        js = json.loads(self._get("https://raw.githubusercontent.com/cncnature/ai-trade-desk/main/state/universe.json"))
        out = []
        for mkt in ("KOSPI", "KOSDAQ"):
            out += [(d["code"], d["name"], d["market"]) for d in js if d.get("market") == mkt][:top_n]
        return out

    def ohlcv(self, code, count):
        xml = self._get("https://fchart.stock.naver.com/sise.nhn",
                        {"symbol": code, "timeframe": "day", "count": count, "requestType": 0}, enc="euc-kr")
        recs = [r.split("|") for r in re.findall(r'data="([^"]+)"', xml)]
        df = pd.DataFrame([(p[0], *map(float, p[1:6])) for p in recs if len(p) >= 6],
                          columns=["date", "open", "high", "low", "close", "volume"])
        df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
        df = df.set_index("date").sort_index()
        df = df[df.close > 0]
        for c in ("open", "high", "low"):
            df.loc[df[c] <= 0, c] = df.loc[df[c] <= 0, "close"]
        return df


def _load_flow() -> dict[str, pd.DataFrame]:
    """ai-trade-desk 저장소의 수급 파일(국내 서버 PC가 매일 올림). 로컬 클론이 있으면 그것을 먼저 쓴다."""
    import os
    local = os.environ.get("QG_FLOW_FILE", "")
    try:
        if local and os.path.exists(local):
            d = pd.read_csv(local, dtype={"code": str}, parse_dates=["date"])
        else:
            import requests
            r = requests.get(FLOW_URL, timeout=60)
            r.raise_for_status()
            d = pd.read_csv(io.BytesIO(r.content), compression="gzip", dtype={"code": str}, parse_dates=["date"])
        d = _append_flow_daily(d, local)
        return {c: g.drop(columns="code").set_index("date").sort_index() for c, g in d.groupby("code")}
    except Exception as e:  # 수급 없이도 돌아가야 한다
        print(f"  수급 파일 없음 ({type(e).__name__}) — 가격 팩터만 사용", flush=True)
        return {}


def _append_flow_daily(d: pd.DataFrame, local: str = "") -> pd.DataFrame:
    """flow.csv.gz 는 2026-11-10 전체 재작성 뒤 갱신되지 않고, 매일 07:50 수집분은 data/flow/daily/YYYY-MM-DD.csv 에
    하루치씩 쌓인다 (2026-12-17 확인). 본 파일 마지막 날 다음부터 오늘까지 하루치 파일을 이어 붙인다.
    로컬 클론이면 옆 daily/ 폴더를, 아니면 GitHub 에서 받아 data/cache/flow_daily/ 에 보관 (지난 날짜 없음 표시도 보관)."""
    import os
    last = d["date"].max()
    days = pd.bdate_range(last + pd.Timedelta(days=1), pd.Timestamp.now(tz="Asia/Seoul").tz_localize(None).normalize())
    if not len(days):
        return d
    ldir = Path(local).parent / "daily" if local else None
    cdir = CFG.cache_dir / "flow_daily"
    cdir.mkdir(parents=True, exist_ok=True)
    today = pd.Timestamp.now(tz="Asia/Seoul").tz_localize(None).normalize()
    parts, got = [], 0
    for day in days:
        name = f"{day:%Y-%m-%d}.csv"
        src = None
        if ldir is not None and (ldir / name).exists():
            src = ldir / name
        elif (cdir / name).exists():
            src = cdir / name
        elif (cdir / (name + ".none")).exists():
            continue
        else:
            try:
                import requests
                r = requests.get(FLOW_URL.replace("flow.csv.gz", "daily/" + name), timeout=30)
                if r.status_code == 200 and r.content.strip():
                    (cdir / name).write_bytes(r.content)
                    src = cdir / name
                elif r.status_code == 404 and day < today - pd.Timedelta(days=3):
                    (cdir / (name + ".none")).write_text("")          # 휴일 등 — 다시 묻지 않음
            except Exception:
                pass
        if src is not None:
            try:
                parts.append(pd.read_csv(src, dtype={"code": str}, parse_dates=["date"]))
                got += 1
            except Exception:
                pass
    if parts:
        d = pd.concat([d, *parts], ignore_index=True).drop_duplicates(["date", "code"], keep="last")
        print(f"  수급 하루치 {got}일 이어 붙임 → {d['date'].max():%Y-%m-%d} 까지", flush=True)
    return d


def _load_short() -> dict[str, pd.DataFrame]:
    """공매도 잔고·거래 비중 (서버 PC 가 tools/backfill_short.py 로 받아 data/short/ 에 커밋). 없으면 빈 dict."""
    import os
    path = os.environ.get("QG_SHORT_FILE", "") or str(Path(__file__).resolve().parents[1] / "data" / "short" / "short.csv.gz")
    try:
        if not os.path.exists(path):
            return {}
        d = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"])
        print(f"  공매도 자료: {d.code.nunique()}종목 {d.date.min():%Y-%m-%d}~{d.date.max():%Y-%m-%d}", flush=True)
        return {c: g.set_index("date").sort_index() for c, g in d.groupby("code")}
    except Exception as e:
        print(f"  공매도 자료 읽기 실패: {type(e).__name__}", flush=True)
        return {}


def load_naver(top_n: int, history: int) -> Panel:
    CFG.ensure_dirs()
    src = NaverSource()
    uni = src.universe(top_n)
    flow = _load_flow()
    short = _load_short()
    frames, meta = {}, {}
    for i, (code, name, mkt) in enumerate(uni):
        path = CFG.cache_dir / f"{code}.csv"
        try:
            old = pd.read_csv(path, index_col=0, parse_dates=True) if path.exists() else None
            need = history if old is None or len(old) < history - 30 else 30
            px = src.ohlcv(code, need)
            if old is not None:
                px = pd.concat([old, px])
                px = px[~px.index.duplicated(keep="last")].sort_index()
            px.tail(history + 50).to_csv(path)
        except Exception as e:
            print(f"  {code} {name} 실패: {type(e).__name__}", flush=True)
            continue
        df = px.tail(history).copy()
        if code in flow:
            fl = flow[code].reindex(df.index)
            df["frgn_hold"] = fl["frgn_hold_pct"].ffill()
            inside = df.index >= flow[code].index.min()
            df["frgn_net"] = np.where(inside, fl["frgn_net"].fillna(0), np.nan)
            df["inst_net"] = np.where(inside, fl["inst_net"].fillna(0), np.nan)
        if code in short:
            sh = short[code].reindex(df.index)
            inside = df.index >= short[code].index.min()
            for col in ("short_bal_pct", "short_vol_pct"):
                if col in sh:
                    df[col] = np.where(inside, sh[col].ffill(limit=3), np.nan)   # T+2 공시 → 며칠 빈 곳만 이어 붙임
        frames[code], meta[code] = df, (name, mkt)
        if i % 50 == 0:
            print(f"  수집 {i + 1}/{len(uni)}", flush=True)
    print(f"  시세 수집 완료 {len(frames)}/{len(uni)}종목", flush=True)
    if len(frames) < 20:
        raise RuntimeError(f"시세를 받은 종목이 {len(frames)}개뿐입니다 — 네이버 시세 주소가 막혔는지 확인하세요")
    # 실제 시장 지수 (코스피·코스닥) — 종목별 소속 시장 지수 종가를 mkt_close 로 붙인다 (일목 '시장 구름' 판정용)
    idx = {}
    for sym in ("KOSPI", "KOSDAQ"):
        try:
            ix = src.ohlcv(sym, history + 60)["close"]
            if len(ix) > 100:
                idx[sym] = ix
        except Exception as e:
            print(f"  {sym} 지수 실패: {type(e).__name__} — 시장 구름은 종목 평균으로 대신", flush=True)
    if idx:
        for code, df in frames.items():
            ix = idx.get(meta[code][1])
            if ix is not None:
                df["mkt_close"] = ix.reindex(df.index).ffill()
        print(f"  시장 지수: {', '.join(idx)}", flush=True)
    return _to_panel(frames, meta)


# ─────────────────────────────────────────────────────────────
# 가상 시장 — 정답이 있는 시험장
# ─────────────────────────────────────────────────────────────
def load_synthetic(n_stocks=240, n_days=None, effect=None, seed=None) -> Panel:
    """심어 둔 신호 2개:
      ① 외국인 보유율이 높을수록 다음 날 수익 +effect×z  (느린 신호)
      ② 5일 하락 종목 다음 날 소폭 반등 (단기 반전, effect×0.6)
    나머지 모든 특징은 순수 노이즈. effect=0 이면 어떤 전략도 법정을 통과하면 안 된다."""
    import os
    eff = CFG.syn_effect if effect is None else effect
    n_days = n_days or int(os.environ.get("QG_SYN_DAYS", "1400"))
    rng = np.random.default_rng(CFG.syn_seed if seed is None else seed)
    T, N = n_days, n_stocks
    dates = pd.bdate_range(end=pd.Timestamp("2026-12-11"), periods=T)
    mkt = rng.normal(0.0002, 0.011, T)
    # 국면 전환: 일부 구간 하락장
    for s in rng.integers(0, T - 120, 4):
        mkt[s:s + 80] += rng.normal(-0.0015, 0.004, 80)
    beta = rng.uniform(0.6, 1.4, N)
    hold = np.clip(rng.uniform(1, 50, N) + np.cumsum(rng.normal(0, 0.15, (T, N)), axis=0), 0, 90)
    hz = (hold - hold.mean(1, keepdims=True)) / (hold.std(1, keepdims=True) + 1e-9)
    noise = rng.standard_t(4, (T, N)) * 0.016
    ret = np.zeros((T, N))
    for t in range(T):
        sig = 0.0
        if t > 0:
            sig = eff * hz[t - 1]
        if t > 5:
            r5 = ret[t - 5:t].sum(0)
            z5 = (r5 - r5.mean()) / (r5.std() + 1e-9)
            sig = sig - 0.6 * eff * z5
        ret[t] = beta * mkt[t] + sig + noise[t]
    close = 10000 * np.exp(np.cumsum(ret, 0))
    gap = rng.normal(0, 0.004, (T, N))
    openp = close * np.exp(-ret + gap) * np.exp(ret * 0.35)   # 시가는 전일 종가와 당일 종가 사이
    openp[0] = close[0]
    hi = np.maximum(openp, close) * (1 + np.abs(rng.normal(0, 0.009, (T, N))))
    lo = np.minimum(openp, close) * (1 - np.abs(rng.normal(0, 0.009, (T, N))))
    vol = rng.lognormal(12.5, 0.4, N) * np.exp(rng.normal(0, 0.35, (T, N)) + 3 * np.abs(ret))
    fnet = rng.normal(0, 1, (T, N)) * vol * 0.04
    inet = rng.normal(0, 1, (T, N)) * vol * 0.04
    codes = [f"9{i:05d}" for i in range(N)]
    f = {k: v.astype(np.float32) for k, v in dict(open=openp, high=hi, low=lo, close=close, volume=vol,
                                                     frgn_hold=hold, frgn_net=fnet, inst_net=inet).items()}
    f["value"] = (close * vol).astype(np.float32)
    return Panel(dates, codes, [f"가상{i:03d}" for i in range(N)],
                 ["KOSPI" if i % 2 else "KOSDAQ" for i in range(N)], f)


def load_panel() -> Panel:
    if CFG.data_source == "synthetic":
        return load_synthetic()
    return load_naver(CFG.top_n, CFG.history_days)


def save_panel_npz(p: Panel, path):
    np.savez_compressed(path, dates=pd.DatetimeIndex(p.dates).as_unit("ns").asi8, codes=np.array(p.codes), names=np.array(p.names),
                        market=np.array(p.market), **{f"f_{k}": v for k, v in p.f.items()})


def load_panel_npz(path) -> Panel:
    z = np.load(path, allow_pickle=False)
    f = {k[2:]: z[k] for k in z.files if k.startswith("f_")}
    return Panel(pd.DatetimeIndex(z["dates"].astype("datetime64[ns]")), list(z["codes"]), list(z["names"]),
                 list(z["market"]), f)


def dump_json(obj, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
