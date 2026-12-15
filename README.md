# ⚛️ QUANTUM GOD · 퀀텀의 신

**스스로 전략을 만들고, 스스로 재판하고, 스스로 퇴역시키는 국내주식 자동매매 시스템**
진화 엔진이 매주 수백 개의 전략을 만들어 내지만, 그중 *통계 법정*을 통과한 것만 돈을 받습니다.
근거가 없는 날은 아무것도 사지 않습니다.

> ⚠️ 투자 권유가 아닙니다. 과거 검증·모의 성과는 미래 수익을 보장하지 않으며, 실계좌 주문의 결과와 책임은 사용자에게 있습니다.

---

## 0. 왜 이렇게 만들었나 — "전문가 7일 수익률 73%"에 대한 답

인터넷에 도는 "전문가 7일 평균 수익률 73%" 같은 표는 ① 기간이 극히 짧고 ② 잘된 추천만 고른 생존편향이 있고 ③ 비용·체결 가정이 없습니다.
같은 방식으로 전략 1,000개를 시험하면 **아무 실력이 없어도** 몇 개는 그런 숫자를 냅니다(거짓 전략 정리, Bailey & López de Prado 2014).

이 시스템의 형제인 `ai-trade-desk` 검증 결과도 같은 말을 합니다:
VCP 돌파·외국인 연속 순매수·목표가/손절 규칙 대부분이 **비용 후 시장을 못 이겼고**, 살아남은 것은 외국인 보유율 수준 같은 소수뿐이었습니다(`reports/*.md`).
그래서 퀀텀의 신은 "더 많이 찾는" 대신 **"찾은 것을 더 엄격히 의심하는"** 쪽으로 강력함을 정의했습니다.

---

## 1. 발명 개요 (특허 명세서 형식 초안)

### 【발명의 명칭】
누적 시도 장부와 봉인 검증 구간을 이용한 자기진화형 주식 매매 전략 생성·검증·수명관리 시스템 및 방법

### 【기술분야】
알고리즘 트레이딩, 유전 프로그래밍 기반 팩터 탐색, 백테스트 과적합 통제, 포트폴리오 배분.

### 【배경기술】
| 선행 | 내용 | 한계 |
|---|---|---|
| 유전 알고리즘 매매 (국내 학술: 양훈석 외 2019 *지능정보연구* 25(1); KIPS 2023 한국시장 GA 최적화) | 기술지표 파라미터를 GA로 최적화 | 표본 내 최적화 → 표본 밖 붕괴, 다중검정 미보정 |
| AlphaAgent (Tang et al. 2025, arXiv:2502.16789) | LLM 팩터 생성 + 독창성·복잡도 정규화로 알파 감쇠 억제 | 팩터 *생성* 단계 정규화에 집중, 실운용 수명주기·자금배분 없음 |
| QuantaAlpha (Han et al. 2026, arXiv:2602.07085) | 궤적 단위 자기진화 | 동일 — 검증 이후 단계 부재 |
| 상용 자동매매 특허 (보유선 자동매매, 신호 생성 방법 등) | 고정 규칙 실행 | 규칙 자체를 검증·폐기하는 장치 없음 |
| PBO·DSR (Bailey et al. 2014, 2017) | 과적합 확률·수축 샤프 | 연구 도구로만 존재, 자동 진화 루프와 결합 사례 드묾 |

### 【해결하려는 과제】
자동으로 전략을 만들수록 시도 횟수가 늘어 우연히 좋아 보이는 전략이 늘어난다. **탐색량이 늘수록 승격 문턱이 자동으로 올라가고**, 실운용 중 성능이 꺾이면 **스스로 퇴역**하며, 퇴역 사유가 **다음 세대 탐색을 교정**하는 폐루프가 필요하다.

