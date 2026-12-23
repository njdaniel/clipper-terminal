# F2 replay and everything merged, in the native shell, 2026-12-23

`spike/d37-charting` at f8af7f8 (all twelve feature branches merged), shell built with
`spikes/00b/build/build-shell22.sh` (clipper-shell sha256 `4b648c0bec12254f1cd35e8adfd55d0267216e44f940754a0f677ab9dc6d9b0c`), virtual desktop :96, synthetic data only.

## Replay (`spikes/00c/harness/d37_replay_native.sh`, XTest clicks on the virtual desktop)
Main window SYNM 1m with EMA 20 and CVD.
- `2-started.png`: Replay clicked, then a bar: the replay toolbar shows, the chart ends at 2026-11-29 12:22 UTC,
  "paused · forming bar waiting · 0 closed". **PASS**
- `2b-stepped5.png`: Step bar clicked five times: clock 12:27:00, "5 closed", 560 trades loaded. **PASS**
- `3-playing.png`: Play at 1x for about 8 s: clock 12:27:07, forming bar from 2 trades, the button reads Pause.
  **PASS**
- `4-paused.png`: Pause: clock held at 12:27:08. **PASS**
- `5-exited.png`: Exit: the toolbar is gone and the chart is back at its last bar (close 97.91, CVD 88,444, as in
  `0-start.png`). **PASS**
An earlier run's Exit click missed (the button moves right as the status text grows); only this run is kept.

## Frame rate on the same shell (`d37_fps_split.sh`, SYNM 1m, 10,000 bars, 3 rounds, host load about 25)
| setup | median FPS (runs) | p5 FPS (runs) |
|---|---|---|
| plain | 62.5 [55.6, 62.5, 62.5] | 50.0 [40, 52.6, 50] |
| five indicators | 45.5 [43.5, 50, 45.5] | 34.5 [31.2, 40, 34.5] |
Five indicators clear D26's 30 FPS p5 with everything merged (D2 1 px lines when zoomed out). Software rendering
on a loaded host; the reference-machine run is still open.
