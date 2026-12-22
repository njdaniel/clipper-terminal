# Review: CEF harness changes to spikes/00c/harness (stage 2, 365367e)

Reviewer: Claude (independent of the author, Codex). 2026-12-21. Scope: the diff of `spikes/00c/harness` from
b8984b3 to 365367e (hctl, memreport, memsample, perf, soak, tests, vdesk.sh). Tests on this branch:
test_memreport 31/31, test_perf_rules 7/7, test_backtest_spec, test_blank, test_memsample_runtime all pass.

**Verdict: fit to merge into spike/00c-display after R1 and R2.** The WebKit default path is unchanged: every new
behaviour is behind `--runtime cef` or `--vdesk-diagnostic`, the non-detailed memsample branch keeps the old
fields and sampling cost, perf/soak verdict output is unchanged without `--vdesk-diagnostic`, and diagnostic runs
refuse to start unless DISPLAY is :90-:99 and matches the vdesk's `run/display` file.

| # | Severity | Finding |
|---|---|---|
| R1 | must | `vdesk.sh` conflicts with the hardened version on spike/00c-display (1d50328: per-launch token, refusal of the live bus, readiness checks). Re-apply the `-auth` option on top of it, not the other way round. |
| R2 | should | `VDESK_USE_XAUTH=1` hands the user's real `$XAUTHORITY` to Xvfb. Xvfb accepts every cookie in the file, so any client holding the real desktop's cookie can also connect to the vdesk. It's the same user, so not a privilege boundary, but it ties the vdesk to the real session's credentials. Generate a private cookie per vdesk instead (`xauth -f $B/run/Xauthority add $DISP . $(mcookie)`, export `XAUTHORITY` to `vrun.sh`). |
| R3 | nit | `cef_kind` classifies zygote-forked children by thread names, which appear over time: a renderer sampled early can land in `zygote`/`unknown`. Per-kind CEF numbers are therefore approximate; totals are not affected. Say so in the report. |
| R4 | nit | `stop_diagnostic` reports CEF helpers under `webkit_left_after_10s`. Rename it or add a runtime-neutral alias. |
| R5 | note | `--window-churn-only` is a fixed per-cycle sequence, not the D27 workload. It's correctly labelled diagnostic everywhere; keep it out of check 10. |
