/* Driver for qa-e2e.sh big / big-stop (2026-12-30): 300 updates and 60 rows on three other machines, everything ticked with
 * real clicks. More than one run takes (Bridge.RUN_ROWS, 50): the page has to say how many wait, while it runs and after. */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, hands, at, press, shot, fine } = QA;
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
    check(await paint(9, 'the list') < 150, 'the list is drawn in under 150 ms');
    if (!STOP) { await shot(SCENARIO + '-list'); }
    // one click on a checkbox, on the screen
    boxes()[0].scrollIntoView({ block: 'center' }); await sleep(200);
    const times = [];
    for (let i = 0; i < 5; i++) {
      const b = boxes()[i], r = b.getBoundingClientRect(), id = b.dataset.id; if (r.bottom > innerHeight - 10 || r.top < 120) { b.scrollIntoView({ block: 'center' }); await sleep(150); }
      const a = await press(boxes()[i], { watch: [Math.round(boxes()[i].getBoundingClientRect().left + 3), Math.round(boxes()[i].getBoundingClientRect().top + boxes()[i].offsetHeight / 2)] });
      check(st().ewTicked.has(id), 'a real click ticks ' + id.split(':').pop()); times.push(a.glass);
    }
    log('a click on a checkbox is on the screen after ' + times.join(', ') + ' ms');
    check(times.every(t => t != null && t <= LIMIT), 'every one within ' + LIMIT + ' ms');
    for (let i = 5; i < 60; i++) boxes()[i].click();
    check(st().ewTicked.size === 60, 'all 60 are ticked');
    qa('.cb[data-action="select-all"], [data-action="select-all"] .cb, [data-action="select-all"]').slice(0, 1).forEach(e => { if (st().selected.size < 100) e.click(); });
    log('selected: ' + st().selected.size + ' system updates, the button says ' + txt('[data-action="update-now"]'));
    check(st().selected.size > 280, 'and the system updates');
    q('[data-action="update-now"]').click();
    await until(() => st().run && st().run.phase === 'running' && q('.ew-then'), 'it runs');
    check(/10 more wait for the next run/.test(wait()), 'the page says how many wait: ' + wait());
    await until(() => ran() >= 3, 'the first rows are done', 30000);
    check(await paint(9, 'running') < 150, 'the running page is drawn in under 150 ms');
    const main = () => q('.applying');
    // the wheel, one turn after the other while rows and output repaint the page: every turn has to count
    const lens = [];
    for (let i = 0; i < 6; i++) {
      const y = main().scrollTop; await hands({ do: 'wheel', x: Math.round(innerWidth / 2), y: 300, ih: innerHeight, n_: i % 2 ? -3 : 3 });
      await until(() => Math.abs(main().scrollTop - y) > 100, '', 1500); await sleep(350); lens.push(Math.round(Math.abs(main().scrollTop - y)));
    }
    check(Math.min(...lens) > 100 && Math.max(...lens) - Math.min(...lens) < 12, 'six turns of the wheel while it runs, each scrolls as far: ' + lens.join(', ') + ' px');
    await hands({ do: 'wheel', x: Math.round(innerWidth / 2), y: 300, ih: innerHeight, n_: 5 }); await sleep(500);
    const y1 = main().scrollTop; await sleep(1200); const y2 = main().scrollTop;
    check(y1 > 200 && y1 === y2, `and it stays there while rows change (${Math.round(y1)}, ${Math.round(y2)})`);
    fine('running, scrolled'); await shot(SCENARIO + '-running');
    if (STOP) {
      main().scrollTop = 0; await sleep(200);
      const before = ran();
      await press('[data-action="ew-bulk-stop"]');
      await until(() => st().run.stop, 'Stop after these: taken');
      check(!q('[data-action="ew-bulk-stop"]') && /Stopping/.test(txt('.ew-then')), 'and the page says it is stopping');
      await shot(SCENARIO + '-stopping');
      await until(() => st().run.phase === 'over', 'it is over', 30000);
      check(ran() < 50 && ran() <= before + 6, `only what was running went on: ${ran()} of 50 done`);
      await sleep(400);
      check(st().ewTicked.size === 60 - ran() || st().ewTicked.size === 60 - Object.values(st().ewRuns).filter(r => r.ok).length, `the rest stays ticked: ${st().ewTicked.size}`);
    } else {
      await until(() => st().run.phase === 'over', 'it is over', 70000);
      await sleep(400);
      check(ran() === 50, ran() + ' of 50 rows ran');
      check(st().ewTicked.size === 10 || st().ewTicked.size === 11, 'what waits is still ticked: ' + st().ewTicked.size);
    }
    log('the result: ' + txt('main h1') + ' | ' + txt('.tally') + ' | ' + wait() + ' | ' + qa('.ew-then .then-sum').map(e => e.textContent).join(' | '));
    check(txt('main h1') === 'System updates are done', 'a row failed: the title does not say All done');
    const btn = q('.hero .actions .btn').getBoundingClientRect(); check(btn.bottom < innerHeight, 'the buttons are on the screen without scrolling: ' + Math.round(btn.bottom) + ' of ' + innerHeight);
    const nas = q('.ew-then .ew-row[data-id="machine:nas:nginx-proxy"]'), first = nas && nas.closest('.card').querySelector('.ew-row');
    check(!!nas && first === nas, 'the row that failed is the first of its machine');
    check(/10 more wait/.test(wait()), 'the result says how many wait too');
    fine('result'); await paint(5, 'the result'); await shot(SCENARIO + '-result');
    q('#theme-btn').click(); await sleep(300); await shot(SCENARIO + '-result');
    q('.hero .actions [data-action="restart-later"]').click();
    await until(() => st().view === 'updates' && boxes().length, 'back in the list', 20000);
    log('ticked in the list after a check: ' + st().ewTicked.size + ', rows left: ' + boxes().length);
  });
})();
