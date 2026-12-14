"""넥스트(NXT) 장후 시세 — 정규장 종가(KRX 15:30) 이후 애프터마켓(~20:00)에서 얼마나 움직였는지.

출처: 네이버 증권 실시간 API (여러 종목 쉼표로 한 번에)
  https://polling.finance.naver.com/api/realtime/domestic/stock/005930,000660
  datas[i].closePriceRaw            정규장 종가
  datas[i].overMarketPriceInfo      장외(넥스트 프리·애프터 / 시간외) 시세: overPrice, overMarketStatus, localTradedAt

정규장 종가 대비 장후 등락 = overPrice / closePriceRaw - 1  (네이버의 fluctuationsRatio 는 전일 종가 대비라 쓰지 않음).
넥스트 거래대상 여부: overMarketPriceInfo 가 있으면 넥스트 거래대상(프리마켓 08:00~08:50 가능),
없으면 비대상(정규장 09:00 부터). 2026-12-14 확인 — 카카오·대한항공(3분기 편출)은 없음, 삼성전자·큐리오시스는 있음.
거래대상은 지수 편입 여부가 아니라 넥스트가 분기마다 정하는 목록(15% 거래량 규제로 수시 편출)이라 매번 실제로 확인한다.
쓰임새: 혜안 카드의 다음 날 시가 예고. 점화 종목이 장후에 -3% 이상 밀리면 경고.
아직 과거 실측으로 검증한 신호가 아니라 '경고 표시'로만 쓴다 (판정·순위에는 넣지 않음).
"""
from __future__ import annotations

URL = "https://polling.finance.naver.com/api/realtime/domestic/stock/"
WARN = -0.03      # 장후 -3% 이하 → 경고
HOT = 0.05        # 장후 +5% 이상 → 갭 상승 추격 주의


def _num(x) -> float | None:
    try:
        return float(str(x).replace(",", ""))
    except Exception:
        return None


def venues(js: dict) -> dict[str, bool]:
    """종목별 넥스트 거래대상 여부 (True = 프리마켓 가능)."""
    return {d.get("itemCode"): bool(d.get("overMarketPriceInfo")) for d in js.get("datas", []) or [] if d.get("itemCode")}


def parse(js: dict, asof: str | None = None) -> dict[str, dict]:
    out = {}
    for d in js.get("datas", []) or []:
        code = d.get("itemCode")
        om = d.get("overMarketPriceInfo") or {}
        krx, after = _num(d.get("closePriceRaw") or d.get("closePrice")), _num(om.get("overPrice"))
        at = str(om.get("localTradedAt") or "")
        if not code or not krx or not after:
            continue
        if asof and at[:10] and at[:10] != asof:          # 오늘 장후 거래가 아니면 (거래 없음·지난 시세) 버림
            continue
        chg = after / krx - 1
        out[code] = {"after": after, "krx": krx, "chg": round(chg, 4), "status": om.get("overMarketStatus"),
                     "session": om.get("tradingSessionType"), "at": at[:16].replace("T", " "),
                     "warn": "down" if chg <= WARN else "hot" if chg >= HOT else None}
    return out


def fetch(codes: list[str], asof: str | None = None, batch: int = 20, timeout: int = 10) -> tuple[dict[str, dict], dict[str, bool]]:
    """(장후 시세, 넥스트 거래대상 여부)."""
    import requests
    out: dict[str, dict] = {}
    ven: dict[str, bool] = {}
    for i in range(0, len(codes), batch):
        part = codes[i:i + batch]
        try:
            r = requests.get(URL + ",".join(part), timeout=timeout, headers={"User-Agent": "Mozilla/5.0"})
            js = r.json()
            out.update(parse(js, asof))
            ven.update(venues(js))
        except Exception as e:
            print("넥스트 시세 실패:", type(e).__name__, e)
    return out, ven
