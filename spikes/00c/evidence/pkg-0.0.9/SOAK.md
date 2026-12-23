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