### 【과제의 해결 수단】 (청구항 초안)
1. **3분할 시간축 + 금고 열람 예산** — 탐색(60%) / 법정(25%) / 금고(15%). 금고는 법정 통과 후보만 1회 열람하고 **열람 횟수를 영구 장부에 기록**, 예산(기본 24회)을 넘으면 새 데이터가 120거래일 쌓일 때까지 승격을 정지한다. (`evolve.court`, `arena.refresh_vault`)
2. **누적 유효 시도 장부 → DSR 문턱 자동 상향** — 지금까지 평가한 전략을 *구조 군집(특징 집합×보유기간)* 단위로 세어 거짓 전략 정리의 기대 최대 샤프 E[max SR]을 계산, 법정 통과 기준으로 쓴다. 이웃 변형을 독립 시도로 세지 않아 과잉 보수화를 막는다. (`evolve.dsr_inputs`)
3. **무덤 유사도 감점** — 드리프트로 퇴역한 전략을 지우지 않고 보관, 진화 적합도에서 닮은 후보를 감점해 같은 p-해킹 반복을 막는다. (`Evolver.fitness`)
4. **이중 독창성 관문** — 구조 유사도(자카드×부호 일치)와 **법정 구간 일별 초과수익 상관(ρ>0.7 차단)** 을 모두 통과해야 편입된다. 구조가 달라도 같은 돈을 버는 전략의 쏠림을 차단. (`arena.admit`, `evolve.return_corr`)
5. **무상태 전방 재계산 + Page–Hinkley 강등** — 각 전략의 실측 성과를 저장하지 않고 매일 `탄생일~오늘`을 처음부터 다시 계산(장부 불일치 원천 차단), "실제 − 승자의저주 할인 기대" 차이에 Page–Hinkley 검정을 걸어 그림자→실전→감액→무덤으로 자동 전이. (`arena.daily_review`)
6. **전방 전용 유전자 트랙** — 과거 이력이 없는 외부 신호(신 시리즈 8중 필터·점화 레이더·차트 스카우트, AI Trade Desk 후보, 수출 추세, 공시)는 매일 기록만 하다가 60일 표본이 모이면 더 엄격한 기준(t ≥ 2.5)으로 판정. (`bridges`, `evolve.forward_court`)
7. **톰슨×켈리 배분 + 승자의 저주 사전** — 법정 성과를 50% 할인한 정규 사전과 전방 성과로 사후분포를 갱신, 표본 1개를 뽑아 ¼ 켈리 비중. 신참에게도 검증 기회를 주되 그림자 단계는 합계 10% 이내. (`allocator.thompson_weights`)
8. **자기 사건연구 기반 공시 거부권** — 사용자 자신의 DART 백테스트에서 20일 초과수익이 뚜렷이 음수였던 공시(최대주주변경 −4.58%p, 교환사채 −3.7%p, 횡령·배임 −2.17%p 등) 종목은 어떤 전략이 골라도 매수 제외. (`bridges.VETO_KEYWORDS`)

### 【발명의 효과】 — 가상시장 실측 (재현: `pytest`, `run_replay.py`)
| 시험 | 결과 |
|---|---|
| 신호 0인 가상시장 (10년, 240종목) | 진화 680여 개 평가 → **승격 0개**, PBO 0.66~0.99, 120일 재생 내내 **현금 100%** |
| 외국인 보유율에 약한 신호를 심은 시장 | 진화가 `frgn_hold` 계열을 찾아 **법정 t 4.9, DSR 0.99, 금고 통과** → 승격 |
| 같은 시장, 이력 5.6년(1,400일) | 진짜 신호여도 법정 표본이 짧아 **DSR 0.25 → 기각** (검정력이 모자라면 사지 않음) |
| 익절 규칙 벤치마크 버그 | 개발 중 "익절이 수익을 올린다"는 착시를 일별 엔진 대조 시험이 잡아냄 → ai-trade-desk `exit_test` 결론(목표·손절이 오히려 나쁨)과 일치 |

