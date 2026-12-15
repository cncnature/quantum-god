"""급락장 낙폭주 묶음 — 오늘 기록만 남기기 (모의 주문 장부는 건드리지 않음).

  python tools\\crash_track_today.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qgod import crash_track, pipeline  # noqa: E402

p, F, R, labels, lab, feats = pipeline.build(None)
r = crash_track.run(p, R, labels, lab)
s = r["today_signal"]
print(f"\n{s['asof']} · 장세 {s['regime']} · 묶음 {len(s['picks'])}종목")
if s["picks"]:
    print("상위 20:", ", ".join(x["name"] for x in s["picks"][:20]))
else:
    print("오늘은 급락장이 아니라 기록할 종목이 없습니다.")
print("저장: state/crash_track/, docs/data/crash_track.json")
