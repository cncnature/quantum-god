"""혜안 신호 다음 날의 장중 진동폭 실측 — '2~3% 장중 매매'의 기회 상한과 현실치.

신호: t일 장 마감 판정 → t+1일 시가 진입.
일봉만으로는 장중에 고가·저가 중 무엇이 먼저 왔는지 모르므로 두 가지로 계산한다.
  낙관: 목표·손절 둘 다 닿은 날은 목표 먼저   비관: 손절 먼저
비용: 왕복 CFG 비용 (기본 0.6%).
"""
import json
import numpy as np
from qgod import hyean, ichimoku, pipeline
from qgod.config import CFG

p, F, R, labels, lab, feats = pipeline.build(None)
I = ichimoku.compute(p); S = hyean.stages(p, I); P = hyean.score_panel(S, I)
o, h, l, c = (p[k] for k in ("open", "high", "low", "close"))
stk = hyean.stock_mask(p); E = lab.elig & stk[None, :]
cost = 2 * lab.drag if np.isscalar(lab.drag) else float(np.nanmean(lab.drag)) * 2
O, Hh, Ll, C = o[1:], h[1:], l[1:], c[1:]
with np.errstate(all="ignore"):
    up, dn, cl = Hh / O - 1, Ll / O - 1, C / O - 1
tot = P["total"].to_numpy()[:-1]
L4 = (S["s1"] & S["s2"] & S["s3"] & S["s4"]).to_numpy()[:-1]
groups = {"아무 종목": np.ones_like(tot, bool), "S 85+": tot >= 85, "A 70~84": (tot >= 70) & (tot < 85),
          "B 55~69": (tot >= 55) & (tot < 70), "4단계 최종 후보": L4, "④ 점화 단독": S["s4"].to_numpy()[:-1]}
out = {"cost_round": cost}
for nm, g in groups.items():
    m = g & E[:-1] & np.isfinite(up) & np.isfinite(dn) & np.isfinite(cl) & (O > 0)
    u, d, x = up[m], dn[m], cl[m]
    row = {"n": int(m.sum()), "range_med": float(np.median(u - d)), "up_med": float(np.median(u)), "dn_med": float(np.median(d)),
           "p_up2": float((u >= .02).mean()), "p_up3": float((u >= .03).mean()), "p_dn2": float((d <= -.02).mean()),
           "close_mean": float(x.mean())}
    for tg, st in ((0.02, 0.02), (0.03, 0.02), (0.02, 0.015), (0.03, 0.03)):
        hit_t, hit_s = u >= tg, d <= -st
        both = hit_t & hit_s
        best = np.where(hit_t, tg, np.where(hit_s, -st, x)) - cost
        worst = np.where(hit_s, -st, np.where(hit_t, tg, x)) - cost
        row[f"+{tg:.0%}/-{st:.1%}"] = {"낙관_평균": float(best.mean()), "비관_평균": float(worst.mean()),
                                       "둘다닿음": float(both.mean()), "목표만": float((hit_t & ~hit_s).mean()),
                                       "손절만": float((hit_s & ~hit_t).mean())}
    out[nm] = row
print(json.dumps(out, ensure_ascii=False, indent=1))
