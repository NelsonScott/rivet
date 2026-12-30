/* Driver for qa-e2e.sh other-local (2026-12-29): a local action, the owner's own script behind a row Rivet
 * cannot update (the smart plug's firmware). The REAL local_actions.py on both ends; fixtures/local-action.sh
 * plays one story per run. The row has its button and a checkbox; the button asks its one sentence first; Esc
 * and Not now run nothing. Ticked with ruff it goes last and asks then: Not now skips it alone. Then the
 * outcomes: needs you (amber), done but still behind (red), failed with its last lines, and updated. */
(function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s) => document.querySelector(s), qa = (s) => [...document.querySelectorAll(s)];
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const PLUG = 'ha:update.smart_plug_firmware', RUFF = 'uv:ruff';
  const row = (id) => q(`.ew-row[data-id="${id}"]`), run = (id) => q(`.ew-run[data-id="${id}"]`);
  const cb = (id) => row(id).querySelector('.cb[data-action="ew-tick"]'), btn = () => row(PLUG).querySelector('.ew-btn .btn');
  const show = () => { const l = q('#list') || q('.empty-held'), e = row(PLUG); if (l && e) l.scrollTop += e.getBoundingClientRect().top - l.getBoundingClientRect().top - 200; };
  let bad = 0, wait = 0; const t0 = Date.now(), steps = [];
  const check = (c, what) => { if (!c) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const both = (name) => { for (let k = 0; k < 2; k++) { then(() => post({ cmd: 'qaShot', name: name + '-' + theme() }), 6); then(() => q('#theme-btn').click(), 10); } };
  const asks = () => !!q('.local-ask');
  const go = () => { until(() => asks(), 'it asks', () => q('[data-action="local-continue"]').click()); until(() => run(PLUG) && !run(PLUG).classList.contains('running'), 'the run ends', show); };

  until(() => row(PLUG), 'the list is up', () => {
    show();
    check(txt('.ew-btn .btn', row(PLUG)) === 'Update with my script' && row(PLUG).dataset.act === 'local', 'the row has the script\'s button');
    check(txt('.ew-hint', row(PLUG)) === "Only the maker's app can install this; your script does it.", 'and its one sentence');
    check(!!cb(PLUG) && !cb(PLUG).classList.contains('on') && row(PLUG).dataset.safe === '0', 'a checkbox, not ticked, never one of the safe ones');
    check(btn().scrollWidth <= btn().clientWidth + 1, 'the label is not cut off');
    check(btn().getBoundingClientRect().left >= row(PLUG).querySelector('.badge').getBoundingClientRect().right, 'and does not cover the tag beside it');
  });
  both('local-row');
  then(() => btn().click());
  until(asks, 'the button asks first', () => {
    check(txt('.local-ask .confirm-text') === 'Plug something in and leave it switched on for about 5 minutes.', 'exactly the one sentence');
    check(qa('.local-ask .btn').map(b => b.textContent).join() === 'Not now,Continue' && txt('.local-ask .t') === 'Smart Plug Firmware', 'Not now / Continue, under the row\'s name');
    check(/Waiting for you/.test(txt('.st', run(PLUG))), 'the row says it waits');
  });
  both('local-ask');
  then(() => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })));
  until(() => !asks() && !run(PLUG), 'Esc is Not now: nothing ran, the row is as before', () => check(!btn().disabled, 'its button is live again'));
  // ticked first, with ruff: it goes last and asks when its turn comes
  then(() => { for (let k = 0; k < 2 && st().selected.size; k++) q('[data-action="select-all-global"]').click(); cb(PLUG).click(); cb(RUFF).click(); });
  then(() => {
    check(st().ewTicked.size === 2 && !asks() && !q('.ew-confirm') && txt('[data-action="update-now"] .count') === '2', 'one click ticks it, nothing asks yet: Update now 2');
    q('[data-action="update-now"]').click();
  });
  until(asks, 'its turn comes', () => check(run(RUFF) && run(RUFF).classList.contains('ok'), 'ruff ran before it'));
  then(() => q('[data-action="local-not-now"]').click());
  until(() => !st().ewBatch && !st().ewTickedRun, 'the batch ends', () => {
    check(/^Other software: 1 done, 1 not run\.$/.test(txt('.toast')), 'the toast: "' + txt('.toast') + '"');
    check(run(PLUG).classList.contains('skipped') && cb(PLUG).classList.contains('on') && !cb(RUFF), 'Not now: neutral, and still ticked');
    show();
  });
  both('local-not-now');
  then(() => { cb(PLUG).click(); btn().click(); });
  go();
  then(() => check(run(PLUG).classList.contains('needs') && /The lamp has no power\. Plug it in, then try again\./.test(txt('.st', run(PLUG))) && !run(PLUG).querySelector('.ew-fix, .ew-open'), 'exit 75: amber, its last line, no Fix it'));
  both('local-needs-you');
  then(() => btn().click());
  go();
  then(() => check(run(PLUG).classList.contains('fail') && /The script finished, but Smart Plug Firmware is still at 1\.0\.08\./.test(txt('.st', run(PLUG))) && !run(PLUG).querySelector('.ew-fix'), 'done but still behind: red, and it says so'));
  both('local-behind');
  then(() => btn().click());
  go();
  then(() => {
    check(run(PLUG).classList.contains('fail') && /failed \(exit 3: no answer from the lamp\)/.test(txt('.st', run(PLUG))) && /step one\s+no answer from the lamp/.test(txt('.ew-log', run(PLUG))), 'failed: the reason and its last lines');
    run(PLUG).querySelector('[data-action="ew-dismiss"]').click();
  });
  then(() => { check(/exit 3: no answer from the lamp/.test(txt('.ew-hint.bad', row(PLUG))) && !row(PLUG).querySelector('.ew-fix'), 'dismissed: the row keeps the reason, no Fix it'); row(PLUG).click(); });
  then(() => { const d = txt(`.ew-expand[data-id="${PLUG}"]`); check(/runs your script \(local-actions\.json\) as you, for at most 5 minutes/.test(d) && /\$ ~\/lamp\/plug-firmware\.sh/.test(d), 'the details say what the button runs'); show(); });
  both('local-details');
  then(() => { row(PLUG).click(); cb(PLUG).click(); });
  then(() => q('[data-action="update-now"]').click());
  until(asks, 'ticked alone: it asks', () => q('[data-action="local-continue"]').click());
  until(() => run(PLUG) && /Installing 1\.0\.10 40%/.test(txt('.ew-log', run(PLUG))), 'its output is under the row', () => { check(!asks(), 'the question is gone'); show(); post({ cmd: 'qaShot', name: 'local-running-' + theme() }); });
  until(() => !st().ewBatch && !st().ewTickedRun, 'the batch ends', () => {
    check(run(PLUG).classList.contains('ok') && txt('.badge', row(PLUG)) === 'UPDATED' && /Smart Plug Firmware is now 1\.0\.10\./.test(txt('.st', run(PLUG))), 'updated, judged by the check');
    check(!cb(PLUG) && !btn() && !st().ewTicked.size && /1 done\.$/.test(txt('.toast')), 'nothing left to press or tick');
    show();
  });
  both('local-done');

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
