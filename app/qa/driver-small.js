/* Driver for qa-e2e.sh small (2026-12-30): small things the page said or showed that were not true.
 * tailscale is among the system updates, so the Mac and Home Assistant wait for them (the setup of other-lanes-after). */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, hands, press, shot } = QA;
  const BREW = 'machine:laptop:brew', SAMBA = 'ha:update.samba_share_update', TS = 'dnf:tailscale';
  const tick = (id) => q(`.row > .cb[data-id="${id}"], .row[data-id="${id}"] .cb, .ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`);
  const title = (id) => { const t = tick(id).title; return (/\((.*?)\):/.exec(t) || [])[1] || t; };
  const light = (c) => { const n = parseInt(c.slice(1, 7), 16); return ((n >> 16) + (n >> 8 & 255) + (n & 255)) / 3; };
  async function header(what) {
    const dark = theme() === 'dark', bad = [], bs = qa('.btn.icon').filter(QA.seen).map(b => b.getBoundingClientRect());
    const at = bs.map(r => [innerWidth - r.left - 6, innerHeight - r.top - r.height / 2]).concat([[4, innerHeight + 23], [150, innerHeight + 23]]);    // and the window's own bar
    for (const [right, bottom] of at) { let c, ok = false; for (let i = 0; i < 25 && !ok; i++) { c = await hands({ do: 'colour', right, bottom }); ok = dark ? light(c.colour) <= 110 : light(c.colour) >= 200; if (!ok) await sleep(150); } if (!ok) bad.push(c.colour); }
    check(bs.length >= 2 && !bad.length, `${what}: ${bs.length} header buttons and the title bar are ${theme()} on the screen` + (bad.length ? ', not ' + bad.join(' ') : ''));
  }
  QA.start(async () => {
    await until(() => q(`.ew-row[data-id="${BREW}"]`) && tick(TS), 'the list is up');
    st().selected.clear(); q('#theme-btn').click(); q('#theme-btn').click();
    const same = [BREW, SAMBA].map(title);
    check(same.every(t => t === 'at the same time as the system updates'), 'an ordinary day, the checkboxes say: ' + same.join(' | '));
    tick(TS).click(); await sleep(100);
    const after = [BREW, SAMBA].map(title);
    check(after.every(t => t === 'after the system updates, because they replace tailscale'), 'with tailscale ticked: ' + after.join(' | '));
    [BREW, SAMBA].forEach(id => tick(id).click());
    check(/because they replace tailscale$/.test(q('[data-action="update-now"]').title), 'and Update now: ' + q('[data-action="update-now"]').title);
    q('[data-action="update-now"]').click();
    await until(() => st().apply && st().apply.steps.length && st().run && st().run.phase === 'running', 'it runs');
    // a download whose last word was a percentage: the fake's own ok comes first, so that the next step is what ends it
    const dl = () => st().apply.steps.find(s => s.id === 'download');
    await until(() => dl().state === 'done', 'the download reported', 15000);
    window.rivet.receive({ type: 'progress', event: { step: 'download', status: 'progress', pct: 42, msg: 'Downloading packages… 42%' } });
    check(dl().state === 'active' && /42%/.test(dl().detail), 'the download is at 42 %');
    await until(() => dl().state === 'done', 'the next step has begun', 15000);
    await QA.settled(() => txt('.steps'));
    check(!/42/.test(txt('.steps') || txt('main')), 'a finished Download does not read 42 %: "' + dl().detail + '"');
    for (let i = 0; i < 4; i++) { const was = theme(); await press('#theme-btn'); await until(() => theme() !== was, ''); await header('switched while it runs, ' + (i + 1)); }
    await shot('small-running');
    await until(() => st().ewRuns[BREW] && st().ewRuns[SAMBA], 'the rows run', 30000);
    const waiting = 'Not yet: Other software is still updating. Restart when it finishes.';
    while (!(st().run && st().run.phase === 'over')) { window.rivet.receive({ type: 'error', msg: waiting }); await sleep(300); }
    await QA.settled(() => txt('.toast'), 200);
    check(!/still updating/.test(txt('.toast') || ''), 'all is over: nothing says that something is still updating' + (q('.toast') ? ': ' + txt('.toast') : ''));
    check(st().view === 'done' && txt('main h1') === 'All done', 'the title: ' + txt('main h1'));
    await shot('small-result');
  });
})();
