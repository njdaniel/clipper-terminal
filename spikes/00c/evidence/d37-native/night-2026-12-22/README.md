# D37 native check, night of 2026-12-22

Shell built from `spike/d37-charting` after the label fixes (sha256 in `clipper-shell.sha256`), on an Xvfb virtual
desktop (software rendering). Synthetic data only. Scripts: `spikes/00c/harness/d37_native3.sh` and
`NEWDRAW=1 spikes/00c/harness/d37_fps_split.sh … 4`.

- `1-drawings.png`: SYNM 1d. Vertical line, Fib retracement with level labels, a small Fib with its labels hidden
  (levels closer than 13 px), parallel channel, long/short position (R:R 2.00) and a note at the right edge, all
  created through the CLI. The note's `<b>` shows as text. Labels stay inside the pane (the first native run cut them
  off at the edge, and a zoomed-out Fib piled its labels up; both fixed before this run).
- `2-sessions-synu.png`: SYNU 5m with session VWAP: extended hours shaded, session breaks dashed, VWAP resetting at
  each session.
- `summary.txt` and `new-drawings.png`: pan/zoom over 10,000 1m bars, plain and with the five new drawings, four
  interleaved rounds. The drawings cost nothing measurable (median 29.4 FPS with them, 26.3 without; p5 20.4 against
  20.6). Both are below the 30 FPS floor because host load ran 16 to 27 from other jobs on the workstation; the same
  plain chart measured 37 / 28.6 FPS at lower load earlier today. Not a D26 result.
