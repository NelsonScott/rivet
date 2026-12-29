/* Driver for qa-e2e.sh other-machines-password (2026-12-27 h): a step on another machine that needs that
 * machine's password. Update opens Rivet's native box (not the page: the driver types into it with the
 * QA-only command qaPassword and photographs the whole window with qaWindow). Cancel runs nothing; a wrong
 * password is said in the box, which takes one more; the right one runs the update. Then the NAS row (sudo
 * there): Restart Rivet is refused while the box is open, Cancel runs nothing, the password runs it. Machine
 * rows cannot be ticked for Update now any more (2026-12-27 r). Light + dark. The REAL rivet-apply with
 * fixtures/fake_ssh.py; qa-e2e.sh checks what the "machines" saw and that the password is in no file. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s), qa = (s) => [...document.querySelectorAll(s)];
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const BREW = 'machine:laptop:brew', APT = 'machine:nas:apt';
  const row = (id) => q(`.ew-row[data-id="${id}"]`);
  const upd = (id) => row(id) && row(id).querySelector('[data-action="ew-update"]');
  const show = (id) => { const l = q('#list') || q('.empty-held'), e = row(id); if (l && e) l.scrollTop += e.getBoundingClientRect().top - l.getBoundingClientRect().top - 90; };
  let bad = 0, wait = 0; const t0 = Date.now(), steps = [];
  const check = (c, what) => { if (!c) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const shot = (name) => then(() => post({ cmd: 'qaShot', name: name + '-' + theme() }), 6);
  const win = (name) => then(() => post({ cmd: 'qaWindow', name: name + '-' + theme() }), 5);
  const flip = () => then(() => q('#theme-btn').click(), 5);
  const both = (f, name) => { f(name); flip(); f(name); flip(); };
  const type = (text, press) => post({ cmd: 'qaPassword', text, press });

  // the redesign (2026-12-27 r): no banner. A run is the row's own sentence; the key on the button says it asks
  const run = (id) => st().ewRuns[id], hint = (id) => txt('.ew-hint', row(id)), btn = (id) => row(id) && row(id).querySelector('.ew-btn .btn');
  const grp = (id) => q(`.ew-group[data-group="m:${id}"]`);
  until(() => row(BREW) && row(APT), 'the list is up');
  then(() => {
    log('Homebrew: "' + hint(BREW) + '" btn=' + txt('.ew-btn .btn', row(BREW)) + ' | apt: "' + hint(APT) + '" btn=' + txt('.ew-btn .btn', row(APT)));
    // state 2: a key and "…" on the button; no sentence about passwords
    check(!!upd(BREW) && !!upd(BREW).querySelector('.ic-key') && upd(BREW).textContent === 'Update…', 'Homebrew: Update with a key and "…"');
    check(!!upd(APT) && !!upd(APT).querySelector('.ic-key') && upd(APT).textContent === 'Update…', 'apt on the NAS: the same');
    // the routine question names passwords (it still asks before one): it is not a row's sentence
    const rowsText = (id) => Array.from(grp(id).querySelectorAll('.ew-card.machine > :not(.mg-ask)')).map(e => e.innerText).join(' ');
    check(!/password/i.test(rowsText('laptop') + rowsText('nas')), 'no sentence about passwords in either group\'s rows');
    check(/^Asks for the password of MacBook, in a box\. Used for this one run, not saved\./.test(upd(BREW).title), 'the button\'s title says what the key means');
    check(qa('.ew-group.machine .cb').length === 0, 'no tick boxes on machine rows');
    check(upd(BREW).getBoundingClientRect().width === upd(APT).getBoundingClientRect().width, 'both buttons are one width');
    show(BREW);
  }, 4);
  both(shot, 'password-row');
  then(() => upd(BREW).click());
  then(() => check(run(BREW) && run(BREW).phase === 'running' && /Waiting for the password of MacBook/.test(hint(BREW)) && !!row(BREW).querySelector('.lead .spin'), 'Update: the row waits for the password'), 4);
  both(win, 'password-box');
  then(() => type('', 'cancel'));
  until(() => !run(BREW), 'Cancel: nothing ran, the row is as before', () => { check(!!upd(BREW) && !upd(BREW).disabled, 'Update is still there'); upd(BREW).click(); });
  then(() => type('not-the-one', 'ok'), 5);
  then(() => {}, 22);                                       // the check is one ssh session of the fake, about a second
  both(win, 'password-wrong');
  then(() => { check(run(BREW) && run(BREW).phase === 'running', 'a wrong one: nothing ran, the box is still open'); type('qa-c4nary-pw', 'ok'); });
  until(() => run(BREW) && /Running installer|installer:/.test(txt(`.r-log[data-id="${BREW}"] .ew-log`)), 'the right one: the update runs, its output under the row');
  until(() => run(BREW) && run(BREW).phase === 'done', 'it ends', () => {
    log('run: say=' + row(BREW).dataset.say + ' "' + hint(BREW) + '"');
    check(row(BREW).dataset.say === 'ok' && !!row(BREW).querySelector('.lead.ok svg') && /Updated 1 package on MacBook\. Checked:/.test(hint(BREW)), 'updated, and checked afterwards: the row\'s sentence, green, with a tick');
    check(!btn(BREW) && !grp('laptop').querySelector('[data-action="ew-dismiss"]'), 'nothing left that Rivet could update there, nothing to dismiss');
    show(BREW);
  });
  both(shot, 'password-done');
  // the NAS: the same box for sudo there. While it is open Restart Rivet would throw the question away (2026-12-27 j)
  then(() => upd(APT).click());
  then(() => check(run(APT) && run(APT).phase === 'running' && /Waiting for the password of NAS/.test(hint(APT)), 'Update on the NAS waits for its password'), 5);
  both(win, 'password-box-nas');
  then(() => post({ cmd: 'restartApp' }));
  until(() => /did not restart: a password was asked for/.test((st().toast || {}).msg || ''), 'Restart Rivet is refused while the box is open', () => check(run(APT) && run(APT).phase === 'running', 'the question is still there'));
  then(() => type('', 'cancel'));
  until(() => !run(APT), 'Cancel: nothing ran on the NAS', () => { check(!!upd(APT), 'its Update is still there'); upd(APT).click(); });
  then(() => type('qa-c4nary-pw', 'ok'), 5);
  until(() => run(APT) && run(APT).phase === 'done', 'with the password the apt update runs', () => {
    log('apt run: say=' + row(APT).dataset.say + ' "' + hint(APT) + '"');
    check(row(APT).dataset.say === 'ok' && /Updated 2 packages on NAS\./.test(hint(APT)), 'both packages went in');
    show(APT);
  });
  both(shot, 'password-nas-done');
  then(() => check(!/c4nary|not-the-one/.test(document.documentElement.outerHTML + JSON.stringify([st().ewRuns, st().doc])), 'the page never saw the password'));

  const timer = setInterval(() => {
    if (Date.now() - t0 > 90000) { clearInterval(timer); log('DRIVER TIMEOUT at: ' + ((steps[0] || [])[2] || 'a step')); return; }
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
