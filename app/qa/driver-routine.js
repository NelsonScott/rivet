/* Driver for qa-e2e.sh other-machines-routine (2026-12-27 s). It reads the page's DATA (window.rivet.state.doc,
 * what the bridge pushed), not its look: the answer about routine work goes in through the bridge, a check
 * follows, and the routine run that check starts by itself (the REAL rivet-apply --routine through
 * fixtures/fake_ssh.py) arrives here as `working` and then `changed`. Then "Keep it", and the answer taken back. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s);
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const doc = () => (window.rivet.state || {}).doc;
  const mac = () => ((doc() && doc().elsewhere && doc().elsewhere.machines) || []).find(m => m.id === 'laptop');
  const brew = () => doc().elsewhere.items.find(i => i.id === 'machine:laptop:brew');
  const rar = () => (brew().members || []).find(p => p.name === 'rar');
  let bad = 0, wait = 0; const t0 = Date.now(), steps = [], seen = [];
  const check = (c, what) => { if (!c) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const show = () => { const l = q('#list'), e = q('.ew-row[data-id="machine:laptop:brew"]'); if (l && e) l.scrollTop += e.getBoundingClientRect().top - l.getBoundingClientRect().top - 90; };
  const shot = (name) => { then(show, 2); then(() => post({ cmd: 'qaShot', name: name + '-' + theme() }), 6); };
  const both = (name) => { shot(name); then(() => q('#theme-btn').click(), 5); shot(name); then(() => q('#theme-btn').click(), 5); };

  until(mac, 'the list is up', () => {
    check(mac().routine === 'ask' && Array.isArray(mac().changed) && !mac().changed.length && !mac().working, 'nobody was asked yet, nothing was done');
    check(brew().risk === 'green' && brew().action === 'update', 'Homebrew has routine updates');
    post({ cmd: 'machineRoutine', id: 'laptop', on: true });
  });
  until(() => mac().routine === 'on', 'the yes is stored and back in the page', () => {
    check(brew().status === 'ok' && !mac().working, 'the yes itself starts nothing');
    post({ cmd: 'refresh' });
  });
  until(() => mac() && mac().working, 'after the check a routine run shows as working', () => log('working: ' + JSON.stringify(mac().working)));
  shot('routine-working');
  until(() => { const w = mac().working; if (w && (!seen.length || seen[seen.length - 1].done !== w.done)) seen.push(w); return !w && mac().changed.length; }, 'it ends', () => {
    log('seen: ' + seen.map(w => w.text + ' ' + w.done + '/' + w.of).join(' | '));
    mac().changed.forEach(c => log('changed: ' + c.kind + ': ' + c.text));
    const kinds = mac().changed.map(c => c.kind).join(',');
    check(kinds === 'updated,fixed,checked,left', 'updated, fixed, checked, left (' + kinds + ')');
    check(/^8 packages: gh 2\.74\.0 → 2\.83\.1, /.test(mac().changed[0].text), 'which packages, from and to');
    check(mac().changed[1].text === 'restarted postgresql@17', 'what the update stopped was started again');
    check(/^rar: Homebrew no longer offers it/.test(mac().changed[3].text) && !!rar(), 'the dropped app is said and still in the list');
    check(!brew().can_fix && brew().last_run && /^Updated 8 packages on MacBook, then restarted postgresql@17/.test(brew().last_run.note), 'the row: one sentence, no Fix it (' + (brew().last_run || {}).note + ')');
  });
  both('routine-done');
  then(() => { check(rar() && !!rar().remove && !rar().kept, 'rar is a question: remove it?'); post({ cmd: 'machineKeep', id: 'laptop', package: 'cask:rar' }); });
  until(() => rar() && rar().kept, 'Keep it is back in the page', () => {
    check(brew().status === 'kept' && !brew().count && !rar().remove && !brew().action, 'left alone: in no count, no button');
  });
  both('routine-kept');
  then(() => post({ cmd: 'machineRoutine', id: 'laptop', on: false }));
  until(() => mac().routine === 'off', 'and the answer can be taken back', () => check(mac().changed.length === 4, 'what was done is still told'));

  const tick = setInterval(() => {
    if (Date.now() - t0 > 80000) { clearInterval(tick); log('DRIVER TIMEOUT at ' + (steps[0] ? steps[0][2] || 'a step' : 'the end')); return; }
    if (wait-- > 0) return;
    const s = steps[0];
    if (!s) { clearInterval(tick); log(bad ? 'DRIVER FAILED (' + bad + ')' : 'DRIVER DONE'); return; }
    let r;
    try { r = s[0](); } catch (e) { bad++; log('CHECK FAILED: ' + e); }
    if (r === 'again') return;
    if (s[2]) log('ok: ' + s[2]);
    steps.shift(); wait = s[1];
  }, 100);
})();
