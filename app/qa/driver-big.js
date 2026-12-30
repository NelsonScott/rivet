/* Driver for qa-e2e.sh big / big-stop (2026-12-30): 300 updates and 60 rows on three other machines, everything ticked with
 * real clicks. More than one run takes (Bridge.RUN_ROWS, 50): the page has to say how many wait, while it runs and after. */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, hands, at, press, shot, fine, within, settled } = QA;
  const ROWS = '.ew-row[data-id^="machine:"]', STOP = SCENARIO === 'big-stop', LIMIT = 300;
  const boxes = () => qa(ROWS + ' .cb[data-action="ew-tick"]');
  const paint = async (n, name) => {      // the whole page drawn again, n times: script, style and layout
    const ms = []; for (let i = 0; i < n; i++) { const t = performance.now(); window.rivet.render(); void document.body.offsetHeight; ms.push(performance.now() - t); await sleep(30); }
    ms.sort((a, b) => a - b); const m = Math.round(ms[n >> 1]); log(`${name}: drawing the page takes ${m} ms (worst ${Math.round(ms[n - 1])})`); return m;
  };
  const wait = () => txt('.then-later');
  const ran = () => Object.values(st().ewRuns).filter(r => r.phase === 'done').length;
  QA.start(async () => {
    await until(() => boxes().length === 60, 'the list is up, 60 rows on three machines', 20000);
    check(st().doc.summary.total === 300, 'and ' + st().doc.summary.total + ' system updates');
    const tall = qa('.summary .stat, .summary .chip, .summary .selall').filter(e => QA.seen(e) && e.offsetHeight > 34).map(e => e.textContent.trim());
    check(!tall.length, 'no words of the summary line break in two' + (tall.length ? ': ' + tall.join(' | ') : ''));
    await within('drawing the list', 150, async () => { const m = await paint(9, 'the list'); return [m, m + ' ms']; });
    // one click on a checkbox, on the screen
    boxes()[0].scrollIntoView({ block: 'center' }); await sleep(200);
    await within('a click on a checkbox', LIMIT, async () => {
      const times = [];
      for (let i = 0; i < 5; i++) {
        const box = () => boxes()[i], r = box().getBoundingClientRect(), id = box().dataset.id, was = st().ewTicked.has(id);
        if (r.bottom > innerHeight - 40 || r.top < 120) { box().scrollIntoView({ block: 'center' }); await settled(() => Math.round(box().getBoundingClientRect().top)); }
        const b = box().getBoundingClientRect(), a = await press(box(), { watch: [Math.round(b.left + 3), Math.round(b.top + b.height / 2)] });
        await until(() => st().ewTicked.has(id) !== was, 'a real click on ' + id.split(':').pop() + ' counts'); times.push(a.glass);
      }
      return [times.includes(null) ? null : Math.max(...times), 'on the screen after ' + times.join(', ') + ' ms'];
    });
    if (!STOP) await shot(SCENARIO + '-list');
    for (let i = 0; i < 5; i++) if (!st().ewTicked.has(boxes()[i].dataset.id)) boxes()[i].click();
    for (let i = 5; i < 60; i++) boxes()[i].click();
    check(st().ewTicked.size === 60, 'all 60 are ticked');
    qa('.cb[data-action="select-all"], [data-action="select-all"] .cb, [data-action="select-all"]').slice(0, 1).forEach(e => { if (st().selected.size < 100) e.click(); });
    log('selected: ' + st().selected.size + ' system updates, the button says ' + txt('[data-action="update-now"]'));
    check(st().selected.size > 280, 'and the system updates');
    q('[data-action="update-now"]').click();
    await until(() => st().run && st().run.phase === 'running' && q('.ew-then'), 'it runs');
    check(/10 more wait for the next run/.test(wait()), 'the page says how many wait: ' + wait());
    await until(() => ran() >= 3, 'the first rows are done', 30000);
    await within('drawing the running page', 150, async () => { const m = await paint(9, 'running'); return [m, m + ' ms']; });
    const main = () => q('.applying');
    // the wheel, one turn after the other while rows and output repaint the page: every turn has to count
    const lens = []; let got = 0; addEventListener('wheel', () => { got++; }, { capture: true, passive: true });
    for (let i = 0; i < 6; i++) {
      for (let again = 0; ; again++) {
        const y = main().scrollTop, el = main(), had = got; await hands({ do: 'wheel', x: Math.round(innerWidth / 2), y: 300, ih: innerHeight, n_: i % 2 ? -3 : 3 });
        const t0 = Date.now(); while (main().scrollTop === y && Date.now() - t0 < 3000) await sleep(20);
        const len = Math.round(Math.abs(await settled(() => main().scrollTop) - y));
        if (!len) log(`turn ${i + 1} did not scroll: the page got ${got - had} wheel events, the scrolled part is ${main() === el ? 'the same' : 'a NEW one'}, at ${y} of ${main().scrollHeight - main().clientHeight}`);
        if (!len && got === had && again < 2) continue;      // it never reached the page: the test mouse's fault, turned again
        lens.push(len); break;
      }
    }
    check(Math.min(...lens) > 100 && Math.max(...lens) - Math.min(...lens) < 12, 'six turns of the wheel while it runs, each scrolls as far: ' + lens.join(', ') + ' px');
    const y0 = main().scrollTop; await hands({ do: 'wheel', x: Math.round(innerWidth / 2), y: 300, ih: innerHeight, n_: 5 });
    await until(() => main().scrollTop !== y0, '', 3000);
    const y1 = await settled(() => main().scrollTop), r1 = ran();
    await hands({ do: 'touch', name: 'big-more' });          // the rows wait for this script in two places (fake-apply.py), so the run cannot get ahead of it on a busy PC
    await until(() => ran() >= r1 + 2, 'two more rows are done', 20000);
    const y2 = main().scrollTop;
    check(y1 > 200 && y1 === y2, `and it stays there while rows change (${Math.round(y1)}, ${Math.round(y2)})`);
    fine('running, scrolled'); await shot(SCENARIO + '-running');
    if (STOP) {
      main().scrollTop = 0; await settled(() => main().scrollTop);
      await press('[data-action="ew-bulk-stop"]');
      await until(() => st().run.stop, 'Stop after these: taken');
      const before = ran();
      check(!q('[data-action="ew-bulk-stop"]') && /Stopping/.test(txt('.ew-then')), 'and the page says it is stopping');
      await shot(SCENARIO + '-stopping'); await hands({ do: 'touch', name: 'big-go' });
      await until(() => st().run.phase === 'over', 'it is over', 30000);
      check(ran() < 50 && ran() <= before + 4, `only what was running went on: ${ran()} of 50 done`);
      await sleep(400);
      check(st().ewTicked.size === 60 - ran() || st().ewTicked.size === 60 - Object.values(st().ewRuns).filter(r => r.ok).length, `the rest stays ticked: ${st().ewTicked.size}`);
    } else {
      await hands({ do: 'touch', name: 'big-go' });          // up to here the run waits for this script, now it hurries
      await until(() => st().run.phase === 'over', 'it is over', 70000);
      await sleep(400);
      check(ran() === 50, ran() + ' of 50 rows ran');
      check(st().ewTicked.size === 10 || st().ewTicked.size === 11, 'what waits is still ticked: ' + st().ewTicked.size);
    }
    log('the result: ' + txt('main h1') + ' | ' + txt('.tally') + ' | ' + wait() + ' | ' + qa('.ew-then .then-sum').map(e => e.textContent).join(' | '));
    check(txt('main h1') === 'System updates are done', 'a row failed or did not run: the title does not say All done');
    const btn = q('.hero .actions .btn').getBoundingClientRect(); check(btn.bottom < innerHeight, 'the buttons are on the screen without scrolling: ' + Math.round(btn.bottom) + ' of ' + innerHeight);
    const nas = q('.ew-then .ew-row[data-id="machine:nas:nginx-proxy"]'), first = nas && nas.closest('.card').querySelector('.ew-row');
    if (!STOP || (st().ewRuns['machine:nas:nginx-proxy'] || {}).phase === 'done') check(!!nas && first === nas, 'the row that failed is the first of its machine');      // stopped: its turn may not have come
    check(/10 more wait/.test(wait()), 'the result says how many wait too');
    fine('result'); await paint(5, 'the result'); await shot(SCENARIO + '-result');
    q('#theme-btn').click(); await sleep(300); await shot(SCENARIO + '-result');
    q('.hero .actions [data-action="restart-later"]').click();
    await until(() => st().view === 'updates' && boxes().length, 'back in the list', 20000);
    log('ticked in the list after a check: ' + st().ewTicked.size + ', rows left: ' + boxes().length);
  });
})();
