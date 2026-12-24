# 0.0.9 two-hour soaks (virtual desktop, not the reference run)

Both runs are on an Xvfb virtual desktop on the workstation, with the 0.0.9 shell (`670f45fb`: vendored tao drain
patch, WebKit unparent workaround on by default). They are pre-checks; the D27 verdict comes from #14 on the
reference session.

## soak-2h-a (2026-12-22, morning): invalid

The shell's RSS stepped from 184 to 352 MiB at 11:49:24 and 11:57:44 (and fell back at 11:52). 11:57 coincides with
a second clipper-shell launched on the real desktop at 11:57:27 for the side-by-side view. Cause not proven. Web
pages: growth +11.3% (FAIL), trend PASS. Kept for the record only.

## soak-2h-b (2026-12-22, 13:51 to 15:52): shell and service PASS; web pages FAIL growth, no trend

First soak judged under the persistent-processes rule for web pages (f113787).

| group | steady | growth | trend |
|---|---|---|---|
| shell | 72 MiB | -8.06% PASS | PASS |
| web pages (3 persistent processes) | 771 MiB | +7.48% FAIL | PASS (projected +3.96%, Mann-Kendall z 1.09, no stepping up) |
| service | 561 MiB | +0.88% PASS | PASS |

- Web-page cycle medians: 674, 700, 675, 665, 645, 668, 662, 674, 723, 688, 724 MiB. They wander by about 80 MiB with
  no significant trend; the growth figure compares the first cycle (674) with the last (724). Release pairs (10.9)
  swing from 0.59 to 1.87 in both directions, which looks like WebKit's JavaScript heap and caches, not retention.
- **Host load was high** for this run: 1-minute load average mean 9.2, max 37.5 (the A/B run before it, browser
  and unit tests on the D37 branch, and other use of the workstation). Frame rates held (chart-1 median 62.5 FPS at
  load 24).
- **Verdicts as the rules stand:** 10.8 FAIL and 10.9 FAIL on web pages; stability PASS. Not relaxed.
- **Next:** a rerun on an otherwise idle machine, then #14 on the reference session. If web pages still fail growth
  with no trend, the growth rule (single first-to-last comparison) needs a maintainer ruling, like the trend rule.

## soak-2h-c (2026-12-22, 21:28 to 23:28): shell and service PASS; web pages FAIL growth again, no trend

Same shell and rules as soak-2h-b; meant as the idle-machine rerun, but the machine was not idle.

| group | steady | growth | trend |
|---|---|---|---|
| shell | 76 MiB | -1.48% PASS | PASS |
| web pages (3 persistent processes) | 789 MiB | +6.37% FAIL | PASS (projected +4.97%, Mann-Kendall z 1.09, no stepping up) |
| service | 561 MiB | +0.65% PASS | PASS |

- Web-page cycle medians: 638, 695, 672, 671, 642, 657, 712, 674, 735, 667, 679 MiB. As in soak-2h-b they wander by
  about 95 MiB with no significant trend; growth compares the first cycle (638) with the last (679). Release pairs
  (10.9) swing from 0.62 to 1.37 both ways; 4 of 11 judged pairs fail the ratio, then fall back in the next cycle.
- **Host load was high again:** 1-minute load average median 10.5, max 30.6, min 5.1. This was other work on the
  workstation (Go builds and tests, Godot jobs, a Codex session), not this spike; I ran only light unit tests
  (niced) and one 0.3 s Nautilus backtest during it. The chart held a median 62.5 FPS; the worst 5th percentile was
  23.8 FPS, at a load spike.
- **Verdicts as the rules stand:** 10.8 FAIL and 10.9 FAIL on web pages; stability PASS. Not relaxed.
- **Two soaks in a row now agree:** shell and service flat; web pages noisy around 640 to 750 MiB with no trend, and
  the first-to-last growth check lands at +6 to +7.5% on that noise. A truly idle run may not be possible on this
  workstation while it is in use, so the useful next step is a maintainer ruling on the growth rule (for example,
  judge growth on the median of the last three cycles against the first three, or let a PASS trend decide when growth
  is within the noise), and then #14 on the reference session.

## Re-judged 2026-12-23: growth on the last three cycles, and D27's 15-minute warm-up

**Maintainer decision (2026-12-23): judge growth on the last three cycles.** 10.8 growth is now the median of the
last three cycle medians against the first cycle after warm-up (D27's post-warm-up level), not the last cycle alone.
`memreport.py` and its tests are updated (37/37; two new cases: one high final cycle passes, a rise held over the
last three cycles fails).

**A harness error found while re-judging:** both soaks above were reported with `--warmup 60` (passed by the wrapper
script used to launch them), not D27's 15-minute warm-up (`memreport.py`'s default, which `soak.py` uses). The first
cycle then started at the run's beginning, while caches were still filling, and its low median set the level.

| soak | warm-up | first judged cycle | growth, old rule (last cycle) | growth, new rule (last three) | trend |
|---|---|---|---|---|---|
| soak-2h-b | 60 s (as reported) | 658 MiB | +7.48% | +7.32% | PASS |
| soak-2h-b | 15 min (D27) | 683 MiB | +3.43% | +3.27% PASS | PASS (projected +4.21%) |
| soak-2h-c | 60 s (as reported) | 638 MiB | +6.37% | +6.37% | PASS |
| soak-2h-c | 15 min (D27) | 695 MiB | −2.32% | −2.32% PASS | PASS (projected +1.21%) |

The verdicts that count are the D27 rows (`report-d27-warmup.json`/`.txt` in each soak's folder; the original
`report.*` files are kept). **10.8: PASS for both soaks** (shell, web pages on the persistent processes, service).
The warm-up, not the new rule, decides these two runs; the new rule protects later runs from one noisy final cycle.
**10.9 still FAILS on web pages:** 2 of 10 judged release pairs in soak-2h-b (1.87, 1.22) and 3 of 10 in soak-2h-c
(1.37, 1.15, 1.16) are over 1.10; each falls back by the next cycle. Shell and service pairs all pass. Stability
PASS. These remain virtual-desktop pre-checks; the D27 verdict comes from #14 on the reference session.
