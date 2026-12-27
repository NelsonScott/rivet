/* Driver for qa-e2e.sh other-machines-password (2026-12-27 h): a step on another machine that needs that
 * machine's password. Update opens Rivet's native box (not the page: the driver types into it with the
 * QA-only command qaPassword and photographs the whole window with qaWindow). Cancel runs nothing; a wrong
 * password is said in the box, which takes one more; the right one runs the update. Then the same for a row
 * ticked for Update now: Skip leaves it out, the password runs it. Light + dark. The REAL rivet-apply with
 * fixtures/fake_ssh.py; qa-e2e.sh checks what the "machines" saw and that the password is in no file. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s), qa = (s) => [...document.querySelectorAll(s)];
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const BREW = 'machine:laptop:brew', APT = 'machine:nas:apt';
  const row = (id) => q(`.ew-row[data-id="${id}"]`), runOf = (id) => q(`.ew-run[data-id="${id}"]`);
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

  until(() => row(BREW) && row(APT), 'the list is up');
  then(() => {
    check(upd(BREW) && txt('.ew-manual', row(BREW)) === '', 'Homebrew has Update again, not "Needs you at MacBook"');
    log('hint: ' + txt('.ew-hint', row(BREW)));
    check(/maccy needs the password of MacBook; Rivet asks for it\./.test(txt('.ew-hint', row(BREW))), 'the row says it will ask for the password');
    check(/^Asks for the password of MacBook first\./.test(upd(BREW).title), 'so does the button');
    show(BREW);
  }, 4);
  both(shot, 'password-row');
  then(() => upd(BREW).click());
  then(() => check(runOf(BREW) && /Waiting for the password of MacBook/.test(txt('.st', runOf(BREW))), 'Update: the row waits for the password'), 4);
  both(win, 'password-box');
  then(() => type('', 'cancel'));
  until(() => !runOf(BREW), 'Cancel: nothing ran, the row is as before', () => { check(!!upd(BREW), 'Update is still there'); upd(BREW).click(); });
  then(() => type('not-the-one', 'ok'), 5);
  then(() => {}, 22);                                       // the check is one ssh session of the fake, about a second
  both(win, 'password-wrong');
  then(() => { check(runOf(BREW) && runOf(BREW).classList.contains('running'), 'a wrong one: nothing ran, the box is still open'); type('qa-c4nary-pw', 'ok'); });
  until(() => runOf(BREW) && /Running installer|installer:/.test(txt('.ew-log', runOf(BREW))), 'the right one: the update runs in the row');
  until(() => runOf(BREW) && !runOf(BREW).classList.contains('running'), 'it ends', () => {
    log('run: [' + runOf(BREW).className + '] ' + txt('.st', runOf(BREW)));
    check(runOf(BREW).classList.contains('ok') && /Updated 1 package on MacBook\. Checked:/.test(txt('.st', runOf(BREW))), 'updated, and checked afterwards');
    check(!upd(BREW), 'nothing left that Rivet could update there');
    show(BREW);
  });
  both(shot, 'password-done');
  // ticked for Update now: the box comes before anything runs
  then(() => { st().selected.clear(); row(APT).querySelector('.cb[data-action="ew-tick"]').click(); });
  then(() => { check(st().ewTicked.has(APT) && !st().selected.size, 'only the NAS row is ticked'); q('[data-action="update-now"]').click(); });
  then(() => check(!st().ewBatch && !!st().ewPwThen, 'Update now asks first; nothing has started'), 5);
  both(win, 'password-box-ticked');
  // 2026-12-27 j: Restart Rivet would throw the question away
  then(() => post({ cmd: 'restartApp' }));
  until(() => /did not restart: a password was asked for/.test((st().toast || {}).msg || ''), 'Restart Rivet is refused while the box is open', () => check(!!st().ewPwThen, 'the question is still there'));
  then(() => type('', 'cancel'));
  until(() => runOf(APT) && runOf(APT).classList.contains('skipped') && !st().ewBatch, 'Skip: only that row is left out', () => {
    log('skipped: ' + txt('.st', runOf(APT)));
    check(/Skipped: it needs the password of NAS\./.test(txt('.st', runOf(APT))) && st().ewTicked.has(APT), 'it says why and stays ticked');
  });
  then(() => q('[data-action="update-now"]').click());
  then(() => type('qa-c4nary-pw', 'ok'), 5);
  until(() => runOf(APT) && runOf(APT).classList.contains('ok') && !st().ewBatch, 'with the password the ticked row runs', () => {
    log('apt run: ' + txt('.st', runOf(APT)));
    check(/Updated 2 packages on NAS\./.test(txt('.st', runOf(APT))), 'both packages went in');
    show(APT);
  });
  both(shot, 'password-ticked-done');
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
