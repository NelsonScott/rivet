# Rivet speed: baseline

`scripts/perf.sh --save baseline` at b777198, software renderer, 32 CPUs, 5 app launches.
Fixtures only (nested headless shell, scratch HOME, fake backends).

| metric | value | what |
|---|---|---|
| start_page_ms | 478.0 | launcher started to page loaded, median |
| start_page_first_ms | 466.0 | same, first launch of the run |
| start_list_ms | 535.0 | launcher started to list on screen, median |
| start_list_first_ms | 535.0 | same, first launch of the run |
| page_list_ms | 106.0 | page navigation start to list on screen |
| render300_ms | 10.0 | render a 300-update day |
| accordion300_ms | 19.0 | open the routine accordion (300 updates) |
| click300_ms | 21.0 | one checkbox click (300 updates) |
| filter300_ms | 2.0 | one filter keystroke (300 updates) |
| rss_mb | 178.0 | app + WebKit processes, Pss, list up |
| idle_ticks | 0.0 | CPU ticks in 3 s, idle window (100 = one core) |
| after_run_ticks | 43.0 | CPU ticks in the 8 s after a run's Done |
| collect_fixture_ms | 140.0 | rivet-collect on a fixture |
| steam_check_ms | 36.0 | Steam-only re-check (every window focus) |
| ui_bytes | 242081 | app.js + style.css + index.html |
