"""QUANTUM GOD 전역 설정 — 모든 값은 환경변수 QG_* 로 덮어쓸 수 있다."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    """루트의 .env 를 읽어 환경변수로 (이미 설정된 값은 덮어쓰지 않음)."""
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8-sig", errors="replace").splitlines():   # 메모장 BOM·한글 주석 대비
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()


def _env(name, default, cast=str):
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    if cast is bool:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return cast(raw)


@dataclass
class Config:
    # ── 데이터 ───────────────────────────────────────────────
    data_source: str = field(default_factory=lambda: _env("QG_DATA", "naver"))       # naver | synthetic | csv
    top_n: int = field(default_factory=lambda: _env("QG_TOP_N", 300, int))           # 코스피·코스닥 각각 시총 상위 (합계 600)
    history_days: int = field(default_factory=lambda: _env("QG_HISTORY", 3000, int))   # 약 12년
    syn_effect: float = field(default_factory=lambda: _env("QG_SYN_EFFECT", 0.00015, float))  # 가상시장에 심을 신호 세기(0=무신호)
    syn_seed: int = field(default_factory=lambda: _env("QG_SYN_SEED", 11, int))

    # 연동 소스 (없으면 조용히 건너뜀)
    atd_latest_url: str = field(default_factory=lambda: _env(
        "QG_ATD_URL", "https://raw.githubusercontent.com/cncnature/ai-trade-desk/main/docs/data/latest.json"))
    divcal_url: str = field(default_factory=lambda: _env(
        "QG_DIVCAL_URL", "https://raw.githubusercontent.com/cncnature/kr-dividend-calendar/main/site/data.json"))
    exports_url: str = field(default_factory=lambda: _env(
        "QG_EXPORTS_URL", "https://raw.githubusercontent.com/cncnature/kr-dividend-calendar/main/data/exports.json"))
    # 신 시리즈 로컬 서버(서버 PC에서 실행할 때만). 응답은 [{code, score}] 또는 {items|results|picks:[...]} 형태를 자동 인식
    filter8_url: str = field(default_factory=lambda: _env("QG_FILTER8_URL", "http://localhost:5000/api/scalp/intraday"))
    ignition_url: str = field(default_factory=lambda: _env("QG_IGNITION_URL", "http://localhost:5001/api/apex_scan"))
    scout_url: str = field(default_factory=lambda: _env("QG_SCOUT_URL", "http://localhost:5003/api/scan"))
    local_timeout: int = field(default_factory=lambda: _env("QG_LOCAL_TIMEOUT", 120, int))   # 8중 필터 응답 대기(초)
    dart_key: str = field(default_factory=lambda: _env("DART_API_KEY", ""))

    # ── 시간 3분할 (탐색 → 법정 → 금고) ─────────────────────────
    explore_frac: float = 0.60      # 진화는 여기만 본다
    court_frac: float = 0.25        # 다중검정·DSR·PBO 판정
    vault_frac: float = 0.15        # 승격 직전에만 열어 보는 봉인 구간 (열람 횟수 기록)
    vault_peek_budget: int = 24     # 이 횟수를 넘기면 금고 오염으로 간주 → 새 데이터가 쌓일 때까지 승격 정지

    # ── 진화 ─────────────────────────────────────────────────
    pop_size: int = field(default_factory=lambda: _env("QG_POP", 64, int))
    generations: int = field(default_factory=lambda: _env("QG_GENS", 25, int))
    max_genes: int = 4
    elite: int = 4
    tournament: int = 3
    lam_complexity: float = 0.12    # 유전자 1개당 적합도 감점
    lam_graveyard: float = 0.8      # 이미 죽은 전략과 닮을수록 감점 (반 p-해킹)
    lam_crowding: float = 0.5       # 살아 있는 전략과 닮을수록 감점 (반 쏠림)
    court_top_k: int = 12           # 법정에 올릴 후보 수

    # ── 법정 판정 기준 ────────────────────────────────────────
    court_t_min: float = 2.0
    dsr_min: float = 0.90           # Deflated Sharpe Ratio (누적 시도 횟수 반영)
    fdr_q: float = 0.10             # Benjamini–Hochberg
    pbo_max: float = 0.50           # 배치 전체 백테스트 과적합 확률 상한
    min_trades: int = 30

    # ── 수명주기 ─────────────────────────────────────────────
    incubate_days: int = 20         # 그림자 매매 최소 일수
    ph_delta: float = 0.002         # Page–Hinkley 드리프트 민감도
    ph_lambda: float = 0.06

    # ── 체결·비용 ────────────────────────────────────────────
    cost_roundtrip: float = field(default_factory=lambda: _env("QG_COST", 0.0025, float))   # 수수료+세금
    slippage: float = field(default_factory=lambda: _env("QG_SLIP", 0.0005, float))          # 편도
    min_value_krw: float = 3e8      # 20일 평균 거래대금 3억 미만 제외

    # ── 리스크·배분 ───────────────────────────────────────────
    equity: float = field(default_factory=lambda: _env("QG_EQUITY", 100_000_000, float))
    kelly_frac: float = 0.25
    max_strategy_w: float = field(default_factory=lambda: _env("QG_MAX_STRAT_W", 0.40, float))  # 전략 1개당 상한 (생존 전략이 적으면 나머지는 현금)
    incubating_cap: float = 0.10    # 그림자 단계 전략 합계 비중 상한(실제 장부)
    max_stock_w: float = 0.10
    max_positions: int = 25
    daily_loss_limit: float = 0.03
    dd_half: float = 0.10           # 고점 대비 -10% → 노출 절반
    dd_flat: float = 0.15           # -15% → 전량 현금 (킬 스위치)

    # ── 실행 ─────────────────────────────────────────────────
    mode: str = field(default_factory=lambda: _env("QG_MODE", "paper"))          # paper | kis_mock | live
    live_confirm: str = field(default_factory=lambda: _env("QG_LIVE_CONFIRM", ""))
    telegram_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat: str = field(default_factory=lambda: _env("TELEGRAM_CHAT_ID", ""))

    state_dir: Path = ROOT / "state"
    cache_dir: Path = ROOT / "data" / "cache"
    docs_data: Path = ROOT / "docs" / "data"

    def ensure_dirs(self):
        for d in (self.state_dir, self.cache_dir, self.docs_data):
            d.mkdir(parents=True, exist_ok=True)


CFG = Config()