### 【기존 제품 대비 차별성 요약】
| | 일반 자동매매 | 일반 GA/AI 퀀트 | **퀀텀의 신** |
|---|---|---|---|
| 전략 출처 | 사람이 고정 | 기계가 탐색 | 기계가 탐색 + 사용자 기존 검증 결과를 **근거 사전**으로 씨앗 |
| 시도 횟수 관리 | — | — | **영구 장부 → 문턱 자동 상향** |
| 표본 밖 검증 | 1회 백테스트 | 홀드아웃 | 법정 + **열람 예산이 있는 봉인 금고** |
| 실패한 전략 | 삭제 | 삭제 | **무덤 보관 → 탐색 교정** |
| 운용 중 열화 | 사람이 판단 | — | **Page–Hinkley 자동 강등·퇴역** |
| 외부 신호 | 그대로 신뢰 | — | **전방 법정 통과 전엔 기록만** |
| 근거 없는 날 | 그래도 매수 | 그래도 상위 N | **현금** |

---

## 2. 구조

```
          ┌──────────── 매주 (evolve.yml) ─────────────┐
 데이터 ─▶ 특징 22종 ─▶ 진화(GA) ─▶ 법정 ─▶ 금고 ─▶ 투기장 편입
 (네이버 일봉        탐색 60%     t·DSR·FDR  열람예산   🥚 그림자
  +서버PC 수급)                    ·PBO
          └──────────── 매일 (daily.yml) ──────────────┘
 외부 감각기관 ─▶ 전방 기록 ─▶ 수명주기 재판정 ─▶ 톰슨×켈리 배분 ─▶ 리스크 ─▶ 주문 ─▶ 관제탑
 (ATD·배당·수출·    (60일 후     🥚→⚔️→⚠️→⚰️        (국면 조건부)      킬스위치   (모의/KIS)
  8중필터·점화·스카우트·DART)  전방 법정)
```

```
qgod/
  config.py     모든 설정 (QG_* 환경변수 / .env)
  data.py       Panel(날짜×종목), 네이버 일봉 + ai-trade-desk 수급 파일, 정답 있는 가상시장
  features.py   특징 22종 + 근거 문헌 목록 (외부 연동 7종은 전방 전용)
  genome.py     전략 유전체 · 변이 · 교차 · 유사도 · 근거 사전(EVIDENCE_PRIORS)
  backtest.py   벡터화 실험실 — 기간 엔진 + 계단식 일별 트랜치 엔진 (익절 정밀 처리)
  stats.py      t(Newey–West) · PSR/DSR · PBO(CSCV) · BH-FDR · Page–Hinkley
  regime.py     추세×변동성 4국면
  evolve.py     진화 · 법정 · 금고 · 전방 법정 · 수익 상관 관문
  arena.py      수명주기 · 무덤 · 금고 예산
  allocator.py  톰슨 샘플링 × ¼ 켈리 → 종목 목표 비중
  portfolio.py  모의 장부(다음날 시가 체결) · 낙폭 반감/킬스위치 · 손실한도 · 주문 생성
  bridges.py    기존 시스템·공시 연동, 거부권
  broker/kis.py 한국투자증권 (실전 3중 잠금)
run_evolve.py   주간 진화          run_daily.py   매일 운용
run_live.py     증권사 주문(내 PC) run_replay.py  워크포워드 재생(통합 시험·데모)
docs/index.html 관제탑 대시보드 (GitHub Pages)
```

---

## 3. 빠른 시작

```bash
pip install -r requirements.txt

# ① 정답 있는 가상시장으로 전 과정 재생 (인터넷 불필요, 약 5분) → docs/ 대시보드에 데모가 채워짐
QG_DATA=synthetic QG_SYN_EFFECT=0.0004 QG_SYN_DAYS=2600 python run_replay.py --days 200
cd docs && python -m http.server 8000      # http://localhost:8000

# ② 무신호 시장에서 아무것도 사지 않는지 확인
QG_DATA=synthetic QG_SYN_EFFECT=0 QG_SYN_DAYS=2600 python run_replay.py --days 120

# ③ 실제 시세 — 첫 실행은 종목당 1,500일 수집(10~20분)
python run_evolve.py        # 진화·법정
python run_daily.py         # 운용·대시보드
pytest -q                   # 시험 7종
```

## 4. GitHub 운영

