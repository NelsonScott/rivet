/* Driver for qa-e2e.sh other-machines-apple (2026-12-27 k): Apple's own updates on a Mac.
 * Command Line Tools (no restart): Update, the password box, the run in the row, updated.
 * macOS itself: Install and restart, the confirmation, the run, RESTARTING, away at the next check, back.
 * The REAL rivet-apply with fixtures/fake_ssh.py; qa-e2e.sh checks what the "Mac" saw and that the
 * password is in no file. Light + dark. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s);
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const CLT = 'machine:laptop:su-command-line-tools-for-xcode', MACOS = 'machine:laptop:su-macos';
  const row = (id) => q(`.ew-row[data-id="${id}"]`), runOf = (id) => q(`.ew-run[data-id="${id}"]`);
  const btn = (id) => row(id) && row(id).querySelector('[data-action="ew-update"]');
  const show = (id) => { const l = q('#list') || q('.empty-held'), e = row(id); if (l && e) l.scrollTop += e.getBoundingClientRect().top - l.getBoundingClientRect().top - 150; };
  let bad = 0, wait = 0; const t0 = Date.now(), steps = [];
  const check = (c, what) => { if (!c) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const shot = (name) => then(() => post({ cmd: 'qaShot', name: name + '-' + theme() }), 6);
  const win = (name) => then(() => post({ cmd: 'qaWindow', name: name + '-' + theme() }), 12);
  const flip = () => then(() => q('#theme-btn').click(), 5);
  const both = (f, name) => { f(name); flip(); f(name); flip(); };
  const type = (text, press) => post({ cmd: 'qaPassword', text, press });

  // --- Command Line Tools: no restart
  until(() => row(CLT) && row(MACOS), 'the list is up');
  then(() => {
    log('hint: ' + txt('.ew-hint', row(CLT)));
    check(btn(CLT) && btn(CLT).textContent === 'Update' && txt('.ew-manual', row(CLT)) === '', 'Command Line Tools has Update, not "Needs you at MacBook"');
    check(/^No restart\. Rivet asks for the password of MacBook\.$/.test(txt('.ew-hint', row(CLT))), 'the row says so in one line');
    show(CLT);
  }, 4);
  both(shot, 'apple-rows');
  then(() => btn(CLT).click());
  then(() => check(/Waiting for the password of MacBook/.test(txt('.st', runOf(CLT) || document)), 'one click, then the password box'), 4);
  both(win, 'apple-clt-box');
  then(() => type('qa-c4nary-pw', 'ok'));
  until(() => /Downloading Command Line Tools for Xcode: \d+%/.test(txt('.st', runOf(CLT) || document)), 'the download shows how far it is', () => log('run: ' + txt('.st', runOf(CLT))));
  shot('apple-clt-running');
  until(() => runOf(CLT) && !runOf(CLT).classList.contains('running'), 'it ends', () => {
    log('run: [' + runOf(CLT).className + '] ' + txt('.st', runOf(CLT)));
    check(runOf(CLT).classList.contains('ok') && /Updated Command Line Tools for Xcode to 27\.3 on MacBook\. Checked: its install history has it/.test(txt('.st', runOf(CLT))), 'updated, and the Mac confirms it');
    check(!btn(CLT), 'no button any more');
  });
  both(shot, 'apple-clt-done');

  // --- macOS itself: one confirmation, the password, the run, the restart; then the next checks
  const ask = () => q('.ew-restart-update-confirm'), go = () => ask() && ask().querySelector('[data-action="ew-go"]');
  const checkedAt = () => ((st().doc.elsewhere.machines || []).find(m => m.id === 'laptop') || {}).checked_at;
  const refresh = () => { was = checkedAt(); q('[data-action="check-now"]').click(); };
  const checked = () => checkedAt() !== was;
  let was = null;
  then(() => {
    check(btn(MACOS) && btn(MACOS).textContent === 'Install and restart' && !row(MACOS).querySelector('.cb[data-action]'), 'macOS: Install and restart, and no checkbox');
    btn(MACOS).click();
  });
  then(() => {
    log('confirm: ' + txt('.ew-restart-update-confirm'));
    check(go() && !runOf(MACOS), 'it asks first, nothing runs');
    check([/Save your work there first/, /about 10 minutes/, /login screen/].every(r => r.test(txt('.ew-restart-update-confirm'))), 'it says: restarts, how long, the login screen');
    show(MACOS);
  }, 4);
  both(shot, 'apple-macos-confirm');
  then(() => go().click());
  then(() => { check(/Waiting for the password of MacBook/.test(txt('.st', runOf(MACOS) || document)), 'then the password box'); type('qa-c4nary-pw', 'ok'); }, 4);
  until(() => /Preparing macOS 27\.3\.1: \d+%/.test(txt('.st', runOf(MACOS) || document)), 'it says when it prepares', () => log('run: ' + txt('.st', runOf(MACOS))));
  shot('apple-macos-running');
  until(() => runOf(MACOS) && !runOf(MACOS).classList.contains('running'), 'the run ends', () => {
    log('run: [' + runOf(MACOS).className + '] ' + txt('.st', runOf(MACOS)));
    check(runOf(MACOS).classList.contains('skipped') && /MacBook is restarting to install macOS 27\.3\.1\. It is usually back in about 10 minutes/.test(txt('.st', runOf(MACOS))), 'restarting, not failed and not updated');
    check(txt('.badge', row(MACOS)) === 'RESTARTING' && !btn(MACOS), 'badge RESTARTING, no button');
  });
  both(shot, 'apple-macos-restarting');
  then(() => { const d = runOf(MACOS).querySelector('[data-action="ew-dismiss"]'); if (d) d.click(); refresh(); });
  const HOST = 'machine:laptop:_host';
  until(() => checked() && row(HOST), 'the next check: it does not answer', () => {
    log('away: [' + txt('.badge', row(HOST)) + '] ' + txt('.ew-hint', row(HOST)));
    check(txt('.badge', row(HOST)) === 'RESTARTING' && /is restarting to install macOS 27\.3\.1/.test(txt('.ew-hint', row(HOST))), 'still restarting, not UNREACHABLE');
    show(HOST);
  });
  both(shot, 'apple-macos-away');
  then(refresh);
  until(() => checked() && row(MACOS) && txt('.badge', row(MACOS)) === 'UPDATED', 'the check after that: it is back', () => {
    log('back: ' + txt('.ver', row(MACOS)) + ' | ' + txt('.ew-hint', row(MACOS)));
    check(/27\.3\.1/.test(txt('.ver', row(MACOS))) && /nobody is logged in at MacBook yet/.test(txt('.ew-hint', row(MACOS))), 'on the new version, and nobody is logged in there yet');
    show(MACOS);
  });
  both(shot, 'apple-macos-back');
  then(() => check(!/c4nary/.test(document.documentElement.outerHTML + JSON.stringify([st().ewRuns, st().doc])), 'the page never saw the password'));

  const timer = setInterval(() => {
    if (Date.now() - t0 > 170000) { clearInterval(timer); log('DRIVER TIMEOUT at: ' + ((steps[0] || [])[2] || 'a step')); return; }
    if (wait-- > 0) return;
    const s = steps.shift();
    if (!s) { clearInterval(timer); log(bad ? 'DRIVER FAILED (' + bad + ')' : 'DRIVER DONE'); return; }
    let r;
    try { r = s[0](); } catch (e) { bad++; log('CHECK FAILED: ' + (e.stack || e)); }
    if (r === 'again') { steps.unshift(s); wait = 1; return; }
    if (s[2]) log('ok: ' + s[2]);
    wait = s[1];
  }, 100);
})();
