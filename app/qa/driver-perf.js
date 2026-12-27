/* Driver for scripts/perf.sh: runs inside the real WebKit page (RIVET_QA_JS) and prints
 * "[PERF] key=value" lines. No checks: scripts/perf.sh turns the lines into docs/perf numbers.
 *   list_ms            navigation start -> the updates list is on screen (page-side start-up)
 *   render300_ms       a 300-update state pushed and laid out (median of 7)
 *   accordion300_ms    the routine accordion of that day opened (median of 7 opens)
 *   click300_ms        one checkbox click on that day, re-render included (median of 7)
 *   filter300_ms       one keystroke in the filter box on that day (median of 7), when there is one
 * SCENARIO "scroll": puts the 300-update day up with the accordion open, says SCROLL READY and then only
 * reports where each scroll came to rest ("scrolled=<px>"); app/qa/scroll-wheel.py turns the wheel.
 * SCROLL_SLOW_MS (set by scripts/perf.sh from RIVET_PERF_SLOW): the same page made slow on purpose, a
 * wheel handler that blocks that long, to prove the numbers react. */
(function () {
  const out = (k, v) => console.log('[PERF] ' + k + '=' + v);
  const q = (s) => document.querySelector(s);
  const qa = (s) => [...document.querySelectorAll(s)];
  const med = (a) => { const s = a.slice().sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
  const timed = (fn) => { const a = performance.now(); fn(); void document.body.offsetHeight; return performance.now() - a; };
  const clone = () => JSON.parse(JSON.stringify(window.rivet.state.doc));
  const push = (d) => window.rivet.receive({ type: 'state', state: d });
  function day300() {
    const base = clone();
    const dnf = { id: 'dnf', title: 'System', subtitle: 'dnf', items: [] };
    for (let n = 0; n < 300; n++) {
      const name = 'pkg' + String(n).padStart(3, '0') + (n % 3 ? '-libs' : '');
      dnf.items.push({ id: 'dnf:' + name, source: 'dnf', name, display_name: name, from: '1.0-1.fc44', to: '1.1-1.fc44', size_bytes: 120000 + n,
        ref: name + '-1.1-1.fc44.x86_64', risk: n % 3 ? 'green' : 'yellow', badge: null, verdict: 'Routine bug fix release.',
        reasoning: 'Bug fixes only, per the changelog.', notes_excerpt: '- fix a crash\n- update translations', notes_url: null,
        advisory: { id: 'FEDORA-2026-' + (100000 + n), type: 'bugfix', severity: null }, requires_reboot: false, blocked_by: null, selected_default: true });
    }
    base.groups = [dnf].concat(base.groups.filter(g => g.id === 'held'));
    base.summary = { total: 300, total_bytes: dnf.items.reduce((a, i) => a + i.size_bytes, 0) };
    base.flags = Object.assign({}, base.flags, { flatpak_remote_errors: [] });
    return base;
  }
  const t0 = Date.now();
  let stage = 0, wait = 0;
  let listed = false;     // looked for every 5 ms: the 200 ms step below would round the start-up time
  (function first() { if (q('[data-action="update-now"]')) { out('list_ms', performance.now().toFixed(0)); listed = true; } else setTimeout(first, 5); })();
  const iv = setInterval(() => {
    if (wait > 0) { wait--; return; }
    if (Date.now() - t0 > 40000) { clearInterval(iv); console.log('[PERF] DRIVER TIMEOUT at stage ' + stage); return; }
    if (stage === 0 && listed && SCENARIO === 'scroll') {
      clearInterval(iv); push(day300());
      if (!q('.routine-body') && q('.row.routine')) q('.row.routine').click();
      let rest = null;
      document.addEventListener('scroll', (e) => { clearTimeout(rest); rest = setTimeout(() => out('scrolled', e.target.scrollTop), 250); }, { capture: true, passive: true });
      if (SCROLL_SLOW_MS) document.addEventListener('wheel', () => { const a = performance.now(); while (performance.now() - a < SCROLL_SLOW_MS); }, { passive: false });
      out('rows_scroll', qa('.row').length);
      setTimeout(() => console.log('[PERF] SCROLL READY'), 1000);
    } else if (stage === 0 && listed) {
      out('rows_sample', qa('.row').length);
      stage = 1; wait = 5;
    } else if (stage === 1) {
      const d = day300(), r = [];
      for (let n = 0; n < 7; n++) r.push(timed(() => push(d)));
      out('render300_ms', med(r).toFixed(1));
      out('rows300', qa('.row').length);
      stage = 2; wait = 3;
    } else if (stage === 2) {
      const r = [];
      for (let n = 0; n < 14; n++) { const el = q('.row.routine'); if (!el) break; const ms = timed(() => el.click()); if (q('.routine-body')) r.push(ms); }
      if (!q('.routine-body') && q('.row.routine')) q('.row.routine').click();
      out('accordion300_ms', r.length ? med(r).toFixed(1) : 'null');
      out('rows300_open', qa('.row').length);
      stage = 3; wait = 3;
    } else if (stage === 3) {
      const r = [];
      for (let n = 0; n < 7; n++) { const cb = q('.cb[data-action="toggle-row"]'); if (!cb) break; r.push(timed(() => cb.click())); }
      out('click300_ms', r.length ? med(r).toFixed(1) : 'null');
      const f = q('#filter') || q('input[type="search"]') || q('input[type="text"]');
      if (f) {
        const k = [];
        for (let n = 0; n < 7; n++) k.push(timed(() => { f.value = 'pkg1' + n; f.dispatchEvent(new Event('input', { bubbles: true })); }));
        f.value = ''; f.dispatchEvent(new Event('input', { bubbles: true }));
        out('filter300_ms', med(k).toFixed(1));
      } else out('filter300_ms', 'null');
      stage = 4; wait = 2;
    } else if (stage === 4) {
      clearInterval(iv); console.log('[PERF] DRIVER DONE');
    }
  }, 200);
})();
