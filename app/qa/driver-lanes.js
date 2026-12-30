/* Driver for qa-e2e.sh other-lanes (2026-12-30): one Update now on this PC, a Mac and Home Assistant, side by
 * side, about 20 s each. In the middle qa-e2e.sh kills the page's process; Rivet loads the page again, this
 * driver starts over in the new page, finds the run going on and watches it to the end. Restart now is never
 * clicked. Light + dark. The times (wall against sum) and "every row once" are checked by qa/lanes-times.py. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s), qa = (s) => [...document.querySelectorAll(s)];
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const RUFF = 'uv:ruff', BREW = 'machine:laptop:brew', SAMBA = 'ha:update.samba_share_update', OS = 'ha:update.home_assistant_operating_system_update';
  const IDS = [OS, BREW, SAMBA, RUFF];
  const place = (id) => q(`.ew-then [data-place="${id}"]`);
  const said = (id) => txt(`.ew-then .ew-row[data-id="${id}"] .ew-hint`) || txt(`.ew-then .ew-run[data-id="${id}"]`);
  const btns = () => qa('.hero .actions .btn');
  let bad = 0, wait = 0; const t0 = Date.now(), steps = [];
  const check = (c, what) => { if (!c) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const both = (name) => { for (let i = 0; i < 2; i++) { then(() => post({ cmd: 'qaShot', name: name + '-' + theme() }), 6); then(() => q('#theme-btn').click(), 4); } };
  const words = () => log('header "' + txt('#brand-sub') + '" | ' + qa('.ew-then [data-place]').map(p => txt('.ew-sub', p)).join(' | ') + ' | ' + IDS.map(id => id.split(':').pop().slice(0, 12) + ': ' + said(id)).join(' | '));
  const noJargon = () => check(!/\blanes?\b/i.test(document.body.innerText + qa('[title]').map(e => e.title).join(' ')), 'our word for it is nowhere on the page');

  // a page that was loaded in the middle of a run gets it within the first second
  setTimeout(() => {
    if (SCENARIO === 'other-lanes-after') after(); else if (st().run) second(); else first();
    const timer = setInterval(() => {
      if (Date.now() - t0 > 70000) { clearInterval(timer); log('DRIVER TIMEOUT at: ' + ((steps[0] || [])[2] || 'a step')); return; }
      if (wait-- > 0) return;
      const s = steps.shift();
      if (!s) { clearInterval(timer); log(bad ? 'DRIVER FAILED (' + bad + ')' : 'DRIVER DONE'); return; }
      let r;
      try { r = s[0](); } catch (e) { bad++; log('CHECK FAILED: ' + (e.stack || e)); }
      if (r === 'again') { steps.unshift(s); wait = 1; return; }
      if (s[2]) log('ok: ' + s[2]);
      wait = s[1];
    }, 100);
  }, 600);

  // 2026-12-30 b: tailscale is in the system update: the others wait, their card and its details say so
  function after() {
    const ids = [BREW, SAMBA], why = 'This starts when the system updates are over: they replace tailscale, which restarts the connection other machines can be reached over.';
    until(() => q(`.ew-row[data-id="${BREW}"]`) && q('.row > .cb[data-id="dnf:tailscale"], .row[data-id="dnf:tailscale"] .cb'), 'the list is up');
    then(() => {
      st().selected.clear();
      q('.row > .cb[data-id="dnf:tailscale"], .row[data-id="dnf:tailscale"] .cb').click();
      ids.forEach(id => q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click());
    });
    then(() => { check(st().selected.size === 1 && st().ewTicked.size === 2, 'tailscale, the Mac and Home Assistant are ticked'); q('[data-action="update-now"]').click(); });
    until(() => st().run && st().run.phase === 'running' && q('.ew-then'), 'the system update runs');
    then(() => {}, 12);
    then(() => {
      words();
      check(!st().ewRuns[BREW] && !st().ewRuns[SAMBA] && ids.every(id => said(id) === 'Waiting for the system updates'), 'both rows wait for the system updates');
      check(/^Updating this PC( ·|$)/.test(txt('#brand-sub')), 'the line at the top names only this PC: ' + txt('#brand-sub'));
      q(`.ew-then .ew-row[data-id="${BREW}"]`).click();
    });
    then(() => { check(txt('.ew-then .ew-waits') === why, 'and the details say why: ' + txt('.ew-then .ew-waits')); q('.ew-then .ew-waits').scrollIntoView({ block: 'center' }); noJargon(); });
    then(() => post({ cmd: 'qaShot', name: 'lanes-after-' + theme() }), 5);
    then(() => q('#theme-btn').click(), 4);
    then(() => post({ cmd: 'qaShot', name: 'lanes-after-' + theme() }), 5);
    until(() => st().ewRuns[BREW] && st().ewRuns[SAMBA], 'the system update is over: both start', () => check(st().view === 'done', 'and not a moment earlier'));
    // 2026-12-30 c: that update restarted the connection. The Mac does not answer at once; its row says so and tries again
    until(() => /does not answer yet/.test(said(BREW)), 'the Mac is not back yet', () => check(/^MacBook does not answer yet\. Trying again for up to a minute…$/.test(said(BREW).trim()), 'its row says so in one sentence: ' + said(BREW)));
    both('lanes-link');
    until(() => st().run && st().run.phase === 'over', 'everything is over', () => check(ids.every(id => (st().ewRuns[id] || {}).ok === true) && !q('.ew-waits'), 'both are done, nothing waits any more'));
    then(() => check(/^Updated /.test((st().ewRuns[BREW] || {}).summary || ''), 'the Mac was updated once it answered: ' + (st().ewRuns[BREW] || {}).summary));
  }

  function first() {
    let paints = 0, count = null;
    until(() => q(`.ew-row[data-id="${BREW}"]`) && q('.row:not(.cluster):not(.routine) > .cb[data-action="toggle-row"]'), 'the list is up');
    then(() => {
      st().selected.clear();
      qa('.row:not(.cluster):not(.routine) > .cb[data-action="toggle-row"]:not(.disabled)')[0].click();
      IDS.forEach(id => q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click());
    });
    then(() => { check(st().ewTicked.size === 4 && st().selected.size === 1, 'one system update and four rows ticked, in three places'); q('[data-action="update-now"]').click(); });
    until(() => st().run && st().run.lanes.length === 3 && st().ewRuns[BREW] && st().ewRuns[OS], 'the Mac and Home Assistant work while the system update runs', () => {
      words();
      check(st().view === 'applying' && qa('.step.active, .step.done').length >= 1 && !st().run.lanes[0].over, 'the system update is on screen, and running');
      check(/^Updating this PC, the MacBook and Home Assistant · step \d of \d/.test(txt('#brand-sub')), 'the line at the top names all three');
      check(qa('.ew-then [data-place] .ew-sub-t').map(e => e.textContent).join() === 'This PC,MacBook,Home Assistant', 'one card per place');
      check(said(RUFF) === 'Waiting for the system updates', 'this PC\'s row waits for the system updates');
      check(/^Updating 2 of 2/.test(txt('.ew-bulk-run', place('ha'))) && /^Updating 1 of 1/.test(txt('.ew-bulk-run', place('m:laptop'))), 'each card counts its own rows');
      check(qa('[data-action="ew-bulk-stop"]').length === 1 && txt('[data-action="ew-bulk-stop"]') === 'Stop after these', 'one Stop, for all of them');
      noJargon();
      count = new MutationObserver(() => { paints++; }); count.observe(q('#main'), { childList: true, subtree: true });
    });
    then(() => {}, 20);
    then(() => { count.disconnect(); check(paints > 0 && paints <= 26, 'three streams at once: ' + paints + ' paints in 2 s (at most one every 100 ms)'); });
    then(() => post({ cmd: 'qaShot', name: 'lanes-running-' + theme() }), 5);
    then(() => { if (bad) { log('DRIVER FAILED (' + bad + ')'); steps.length = 0; bad = 0; return; } log('want the page killed'); }, 200);
  }

  function second() {
    then(() => {
      log('a new page, ' + (Date.now() - t0) + ' ms old; the run is ' + st().run.phase + ', the view is ' + st().view);
      words();
      check(st().run.phase === 'running' && st().ewRuns[BREW] && st().ewRuns[BREW].phase === 'running', 'the new page finds the run going on');
      // on a busy box the system update may just have ended: both are "where it is"
      check(st().view === 'applying' ? qa('.step.done').length >= 1 && st().apply.log.length > 2
        : txt('main h1') === 'System updates are done', 'the system update is painted where it is (' + st().view + ', ' + st().apply.log.length + ' lines of its log)');
      check(qa('.ew-then [data-place]').length === 3 && st().ewRuns[SAMBA] && st().ewRuns[SAMBA].phase === 'done', 'and the other places, with what had already finished');
      check(/^Updating .*the MacBook/.test(txt('#brand-sub')), 'the line at the top goes on: ' + txt('#brand-sub'));
      post({ cmd: 'qaShot', name: 'lanes-reloaded-' + theme() });
    });
    until(() => st().view === 'done' && st().run.phase === 'running', 'the system update reaches its verdict while another place works', () => {
      words();
      check(txt('main h1') === 'System updates are done', 'title: ' + txt('main h1'));
      check(btns().length > 1 && btns().every(b => b.disabled && /still updating/.test(b.title)), 'Restart now waits for the others');
      check(/^Updating /.test(txt('#brand-sub')) && /^The buttons below work when .*the MacBook.* finished\.$/.test(txt('.then-note')), 'and the page says what it waits for');
      post({ cmd: 'restart' });                     // a page that asks anyway is refused
    });
    until(() => /^Not yet: /.test((st().toast || {}).msg || ''), 'a restart asked for too early is refused by the bridge', () => {
      log('refusal: ' + st().toast.msg);
      if (theme() === 'light') q('#theme-btn').click();
    });
    then(() => {}, 3);
    then(() => post({ cmd: 'qaShot', name: 'lanes-waits-' + theme() }));
    until(() => st().run && st().run.phase === 'over', 'everything is over', () => {
      words();
      const now = btns().find(b => /Restart now/.test(b.textContent));
      check(!!now && !now.disabled && /safe to restart/.test(txt('.rebootline')), 'now the restart is offered, with the module verified');
      check(IDS.every(id => (st().ewRuns[id] || {}).ok === true), 'all four rows are done');
      check(qa('.ew-then .then-sum').map(e => e.textContent).join() === '4 done,1 done,1 done,2 done', 'the sums: ' + qa('.ew-then .then-sum').map(e => e.textContent).join());
      check(st().ewTicked.size === 0, 'nothing is ticked any more');
      noJargon();
    });
    then(() => {}, 12);
    both('lanes-result');
    then(() => log('header button in ' + theme() + ', 1 s after the change: ' + getComputedStyle(q('#theme-btn')).backgroundColor));
    then(() => q('.hero .actions [data-action="restart-later"]').click());
    until(() => st().view === 'updates', 'Later: back on the list', () => check(!st().run, 'the result was seen'));
  }
})();
