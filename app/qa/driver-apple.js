/* Driver for qa-e2e.sh other-machines-apple (2026-12-27 k): Apple's own updates on a Mac.
 * Command Line Tools (no restart): Update, the password box, the run in the row, updated.
 * macOS itself: Install and restart, the confirmation, the run, restarting (a spinner), away at the next check, back.
 * 2026-12-27 r: in the redesigned rows (a key on both buttons, the run as the row's sentence, one quiet line while away).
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
  const row = (id) => q(`.ew-row[data-id="${id}"]`);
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

  // the redesign (2026-12-27 r): a row is a dot, a name, one sentence and one button; a run is the row's own sentence
  const run = (id) => st().ewRuns[id], hint = (id) => txt('.ew-hint', row(id)), say = (id) => row(id).dataset.say;
  const grp = () => q('.ew-group[data-group="m:laptop"]'), one = (id) => row(id).querySelectorAll('.ew-btn .btn');
  const feet = () => [...grp().querySelectorAll('.foot')].map(f => f.textContent.replace(/\s+/g, ' ').trim()).join(' | ');
  const whole = () => { const bw = [...new Set([...grp().querySelectorAll('.mg-row .ew-btn')].map(e => Math.round(e.getBoundingClientRect().width)))];
    check(bw.length <= 1 && [...grp().querySelectorAll('.mg-row .ew-btn .btn')].every(b => b.scrollWidth <= b.clientWidth + 1), 'one button column, no label cut off (' + bw + ')');
    check(!grp().querySelector('.badge, .ew-manual, .ew-run'), 'no word tag or banner'); };

  // --- Command Line Tools: no restart
  until(() => row(CLT) && row(MACOS), 'the list is up');
  then(() => {
    log('CLT: "' + hint(CLT) + '" btn=' + txt('.ew-btn .btn', row(CLT)) + ' | macOS: "' + hint(MACOS) + '" btn=' + txt('.ew-btn .btn', row(MACOS)) + ' | ' + feet());
    check(btn(CLT) && btn(CLT).textContent === 'Update…' && !!btn(CLT).querySelector('.ic-key') && one(CLT).length === 1, 'Command Line Tools: Update with the key (it asks for the Mac\'s password)');
    check(hint(CLT) === 'No restart.', 'the row says the one fact; no sentence about the password');
    check(btn(MACOS) && btn(MACOS).textContent === 'Install and restart…' && !!btn(MACOS).querySelector('.ic-key') && one(MACOS).length === 1, 'macOS: Install and restart, with the key');
    check(!/password/i.test(row(CLT).innerText + row(MACOS).innerText), 'neither row talks about passwords');
    whole();
    check(!!row(CLT).querySelector('.cb') && !row(MACOS).querySelector('.cb') && !!row(MACOS).querySelector('.cb-slot'), 'Command Line Tools can be ticked; macOS itself (it restarts the Mac) cannot');
    check(row(CLT).querySelector('.name').getBoundingClientRect().left === row(MACOS).querySelector('.name').getBoundingClientRect().left, 'their names line up');
    show(CLT);
  }, 4);
  both(shot, 'apple-rows');
  then(() => btn(CLT).click());
  then(() => check(run(CLT) && /Waiting for the password of MacBook/.test(hint(CLT)), 'one click, then the password box'), 4);
  both(win, 'apple-clt-box');
  then(() => type('qa-c4nary-pw', 'ok'));
  until(() => /Downloading Command Line Tools for Xcode: \d+%/.test(hint(CLT)), 'the download shows how far it is, in the row', () => { log('run: ' + hint(CLT)); check(!!row(CLT).querySelector('.lead .spin') && one(CLT)[0].disabled, 'a spinner, the button off'); });
  shot('apple-clt-running');
  until(() => run(CLT) && run(CLT).phase === 'done', 'it ends', () => {
    log('run: say=' + say(CLT) + ' "' + hint(CLT) + '"');
    check(say(CLT) === 'ok' && !!row(CLT).querySelector('.lead.ok svg') && /Updated Command Line Tools for Xcode to 27\.3 on MacBook\. Checked: its install history has it/.test(hint(CLT)), 'updated, and the Mac confirms it: green with a tick');
    check(!one(CLT).length, 'no button any more');
  });
  both(shot, 'apple-clt-done');

  // --- macOS itself: one confirmation, the password, the run, the restart; then the next checks
  const ask = () => q('.ew-restart-update-confirm'), go = () => ask() && ask().querySelector('[data-action="ew-go"]');
  const checkedAt = () => ((st().doc.elsewhere.machines || []).find(m => m.id === 'laptop') || {}).checked_at;
  const refresh = () => { was = checkedAt(); q('[data-action="check-now"]').click(); };
  const checked = () => checkedAt() !== was;
  let was = null;
  then(() => btn(MACOS).click());
  then(() => {
    log('confirm: ' + txt('.ew-restart-update-confirm'));
    check(go() && !run(MACOS), 'it asks first, nothing runs');
    check([/Save your work there first/, /about 10 minutes/, /login screen/].every(r => r.test(txt('.ew-restart-update-confirm'))), 'it says: restarts, how long, the login screen');
    check([...ask().querySelectorAll('.btns .btn')].map(b => b.textContent).join('|') === 'Cancel|Install and restart…' && !!go().querySelector('.ic-key') && !/password/i.test(ask().innerText), 'Cancel / Install and restart, with the key; no sentence about the password');
    show(MACOS);
  }, 4);
  both(shot, 'apple-macos-confirm');
  then(() => go().click());
  then(() => { check(run(MACOS) && /Waiting for the password of MacBook/.test(hint(MACOS)), 'then the password box'); type('qa-c4nary-pw', 'ok'); }, 4);
  until(() => /Preparing macOS 27\.3\.1: \d+%/.test(hint(MACOS)), 'it says when it prepares', () => log('run: ' + hint(MACOS)));
  shot('apple-macos-running');
  until(() => run(MACOS) && run(MACOS).phase === 'done', 'the run ends', () => {
    log('run: say=' + say(MACOS) + ' "' + hint(MACOS) + '"');
    check(say(MACOS) === '' && /MacBook is restarting to install macOS 27\.3\.1\. It is usually back in about 10 minutes/.test(hint(MACOS)), 'restarting, not failed and not updated: a plain sentence');
    check(!!row(MACOS).querySelector('.lead .spin') && !one(MACOS).length, 'a spinner where the dot was, no button');
    show(MACOS);
  });
  both(shot, 'apple-macos-restarting');
  then(refresh);
  until(() => checked() && grp() && !row(MACOS), 'the next check: it does not answer', () => {
    log('away: [' + txt('.os', grp()) + '] ' + feet());
    check(/, restarting$/.test(txt('.os', grp())), 'the header says restarting, not "not reachable"');
    check(!grp().querySelector('.mg-row') || !grp().querySelector('.mg-row .risk.red'), 'nothing red: it is not a failure');
    check(/is restarting to install macOS 27\.3\.1/.test(txt('.foot.away p', grp())) && !!grp().querySelector('.foot.away .spin'), 'one quiet line with a spinner says what it is doing');
    const l = q('#list'); if (l) l.scrollTop += grp().getBoundingClientRect().top - l.getBoundingClientRect().top - 150;
  });
  both(shot, 'apple-macos-away');
  then(refresh);
  until(() => checked() && row(MACOS) && row(MACOS).dataset.status === 'updated', 'the check after that: it is back', () => {
    log('back: ' + txt('.ver', row(MACOS)) + ' | say=' + say(MACOS) + ' "' + hint(MACOS) + '" | ' + txt('.os', grp()));
    check(/27\.3\.1/.test(txt('.ver', row(MACOS)) + txt('.os', grp())) && /nobody is logged in at MacBook yet/.test(hint(MACOS)), 'on the new version, and nobody is logged in there yet');
    check(say(MACOS) !== 'ok' && !!row(MACOS).querySelector('.lead .risk.yellow') && !one(MACOS).length, 'yellow, not a green tick: something there is still off; no button');
    whole();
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
