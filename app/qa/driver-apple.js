/* Driver for qa-e2e.sh other-machines-apple (2026-12-27 k): Apple's own updates on a Mac.
 * Command Line Tools (no restart): Update, the password box, the run in the row, updated.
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
  then(() => check(!/c4nary/.test(document.documentElement.outerHTML + JSON.stringify([st().ewRuns, st().doc])), 'the page never saw the password'));

  const timer = setInterval(() => {
    if (Date.now() - t0 > 120000) { clearInterval(timer); log('DRIVER TIMEOUT at: ' + ((steps[0] || [])[2] || 'a step')); return; }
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