1. 저장소 생성 후 이 폴더를 push → **Settings → Pages**: Branch `main` / 폴더 `/docs`
2. **Settings → Secrets → Actions**: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DART_API_KEY` (kr-dividend-calendar 와 같은 값)
3. **Variables**(선택): `QG_TOP_N` (시장별 시총 상위, 기본 150)
4. **Actions → evolve → Run workflow** 로 첫 진화 → **daily** 실행
5. 이후 자동: 평일 16:41 daily, 토요일 09:07 evolve. 결과 `state/`·`docs/data/` 커밋

> 증권사 키는 Actions 에 넣지 않습니다. 주문은 내 PC(`run_live.py`)에서만.

## 5. 실전으로 가는 단계 (3중 잠금)

| 단계 | 설정 | 주문 |
|---|---|---|
| ① 모의 장부 | `QG_MODE=paper` (기본) | 없음 — `state/book.json` |
| ② KIS 모의투자 | `QG_MODE=kis_mock` + 모의 키 | 모의 계좌 |
| ③ 실전 | `QG_MODE=live` + `QG_LIVE_CONFIRM=I_UNDERSTAND_REAL_MONEY` + **`state/live_armed.json` 직접 생성** | 실계좌 |

권장: ①에서 실전(⚔️) 전략의 전방 성과가 법정 성과의 절반 이상으로 몇 주 유지되는지 본 뒤 ②→③.
`pc/install_task.ps1` 은 서버 PC 에 평일 16:45 daily(로컬 서버 신호 포함)·09:01 live(기본 `--dry`)를 등록합니다.

## 6. 기존 시스템 연동

| 시스템 | 연결 방식 | 역할 |
|---|---|---|
| ai-trade-desk | `data/flow/flow.csv.gz`(서버 PC 수급) · `docs/data/latest.json` | 외국인·기관 수급 특징 / 후보 = 전방 유전자 |
| kr-dividend-calendar | `site/data.json` · `data/exports.json` · DART 백테스트 | 배당락 전 구간·수출 추세 = 전방 유전자 / 공시 거부권 근거 |
| 단타의 신 :5000 (8중 필터) | `QG_FILTER8_URL` | 전방 유전자 |
| 차트의 신 :5001 (점화 레이더) | `QG_IGNITION_URL` | 전방 유전자 |
| 차트 스카우트 :5003 | `QG_SCOUT_URL` | 전방 유전자 |

로컬 서버 응답은 `[{code, score}]` 또는 `{items|results|picks: [...]}` 형태를 자동 인식합니다. **엔드포인트 경로는 추정값**이므로 서버 PC 의 `.env` 에서 실제 경로로 바꾸세요.

## 6-1. 혜안 · 차트 판정 (짧은 타이밍 후보 찾기)

장 마감 뒤 "곧 오를 확률이 있는 자리"를 4단계 깔때기로 좁히고, 종목마다 차트 판정 카드를 만듭니다.
**참고 추천**이며, 자동매매는 아래 통계 법정을 통과한 전략만 삽니다.

| 단계 | 조건 (요약) |
|---|---|
| ① 수급 매집 | 외국인·기관 5일·20일 순매수, 외국인 보유율 증가, 외국인 연속 순매수, 가격 정체 속 OBV 상승 중 2표↑ |
| ② 에너지 응축 | 볼린저 폭 120일 하위 25% 또는 ATR 수축 + 60일 고점의 93% 이상 |
| ③ 일목 구조 | 일목 9개 체크 중 6개↑ + 구름 위 (`qgod/ichimoku.py`) |
| ④ 점화 | 20일 고점 돌파 + 거래량 1.5배 + 고가권 마감 + 상승률 2~15% |

- **판정 점수 100점**: 수급 25 · 응축 20 · 일목 30 · 점화 25, 감점(RSI 과열, 소속 지수(코스피/코스닥)가 구름 아래, 넥스트 장후 ±). S 85↑ · A 70↑ · B 55↑ · C 40↑ · D. 조건 충족도이며 확률이 아님.
- **1~5일 예상 수익**: 과거 같은 점수대의 중앙값(비용 뺀) + 종목 60일 변동성 ±1σ. 방향 예측이 아니라 '흔들림 지도'.
- **프/본 배지**: 넥스트 거래대상(프리마켓 가능) 여부를 네이버 실시간 응답으로 매번 확인. 넥스트 장후 등락(정규장 종가 대비)·경고.
- **과거 실측** (`hyean.json` 의 `studies`·`score_studies`): 12년 사건연구, 날짜 묶음 NW t, 설계(~2022)/확인(2023~) 분리.
  2026-12-14 기준 어떤 단계·점수대도 비용 뺀 뒤 '아무 종목'을 확실히 이기지 못함 — 대시보드 상단 배너에 자동 표시.
- **선행 신호 (2026-12-15 사전 등록)**: 조용한 흡수(거래량↑·가격 정체일 비율), 하락장 저가 방어, 장중 흡수(주문흐름 매수 우위 + 가격 폭 작음).
  근거: Collin-Dufresne & Fos (2015, JF) — 정보거래자는 유동성 좋은 때 지정가로 매집해 가격 충격을 숨긴다. 판정은 등록일 이후 데이터로만.

### 실행 일정 (서버 PC 작업 스케줄러, `pc/install_task.ps1`)

| 시각 (평일) | 작업 | 내용 |
|---|---|---|
| 07:30 | `run_hyean.py --mode morning` | 밤사이 공시 거부권 재확인, 바뀐 점만 텔레그램 |
| 16:45 | `run_daily.py` | 모의매매·전략 감시 (혜안 알림은 요약 한 줄) |
| 20:05 | `run_hyean.py --mode evening` | 혜안 본 판정 + 넥스트 장후 시세 + **추적 장부 기록·채점** |
| 금 20:05 | `tools/intraday_flow_test.py` | 장중 진입 규칙(R0 시가·R1 체결강도·R2 거래량 급증·R3 눌림)·장중 흡수 재검증 |

### 추천 추적 장부 (`qgod/hyean_track.py`)

매일 저녁 카드(점화·대기·근접)를 `state/hyean_track/날짜.json` 에 고정 기록 → 다음 날 시가 진입 기준 1~5일 성적 채점.
미리 정한 조건 21개만 시험, 날짜 묶음 t + BH-FDR 10%, **60거래일 이상 · t ≥ 2.8 일 때만 '유력'**.

### 단타의 신 서버 패치 (`tools/server_patches/`, 백업 → 문법 검사 → 실패 시 자동 복구)

- `patch_pfs_volz.py` — 장중 DB 거래량 이상치가 상수 0 으로 저장되던 문제 수정 (누적거래량은 네이버 실시간에서, 시간대 보정 z)
- `patch_hyean_watch.py` — 혜안 카드 종목을 평일 09:00~15:30 매분 감시해 `micro_features.db` 에 쌓음 (서버 풀 밖 종목은 직접 저장)
- 점검: `python tools\check_micro_today.py`

### 12년 조건 대탐색과 생존편향 (`tools/mine_conditions.py`, `tools/pit_retest.py`)
- 지금 시총 상위 600 만으로 과거를 시험하면, 그사이 밀려나거나 상장폐지된 종목이 빠져 결과가 부풀려집니다 (2026-12-15 실측: '그냥 다 산 경우'가 C 구간 20일에 약 +1.2%p 높게 나옴, 대탐색 통과 조건 1 은 이 착시로 판명).
- 그래서 연구용 탐색은 **매월 말 그 당시 코스피·코스닥 각 시총 상위 300**(상장폐지 포함)으로 다시 돌립니다: 서버 PC 에서 `pc\run_mine_pit.ps1` → `docs/data/mining_pit.json`.
- 이 방식에서는 순위·적격·기준선 모두 그 달 유니버스 안에서만 계산하고, 지금 종목에만 있는 수급·공매도 자료는 쓰지 않습니다.

## 7. 보강하면 더 강해지는 자료

1. **가격 이력 10년 이상** — 네이버 1,500일로는 법정 검정력이 모자라 진짜 신호도 기각될 수 있음(가상시장 실측). KRX 정보데이터시스템/pykrx 로 2,500일+ 권장
2. **상장폐지 종목 포함 유니버스** — 지금은 현재 시총 상위만 → 생존편향. KRX 상장폐지 목록 필요
3. **신 시리즈 3개 서버의 실제 API 경로·응답 예시** (`/api/...` JSON 1개씩)
4. **단타의 신 RVFE/PFS 스냅샷**(`rvfe_snapshots.json`, `micro_features.db`) — 장중 특징을 전방 유전자로 편입 가능
5. **DART 내부자 매수 금액 파싱** — kr-dividend-calendar 파서를 재사용하면 "5억 이상"(20일 AR +4.1%) 조건으로 정밀화
6. **KOSPI/KOSDAQ 지수 일봉** — 혜안 시장 구름은 반영 완료(2026-12-15), 벤치마크는 아직 동일가중
7. **대차잔고·공매도 잔고 이력** — KRX 정보데이터시스템(로그인 필요) 또는 KIS 공매도 일별추이로 과거분 백필 가능
8. **거래원(외국계 창구) 이력** — 기간 조회는 키움 REST(ka10078)만 지원, KIS 는 당일분만

## 8. 참고 문헌

- Bailey, D., Borwein, J., López de Prado, M., Zhu, Q. (2017). The Probability of Backtest Overfitting. *J. Computational Finance* 20(4).
- Bailey, D., López de Prado, M. (2014). The Deflated Sharpe Ratio. *J. Portfolio Management* 40(5).
- Benjamini, Y., Hochberg, Y. (1995). Controlling the False Discovery Rate. *JRSS-B* 57(1).
- Newey, W., West, K. (1987). A Simple Positive Semi-Definite HAC Covariance Matrix. *Econometrica* 55(3).
- Page, E. (1954). Continuous Inspection Schemes. *Biometrika* 41.
- Thompson, W. (1933). On the Likelihood that One Unknown Probability Exceeds Another. *Biometrika* 25.
- Collin-Dufresne, P., Fos, V. (2015). Do Prices Reveal the Presence of Informed Trading? *J. Finance* 70(4).
- Ahern, K. (2020). Do Proxies for Informed Trading Measure Informed Trading? Evidence from Illegal Insider Trades. *Rev. Asset Pricing Studies*.
- Barclay, M., Warner, J. (1993). Stealth Trading and Volatility. *J. Financial Economics* 34.
- Hosoda, G. (1969). 일목균형표.
- Kelly, J. (1956). A New Interpretation of Information Rate. *Bell System Technical Journal* 35.
- Tang, Z. et al. (2025). AlphaAgent: LLM-Driven Alpha Mining with Regularized Exploration to Counteract Alpha Decay. arXiv:2502.16789.
- Han, J. et al. (2026). QuantaAlpha: An Evolutionary Framework for LLM-Driven Alpha Mining. arXiv:2602.07085.
- 양훈석·김선웅·최흥식 (2019). M&W 파동 패턴과 유전자 알고리즘을 이용한 주식 매매 시스템 개발. *지능정보연구* 25(1).
- 특징별 문헌은 `qgod/features.py` 의 `CATALOG` 참조 (Jegadeesh & Titman 1993, Ang et al. 2006, Bali et al. 2011, George & Hwang 2004, Amihud 2002, Choe·Kho·Stulz 1999, Hartzmark & Solomon 2013 등).

## 9. 로드맵

- v1.1 로컬 LLM(EXAONE) **가설 생성기** — 새 특징 수식을 제안하되 반드시 같은 법정을 통과 (AlphaAgent 식 독창성 감점 + 본 시스템의 누적 장부)
- v1.2 장중 트랜치 엔진 (분봉) — 단타의 신 RVFE 스냅샷 연동
- v1.3 토스증권 OpenAPI 브로커 · 메타 라벨링으로 진입 크기 조절
- 특허: `특허의 신`(KIPRIS API)으로 청구항 1~8 키워드 정식 선행조사 후 출원 여부 판단
