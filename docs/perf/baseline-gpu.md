# Rivet speed: baseline-gpu

`scripts/perf.sh --save baseline-gpu` at 2676cb4, gpu renderer, 32 CPUs, 0 app launches.
Fixtures only (nested headless shell, scratch HOME, fake backends).

| metric | value | what |
|---|---|---|
| scroll_fps | 58.9 | frames shown a second, steady scroll (300 updates; more is better) |
| scroll_gap_ms | 16.8 | gap between two of those frames, 95th percentile |
| scroll_first_ms | 17.6 | one wheel click to the first new frame, median |
| scroll_app_ticks | 4.3 | CPU ticks a second while scrolling, app (100 = one core) |
| scroll_web_ticks | 8.3 | same, WebKit's web process |
