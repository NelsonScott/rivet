/* Driver for qa-e2e.sh, scenario "newer" (2026-12-27 j): newer code on disk, Restart Rivet.
 * The app runs from a scratch git checkout (a copy of this tree, one commit). On "want commit"
 * qa-e2e.sh commits a change to its page and its Python there, like a merge under an open window.
 *   1. Preferences and the menu name version and start time; no line while the code is the same
 *   2. the commit, then focus -> the line, light + dark; the window still names what it loaded
 *   3. while an Other software row updates: the button waits and says why; afterwards it is back
 *   4. Restart Rivet: a REAL restart. This same driver then runs in the new process (it sees the new
 *      page's window.__newer) and checks the version, the line gone and the list on screen. */
(function () {
  const log = (m) => console.log('[QA] newer: ' + m);
  const q = (s) => document.querySelector(s);
  const txt = (s) => ((q(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (o) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(o));
  const shot = (name) => post({ cmd: 'qaShot', name });
  const expect = (what, ok, got) => log((ok ? 'PASS ' : 'FAIL ') + what + (ok ? '' : ' (got: ' + got + ')'));
  const click = (s) => { const e = q(s); if (e) e.click(); return !!e; };
  const btn = () => q('[data-action="restart-app"]');
  const list = () => window.rivet.state.view === 'updates' && window.rivet.state.version;
  const V1 = /^0\.\d+\.\d+\.1 \([0-9a-f]{7}\)$/, V2 = /^0\.\d+\.\d+\.2 \([0-9a-f]{7}\)$/;
  const NOTE = /^Rivet 0\.\d+\.\d+\.\d+ \([0-9a-f]{7}\) · opened \d\d:\d\d$/;
  const steps = [];
  const until = (what, pred, fn, ms) => steps.push({ what, pred, fn, ms: ms || 10000 });
  const pause = (ms) => { let t = 0; steps.push({ what: 'pause', pred: () => (t = t || Date.now()) && Date.now() - t >= ms, ms: ms + 2000 }); };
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
    until('the line', () => q('.newer-line'), () => {
      const v = window.rivet.state.version;
      log('line: "' + txt('.newer-line') + '"');
      expect('names both versions', V1.test(v.text) && V2.test(v.disk.text) && txt('.newer-line').includes(v.disk.text) && txt('.newer-line').includes(v.text), JSON.stringify(v));
      expect('Restart Rivet can be pressed', btn() && !btn().disabled, txt('.newer-line'));
    });
    snap('newer-3-line-light');
    until('dark', () => true, () => click('#theme-btn'));
    snap('newer-4-line-dark');
    until('update a row', () => true, () => expect('an Other software update starts', click('.ew-row[data-id="uv:ruff"] [data-action="ew-update"]'), 'no button'));
    until('waits', () => btn() && btn().disabled, () => {
      expect('the line says why', /Restart waits: an update is running\./.test(txt('.newer-line')), txt('.newer-line'));
      post({ cmd: 'restartApp' });                 // a stale click that gets through anyway
    });
    until('refused', () => /did not restart/.test(txt('.toast')), () => log('toast: "' + txt('.toast') + '"'));
    until('ready again', () => btn() && !btn().disabled, () => {
      expect('pressable again after the update', !/Restart waits/.test(txt('.newer-line')), txt('.newer-line'));
      log('clicking Restart Rivet'); click('[data-action="restart-app"]');
      expect('says it is restarting', txt('[data-action="restart-app"]') === 'Restarting…', txt('.newer-line'));
    }, 20000);
    until('this process to go away', () => false, null, 15000);
  } else {
    until('the list again', list, () => {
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
