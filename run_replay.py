"""워크포워드 재생: 과거 어느 날부터 '그날까지의 데이터만' 보고 매일 운용을 되풀이한다.
진화(주기적) → 법정 → 그림자 → 실전 → 드리프트 퇴역 → 배분 → 모의체결 전 과정을 시간 순서대로 검증.

  QG_DATA=synthetic python run_replay.py --days 250 --every 40     # 정답 있는 가상시장
  python run_replay.py --days 120                                    # 실제 시세 캐시로
상태는 state_replay/ 에 따로 저장 (실운용 state/ 와 섞이지 않음).
"""
from __future__ import annotations

import argparse
import shutil
import time

from qgod import data
from qgod.config import CFG


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=250)
    ap.add_argument("--every", type=int, default=40, help="재진화 주기(거래일)")
    ap.add_argument("--gens", type=int, default=15)
    ap.add_argument("--pop", type=int, default=48)
    ap.add_argument("--keep-docs", action="store_true", help="결과를 docs/data 에 그대로 둔다 (데모 대시보드)")
    a = ap.parse_args()
    CFG.state_dir = CFG.state_dir.parent / "state_replay"
    if CFG.state_dir.exists():
        shutil.rmtree(CFG.state_dir)
    CFG.ensure_dirs()
    import run_daily
    import run_evolve
    full = data.load_panel()
    start = full.T - a.days
    t0 = time.time()
    for i, t in enumerate(range(start, full.T + 1)):
        p = full.upto(t)
        if i % a.every == 0:
            print(f"── {p.dates[-1].date()} 진화", flush=True)
            run_evolve.evolve_once(p, a.gens, a.pop, seed=1000 + i, send=False, log=lambda *x: None)
        out = run_daily.daily(p, send=False, quiet=True)
        if i % 10 == 0 or t == full.T:
            alive = [s for s in out["strategies"] if s["status"] != "retired"]
            print(f"   {out['asof']}  자산 {out['equity_now']:>14,.0f}  노출 {out['gross']:.0%}  "
                  f"생존 {len(alive)}  ({', '.join(s['status_ko'] for s in alive)})  {time.time() - t0:.0f}s", flush=True)
    print("재생 완료 — docs/data/latest.json · evolution.json 갱신됨")


if __name__ == "__main__":
    main()
