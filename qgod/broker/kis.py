"""한국투자증권 Open API 어댑터 (ai-trade-desk 의 검증된 어댑터 계열).

⚠️ 실전 주문 3중 잠금
  1) QG_MODE=live
  2) QG_LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY
  3) state/live_armed.json 파일 존재 (사람이 직접 만든다 — 자동화 스크립트는 만들지 않음)
하나라도 없으면 주문 함수가 예외를 낸다. GitHub Actions 에는 증권사 키를 넣지 않는다 — 내 PC에서만 실행.

필요 환경변수: KIS_APP_KEY, KIS_APP_SECRET, KIS_ACCOUNT(8자리), KIS_ACCOUNT_PROD(기본 01)
tr_id 는 KIS 2024 주문 TR 변경 공지 기준(매수 TTTC0012U / 매도 TTTC0011U, 모의는 V 접두). 운영 전 최신 문서 확인.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta

import requests

from ..config import CFG

DOMAINS = {"kis_mock": "https://openapivts.koreainvestment.com:29443",
           "live": "https://openapi.koreainvestment.com:9443"}
LIVE_PHRASE = "I_UNDERSTAND_REAL_MONEY"


class KISBroker:
    def __init__(self, mode: str | None = None):
        self.mode = mode or CFG.mode
        if self.mode not in DOMAINS:
            raise ValueError(f"QG_MODE 는 kis_mock 또는 live: {self.mode}")
        self.base = DOMAINS[self.mode]
        self.key, self.secret = os.environ["KIS_APP_KEY"], os.environ["KIS_APP_SECRET"]
        self.cano, self.prod = os.environ["KIS_ACCOUNT"], os.environ.get("KIS_ACCOUNT_PROD", "01")
        self.token_path = CFG.state_dir / f"kis_token_{self.mode}.json"

    def _token(self) -> str:
        if self.token_path.exists():
            t = json.loads(self.token_path.read_text(encoding="utf-8"))
            if datetime.fromisoformat(t["exp"]) > datetime.now() + timedelta(minutes=10):
                return t["access_token"]
        r = requests.post(f"{self.base}/oauth2/tokenP", timeout=10,
                          json={"grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret})
        r.raise_for_status()
        j = r.json()
        exp = datetime.now() + timedelta(seconds=int(j.get("expires_in", 86400)))
        self.token_path.write_text(json.dumps({"access_token": j["access_token"], "exp": exp.isoformat()}), encoding="utf-8")
        return j["access_token"]

    def _h(self, tr_id):
        return {"authorization": f"Bearer {self._token()}", "appkey": self.key, "appsecret": self.secret,
                "tr_id": tr_id, "custtype": "P", "content-type": "application/json; charset=utf-8"}

    def _tr(self, real):
        return real if self.mode == "live" else "V" + real[1:]

    def price(self, code):
        r = requests.get(f"{self.base}/uapi/domestic-stock/v1/quotations/inquire-price", timeout=10,
                         headers=self._h("FHKST01010100"), params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code})
        r.raise_for_status()
        return float(r.json().get("output", {}).get("stck_prpr", 0))

    def balance(self):
        r = requests.get(f"{self.base}/uapi/domestic-stock/v1/trading/inquire-balance", timeout=10,
                         headers=self._h(self._tr("TTTC8434R")),
                         params={"CANO": self.cano, "ACNT_PRDT_CD": self.prod, "AFHR_FLPR_YN": "N", "OFL_YN": "",
                                 "INQR_DVSN": "02", "UNPR_DVSN": "01", "FUND_STTL_ICLD_YN": "N",
                                 "FNCG_AMT_AUTO_RDPT_YN": "N", "PRCS_DVSN": "00", "CTX_AREA_FK100": "", "CTX_AREA_NK100": ""})
        r.raise_for_status()
        j = r.json()
        holds = {h["pdno"]: int(h["hldg_qty"]) for h in j.get("output1", []) if int(h.get("hldg_qty", 0)) > 0}
        o2 = (j.get("output2") or [{}])[0]
        return {"cash": float(o2.get("dnca_tot_amt", 0)), "total": float(o2.get("tot_evlu_amt", 0)), "holdings": holds}

    def _guard(self):
        if self.mode != "live":
            return
        if CFG.live_confirm != LIVE_PHRASE:
            raise PermissionError("실전 잠금 ②: QG_LIVE_CONFIRM 미설정")
        if not (CFG.state_dir / "live_armed.json").exists():
            raise PermissionError("실전 잠금 ③: state/live_armed.json 없음 (사람이 직접 생성해야 함)")

    def order(self, code, qty, side, price=0):
        self._guard()
        tr = self._tr("TTTC0012U" if side == "buy" else "TTTC0011U")
        body = {"CANO": self.cano, "ACNT_PRDT_CD": self.prod, "PDNO": code, "ORD_DVSN": "01" if price == 0 else "00",
                "ORD_QTY": str(int(qty)), "ORD_UNPR": str(int(price))}
        r = requests.post(f"{self.base}/uapi/domestic-stock/v1/trading/order-cash", timeout=10,
                          headers=self._h(tr), json=body)
        j = r.json()
        time.sleep(0.25)
        return {"ok": j.get("rt_cd") == "0", "msg": j.get("msg1", ""), "order_no": (j.get("output") or {}).get("ODNO")}
