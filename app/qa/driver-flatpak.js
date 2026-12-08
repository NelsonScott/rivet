/* Driver for qa-e2e.sh, scenario "flatpak-groups" (2026-12-07): the Flatpak section's grouping.
 * State from qa/flatpak-groups-state.py: 7 NVIDIA driver runtimes (one of them twice: user +
 * system), GNOME Platform 51 twice + its .Locale, Platform 50, Sdk 51 + its .Locale, and the
 * sample's three runtimes. Looks only: nothing is applied.
 *   1. one NVIDIA row (6 runtimes, 3 driver versions, the twin's download counted), one
 *      Platform 51 row (2 parts), one Sdk 51 row (2 parts), everything else a row of its own,
 *      no "Routine updates" fold in this section
 *   2. the NVIDIA row opens to "615.71.09 · 64-bit" members; its checkbox takes every member
 *   3. a filter that hits one member shows the group with only that member
 * Shots in both themes (whichever the scratch session starts in first). */
(function () {
  const S = (typeof SCENARIO === 'string') ? SCENARIO : 'flatpak-groups';
  const log = (m) => console.log('[QA] ' + S + ': ' + m);
  const q = (s) => document.querySelector(s);
  const qa = (s) => [...document.querySelectorAll(s)];
  const text = (e) => ((e || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const shot = (name) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify({ cmd: 'qaShot', name }));
  const expect = (what, ok, got) => log((ok ? 'PASS ' : 'FAIL ') + what + (ok ? '' : ' (got: ' + got + ')'));
  const R = () => window.rivet.state;
  const card = '.card[data-group="flatpak"]';
  const theme = () => document.documentElement.getAttribute('data-theme');
  const rowNamed = (re) => qa(card + ' > .row').find(r => re.test(text(r.querySelector('.name'))));
  const nv = () => rowNamed(/^NVIDIA driver for Flatpak apps$/);
  const nvIds = () => R().doc.groups.find(g => g.id === 'flatpak').items.filter(i => /nvidia-/.test(i.name)).map(i => i.id);
  const t0 = Date.now();
  let stage = 0, wait = 0, themes = 1;
  const iv = setInterval(() => {
    if (wait > 0) { wait--; return; }
    if (Date.now() - t0 > 70000) { log('DRIVER TIMEOUT at stage ' + stage); clearInterval(iv); return; }
    if (stage === 0) {
      if (!R().doc || !q(card)) return;
      const rows = qa(card + ' > .row');
      log('rows: ' + rows.map(r => text(r.querySelector('.hd'))).join(' | '));
      log('title: ' + text(q(card).previousElementSibling));
      expect('7 rows for 14 things (18 items with the twins)', rows.length === 7 && /14in 7 rows/.test(text(q(card).previousElementSibling)), rows.length);
      const n = nv();
      expect('one NVIDIA row: 6 runtimes, 3 driver versions', !!n && n.dataset.members === '6' && /· 6 runtimes/.test(text(n)) && /3 driver versions/.test(text(n.querySelector('.ver'))), text(n));
      expect('the NVIDIA row has its own line', /copies of the NVIDIA driver, 64-bit and 32-bit, for 3 driver versions/.test(text(n && n.querySelector('.verdict'))), text(n && n.querySelector('.verdict')));
      expect('its size counts the twin too (2.1 GB)', /^2\.1\d? GB$/.test(text(n && n.querySelector('.size'))), text(n && n.querySelector('.size')));
      const p = rowNamed(/^GNOME Application Platform version 51$/);
      expect('Platform 51 + twin + Locale is one row of 2 parts', !!p && p.dataset.members === '2' && /· 2 parts/.test(text(p)), text(p));
      expect('it speaks for the runtime, not the translations', /Refreshes the GNOME 51 Flatpak runtime/.test(text(p && p.querySelector('.verdict'))), text(p && p.querySelector('.verdict')));
      expect('Sdk 51 + Locale is one row', !!rowNamed(/^GNOME Software Development Kit version 51$/), 'missing');
      expect('Platform 50 stays its own plain row', (r => !!r && !r.classList.contains('cluster'))(rowNamed(/version 50$/)), 'missing');
      expect('no Routine fold in the Flatpak section', !q(card + ' .row.routine'), 'present');
      n.scrollIntoView({ block: 'center' }); wait = 2; stage = 1;
    } else if (stage === 1) {
      shot(S + '-' + theme()); wait = 8; stage = 2;
    } else if (stage === 2) {
      nv().querySelector('.chev-btn').click(); wait = 1; stage = 3;
    } else if (stage === 3) {
      const ms = qa(card + ' .row.cluster.list-open + .members .member');
      log('members: ' + ms.map(m => text(m.querySelector('.name'))).join(' | '));
      expect('6 members, named by driver version and bits', ms.length === 6 && text(ms[0].querySelector('.name')) === '615.71.09 · 64-bit' && text(ms[1].querySelector('.name')) === '615.71.09 · 32-bit', ms.length);
      const ids = nvIds(), all = () => ids.every(i => R().selected.has(i)), none = () => ids.every(i => !R().selected.has(i));
      expect('ticked by default', all(), 'not all');
      nv().querySelector('.cb').click();
      expect('the row checkbox unticks every NVIDIA runtime', none(), 'some left');
      nv().querySelector('.cb').click();
      expect('and ticks them again', all(), 'not all');
      qa(card + ' .members .member .cb')[1].click();
      expect('one member off = mixed', nv().querySelector('.cb').classList.contains('mixed'), nv().querySelector('.cb').className);
      shot(S + '-open-' + theme()); wait = 8; stage = 4;
    } else if (stage === 4) {
      nv().querySelector('.cb').click();          // mixed -> all on
      const s = q('#search') || q('input[type="search"]') || q('input');
      s.value = '620-73-04'; s.dispatchEvent(new Event('input', { bubbles: true })); wait = 2; stage = 5;
    } else if (stage === 5) {
      const ms = qa(card + ' .members .member');
      expect('filter "620-73-04": the NVIDIA row with its 2 matching members', !!nv() && ms.length === 2, ms.length + ' members, rows=' + qa(card + ' > .row').length);
      const s = q('#search') || q('input[type="search"]') || q('input');
      s.value = ''; s.dispatchEvent(new Event('input', { bubbles: true })); wait = 2; stage = 6;
    } else if (stage === 6) {
      if (themes++ === 2) { clearInterval(iv); log('DRIVER DONE'); return; }
      nv().querySelector('.chev-btn').click();    // close the list for the other theme's overview
      q('#theme-btn').click(); wait = 4; stage = 7;
    } else if (stage === 7) {
      nv().scrollIntoView({ block: 'center' }); wait = 2; stage = 8;
    } else if (stage === 8) {
      shot(S + '-' + theme()); wait = 8; stage = 9;
    } else if (stage === 9) {
      nv().querySelector('.chev-btn').click(); wait = 2; stage = 10;
    } else if (stage === 10) {
      shot(S + '-open-' + theme()); wait = 8; stage = 6;
    }
  }, 500);
})();
