/* Driver for qa-e2e.sh, scenario "triage-late" (2026-12-24): the REAL rivet-collect on
 * qa/triage-late.json, with backend/fixtures/fake_triage_claude.py taking 6 s to answer.
 *   1. press Check again: the new list shows, with the rules' own words, while claude thinks
 *   2. untick curl and open nano meanwhile
 *   3. the model answers: rows turn amber in place; the tick, the open row and the scroll stay */
(function () {
  const S = 'triage-late';
  const log = (m) => console.log('[QA] ' + S + ': ' + m);
  const q = (s) => document.querySelector(s);
  const text = (e) => ((e || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const shot = (name) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify({ cmd: 'qaShot', name }));
  const expect = (what, ok, got) => log((ok ? 'PASS ' : 'FAIL ') + what + (ok ? '' : ' (got: ' + got + ')'));
  const R = () => window.rivet.state;
  const items = () => ((R().doc || {}).groups || []).reduce((a, g) => a.concat(g.items), []);
  const it = (n) => items().find(i => i.id === 'dnf:' + n);
  const row = (n) => [...document.querySelectorAll('.row')].find(r => text(r.querySelector('.name')).startsWith(n));
  const t0 = Date.now();
  let stage = 0, wait = 4, shown = 0;
  const iv = setInterval(() => {
    if (wait > 0) { wait--; return; }
    if (Date.now() - t0 > 40000) { log('FAIL timeout at stage ' + stage); log('DRIVER TIMEOUT'); clearInterval(iv); return; }
    if (stage === 0) {
      if (!q('[data-action="check-now"]')) return;
      q('[data-action="check-now"]').click(); stage = 1;
    } else if (stage === 1) {
      if (!it('curl') || items().length !== 3 || R().doc.status !== 'ok') return;
      shown = Date.now();
      expect('the list is on screen and not "checking"', R().view === 'updates' && !R().checking && !!row('curl'), R().view);
      expect('with the rules\' words, no model yet', items().every(i => !/^Model:/.test(i.verdict) && i.reasoning), items().map(i => i.verdict).join(' | '));
      expect('tree is green', it('tree').risk === 'green', it('tree').risk);
      row('curl').querySelector('.cb').click();
      row('nano').click();
      expect('curl unticked', !R().selected.has('dnf:curl'), 'ticked');
      wait = 2; stage = 2;
    } else if (stage === 2) {
      shot(S + '-1-first-list'); stage = 3;
    } else if (stage === 3) {
      if (!/^Model:/.test(it('tree').verdict)) return;
      log('the model\'s words came ' + ((Date.now() - shown) / 1000).toFixed(1) + ' s after the list');
      expect('that is well after the list', Date.now() - shown > 3000, Date.now() - shown);
      expect('every row has the model\'s line', items().every(i => /^Model:/.test(i.verdict)), items().map(i => i.verdict).join(' | '));
      expect('tree turned yellow, on screen too', it('tree').risk === 'yellow' && !!row('tree') && !row('tree').classList.contains('routine'), it('tree').risk);
      expect('curl is still unticked, the others ticked', !R().selected.has('dnf:curl') && R().selected.has('dnf:nano') && R().selected.has('dnf:tree'), [...R().selected].join());
      expect('nano is still open', !!row('nano') && row('nano').classList.contains('open'), 'closed');
      expect('no error, no loading screen', R().view === 'updates' && !R().error, R().view + ' ' + R().error);
      wait = 2; stage = 4;
    } else if (stage === 4) {
      shot(S + '-2-model-answered'); wait = 3; stage = 5;
    } else if (stage === 5) {
      const th = q('#theme-btn'); th.click(); wait = 3; stage = 6;
    } else if (stage === 6) {
      shot(S + '-3-other-theme'); wait = 3; stage = 7;
    } else { clearInterval(iv); log('DRIVER DONE'); }
  }, 300);
})();
