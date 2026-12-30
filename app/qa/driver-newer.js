/* Driver for qa-e2e.sh, scenario "newer" (2026-12-27 j): newer code on disk, Restart Rivet.
 * The app runs from a scratch git checkout (a copy of this tree, one commit). On "want commit"
 * qa-e2e.sh commits a change to its page and its Python there, like a merge under an open window.
 *   1. Preferences and the menu name version and start time; no line while the code is the same
 *   2. the commit, then focus -> the line, light + dark; the window still names what it loaded
 *   3. (2026-12-27 r) while an Other software row updates the button is never dead: it reads "Restart when it
 *      is done"; pressed, the line says Rivet restarts when the update is done and offers "Do not restart";
 *      that takes it back; a stale restartApp without when_done is still refused
 *   4. pressed again: a REAL restart, by itself, once the update has ended (the run is not cut off). This same driver then runs in the new process (it sees the new
 *      page's window.__newer) and checks the version, the line gone and the list on screen.
 * "newer-died" (2026-12-30 d): the same until the line is there, then the page's own process ends with nothing
 *      running. A page loaded again would be the newer page in the older window, so Rivet restarts by itself
 *      instead; the new process is checked as in 4. */
(function () {
  const log = (m) => console.log('[QA] newer: ' + m);
  const q = (s) => document.querySelector(s);
  const txt = (s) => ((q(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (o) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(o));
  const DIED = SCENARIO === 'newer-died';
  const shot = (name) => post({ cmd: 'qaShot', name: DIED ? name.replace(/^newer-/, 'newer-died-') : name });
  const expect = (what, ok, got) => log((ok ? 'PASS ' : 'FAIL ') + what + (ok ? '' : ' (got: ' + got + ')'));
  const click = (s) => { const e = q(s); if (e) e.click(); return !!e; };
  const btn = () => q('[data-action="restart-app"]');
  const list = () => window.rivet.state.view === 'updates' && window.rivet.state.version;
  const V1 = /^0\.\d+\.\d+\.1 \([0-9a-f]{7}\)$/, V2 = /^0\.\d+\.\d+\.2 \([0-9a-f]{7}\)$/;
  const NOTE = /^Rivet 0\.\d+\.\d+\.\d+ \([0-9a-f]{7}\) · opened (today )?\d\d:\d\d$/;
  const steps = [];
  let closed = false;             // newer-died: the rest of part one is not walked
  const until = (what, pred, fn, ms) => { if (!closed) steps.push({ what, pred, fn, ms: ms || 10000 }); };
  const pause = (ms) => { let t = 0; until('pause', () => (t = t || Date.now()) && Date.now() - t >= ms, null, ms + 2000); };
  const snap = (name) => { pause(500); until('shot', () => true, () => shot(name)); pause(2500); };
  if (!window.__newer) {
    until('the list', list, () => {
      expect('version of the one commit', V1.test(window.rivet.state.version.text), window.rivet.state.version.text);
      expect('no line while the code is the same', !q('.newer-line'), txt('.newer-line'));
      click('[data-action="open-settings"]');
      expect('Preferences names it: ' + txt('.modal-h .ver-note'), NOTE.test(txt('.modal-h .ver-note')), txt('.modal-h'));
    });
    snap('newer-1-preferences-light');
    until('menu', () => true, () => {
      click('[data-action="close-modal"]'); click('#menu-btn');
      expect('the menu names it', !q('#menu-version').hidden && NOTE.test(txt('#menu-version')), txt('#menu-version'));
    });
    snap('newer-2-menu-light');
    until('commit', () => true, () => { click('#menu-btn'); log('want commit'); });
    pause(1500);
    until('focus', () => true, () => { expect('nothing before the window is looked at', !q('.newer-line'), txt('.newer-line')); post({ cmd: 'qaFocus' }); });
    const num = (t) => String(t || '').split(' ')[0], line = () => txt('.newer-line'), ver = () => window.rivet.state.version;
    const ruff = () => window.rivet.state.ewRuns['uv:ruff'];
    until('the line', () => q('.newer-line'), () => {
      const v = ver();
      log('line: "' + line() + '"');
      expect('names both versions', V1.test(v.text) && V2.test(v.disk.text), JSON.stringify(v));
      expect('one sentence: installed, and what this window still runs', line().startsWith(`Rivet ${num(v.disk.text)} is installed. This window still runs ${num(v.text)}.`), line());
      expect('Restart Rivet can be pressed', btn() && !btn().disabled && btn().textContent === 'Restart Rivet', line());
      expect('the whole versions are in the tooltip', q('.newer-line').title.includes(v.disk.text) && q('.newer-line').title.includes(v.text), q('.newer-line').title);
    });
    snap('newer-3-line-light');
    if (DIED) {
      until('nothing runs', () => !window.rivet.state.checking, null, 15000);
      pause(1500);
      until('the page ends', () => true, () => { log('the page ends now: newer code on disk, nothing running'); post({ cmd: 'qaPageDies' }); });
      until('this process to go away: Rivet restarts instead of loading the newer page into the old window', () => false, null, 25000);
      closed = true;
    }
    until('dark', () => true, () => click('#theme-btn'));
    snap('newer-4-line-dark');
    until('update a row', () => true, () => expect('an Other software update starts', click('.ew-row[data-id="uv:ruff"] [data-action="ew-update"]'), 'no button'));
    until('the button waits with you', () => btn() && /waits/.test(q('.newer-line').className), () => {
      expect('never a dead button: "Restart when it is done"', !btn().disabled && btn().textContent === 'Restart when it is done', btn().textContent);
      expect('the line says why', /This window still runs \S+ An update is running\.$/.test(line().replace(btn().textContent, '').trim()), line());
      shot('newer-5-waits-dark');
      post({ cmd: 'restartApp' });                 // a stale click without when_done is still refused
    });
    until('refused', () => /did not restart/.test(txt('.toast')), () => { log('toast: "' + txt('.toast') + '"'); click('[data-action="restart-app"]'); });
    until('queued', () => ver().queued && q('.newer-line.queued'), () => {
      log('line: "' + line() + '"');
      expect('it says so, and what it becomes', line().startsWith(`Rivet restarts when the update is done. It becomes ${num(ver().disk.text)}.`), line());
      expect('one button: Do not restart', txt('.newer-line .btn') === 'Do not restart' && !btn(), txt('.newer-line .btn'));
      expect('the update is still running, untouched', ruff() && ruff().phase === 'running', JSON.stringify(ruff()));
      shot('newer-6-queued-dark');
    });
    pause(700);
    until('light', () => true, () => click('#theme-btn'));
    pause(300);
    until('shot', () => true, () => shot('newer-6-queued-light'));
    pause(700);
    until('take it back', () => true, () => click('[data-action="restart-cancel"]'));
    until('not queued', () => !ver().queued && btn(), () => {
      expect('Do not restart: the line is as before, the update still runs', btn().textContent === 'Restart when it is done' && ruff() && ruff().phase === 'running', line());
      shot('newer-5-waits-light');
    });
    pause(700);
    until('dark again', () => true, () => { click('#theme-btn'); log('pressing Restart when it is done'); click('[data-action="restart-app"]'); });
    until('queued again', () => ver().queued, () => expect('queued again, and still this process', ruff() && ruff().phase === 'running', line()));
    until('this process to go away by itself, when the update has ended', () => false, null, 25000);
  } else {
    // newer-died: had a check been running, the newer page is loaded into the old window first and the restart follows
    until('the list again', () => list() && (!DIED || V2.test(window.rivet.state.version.text)), () => {
      const v = window.rivet.state.version;
      expect('the new window runs the new commit: ' + v.text, V2.test(v.text), v.text);
      expect('the line is gone', !v.disk && !q('.newer-line'), txt('.newer-line'));
      click('[data-action="open-settings"]');
    });
    snap('newer-5-restarted-dark');
    until('done', () => true, () => log('DRIVER DONE'));
  }
  let i = 0, at = Date.now();
  const iv = setInterval(() => {
    const s = steps[i];
    if (!s) { clearInterval(iv); return; }
    if (s.pred()) { if (s.fn) s.fn(); i++; at = Date.now(); }
    else if (Date.now() - at > s.ms) { clearInterval(iv); log('FAIL waited too long for: ' + s.what); log('DRIVER FAILED'); }
  }, 50);
})();
