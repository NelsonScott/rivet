/* Driver for qa-e2e.sh flood (2026-12-30): rivet-apply prints 12,000 lines as fast as it can during Install, one in
 * eight 4,000 characters long, and Home Assistant's row 3,000 more. Real mouse clicks land meanwhile. */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, hands, press, shot, answers } = QA;
  const PNPM = 'npm:pnpm', SAMBA = 'ha:update.samba_share_update', LIMIT = 300;
  const flooding = () => st().view === 'applying' && !st().apply.result;
  QA.start(async () => {
    await until(() => q(`.ew-row[data-id="${PNPM}"] .cb`), 'the list is up');
    const m0 = await hands({ do: 'mem' });
    log(`memory before: app ${m0.app} MB, page ${m0.page} MB`);
    // how fast this PC is before the flood; during it only `crowd` can be asked, which does not know the page
    const before = await QA.pace('before the flood');
    [PNPM, SAMBA].forEach(id => { if (!st().ewTicked.has(id)) q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click(); });
    let longest = 0, last = performance.now(), beats = 0;
    const beat = setInterval(() => { const t = performance.now(); longest = Math.max(longest, t - last); last = t; beats++; }, 10);
    q('[data-action="update-now"]').click();
    await until(() => st().apply && st().apply.log.length > 50, 'the flood is on');
    const t0 = Date.now(), times = {};
    // `again`: a press that can be repeated is, three times at most; what the page is slow at is slow every time
    const one = async (what, target, pred, watch, again) => {
      for (let i = 1; ; i++) {
        const during = flooding(), want = pred(), busy = (await hands({ do: 'crowd' })).crowd, x = Math.min(5, Math.max(before, busy < 1.25 ? 1 : busy)), max = Math.round(LIMIT * x); let hit = null;
        const seen = new MutationObserver(() => { if (!hit && want()) hit = Date.now(); });
        seen.observe(document.documentElement, { subtree: true, childList: true, attributes: true });
        const a = await press(target(), watch ? { watch } : {});
        await until(() => hit || want(), '', 6000);
        seen.disconnect();
        const ms = hit && a ? hit - a.released : null, glass = a && a.glass, said = `${what}: in the page after ${ms} ms${watch ? `, on the screen after ${glass} ms` : ''}${during ? '' : ' (the flood was over)'}, limit ${max} ms (${LIMIT} x${x.toFixed(1)})`;
        const ok = during && ms != null && ms <= max && (!watch || (glass != null && glass <= max));
        if (ok || !again || i === 3) { check(ok, said); await sleep(150); return; }
        log(said + ', once more'); await sleep(150);
      }
    };
    await one('theme button', () => q('#theme-btn'), () => { const was = theme(); return () => theme() !== was; }, [Math.round(innerWidth / 2), 14], true);
    await one('Stop after these', () => q('[data-action="ew-bulk-stop"]'), () => () => !q('[data-action="ew-bulk-stop"]') && st().ewBatch && st().ewBatch.stopping);
    const drawer = () => { const was = st().apply.drawer; return () => st().apply.drawer !== was && !!q('.drawer.closed') === was; };
    await one('close Details', () => q('.drawer-h'), drawer, [8, innerHeight - 100], true);
    await one('open Details', () => q('.drawer-h'), drawer, [8, innerHeight - 100], true);
    // the page is redrawn between the press and the release: does every click count?
    let took = 0, tried = 0;
    while (tried < 10 && flooding()) {
      const open = st().apply.drawer; tried++;
      await press(q('.drawer-h'), { hold: 130 }); for (let k = 0; k < 40 && st().apply.drawer === open; k++) await sleep(50);
      if (st().apply.drawer !== open) took++;
    }
    check(took === tried && tried >= 4, `${took} of ${tried} quick clicks on Details counted`);
    const m1 = await hands({ do: 'mem' });
    log(`memory during: app ${m1.app} MB, page ${m1.page} MB`);
    if (flooding()) await shot('flood-running');
    const enough = Date.now();
    await hands({ do: 'touch', name: 'flood-enough' });
    await until(() => st().view === 'done', 'the result screen came', 60000);
    log(`the flood lasted ${Date.now() - t0} ms, the result was there ${Date.now() - enough} ms after its end; the page's longest pause ${Math.round(longest)} ms`);
    clearInterval(beat);
    await until(() => st().run && st().run.phase === 'over', 'the run is over', 30000);
    await sleep(500);
    check(txt('main h1') === 'System updates are done' && !st().apply.failed, 'the title: ' + txt('main h1'));
    check(txt('.tally').startsWith('12000 of 12000 packages installed'), 'the tally: ' + txt('.tally'));
    check(st().ewRuns[SAMBA] && st().ewRuns[SAMBA].ok && !st().ewRuns[PNPM] && st().ewTicked.has(PNPM), 'the row that ran is done, the one after Stop did not run and stays ticked');
    const most = Math.round(1500 * await QA.pace('after the flood')); check(longest < most, `the page never paused for long: ${Math.round(longest)} ms, limit ${most}`);
    QA.fine('the result');
    await shot('flood-result');
    await sleep(3000);
    const m2 = await hands({ do: 'mem' });
    log(`memory after: app ${m2.app} MB, page ${m2.page} MB`);
    check(Math.max(m1.page, m2.page) < m0.page + 250 && Math.max(m1.app, m2.app) < m0.app + 150, 'the memory stays bounded');
  });
})();
