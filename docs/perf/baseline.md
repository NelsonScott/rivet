# Rivet speed: baseline

`scripts/perf.sh --save baseline` at 0a8deb0, software renderer, 32 CPUs, 5 app launches.
Fixtures only (nested headless shell, scratch HOME, fake backends).

| metric | value | what |
|---|---|---|
| start_page_ms | 558.0 | launcher started to page loaded, median |
| start_page_first_ms | 584.0 | same, first launch of the run |
| start_list_ms | 614.0 | launcher started to list on screen, median |
| start_list_first_ms | 640.0 | same, first launch of the run |
| page_list_ms | 110.0 | page navigation start to list on screen |
| render300_ms | 10.0 | render a 300-update day |
| accordion300_ms | 20.0 | open the routine accordion (300 updates) |
| click300_ms | 23.0 | one checkbox click (300 updates) |
| filter300_ms | 2.0 | one filter keystroke (300 updates) |
| rss_mb | 216.0 | app + WebKit processes, Pss, list up |
| idle_ticks | 0.0 | CPU ticks in 3 s, idle window (100 = one core) |
| after_run_ticks | 32.0 | CPU ticks in the 8 s after a run's Done |
| collect_fixture_ms | 130.0 | rivet-collect on a fixture |
| steam_check_ms | 35.0 | Steam-only re-check (every window focus) |
| scroll_fps | 60.0 | frames shown a second, steady scroll (300 updates; more is better) |
| scroll_gap_ms | 16.8 | gap between two of those frames, 95th percentile |
| scroll_first_ms | 17.6 | one wheel click to the first new frame, median |
| scroll_app_ticks | 56.2 | CPU ticks a second while scrolling, app (100 = one core) |
| scroll_web_ticks | 145.3 | same, WebKit's web process |
| ui_bytes | 255958 | app.js + style.css + index.html |
