/* Driver for qa-e2e.sh frozen / frozen-long / frozen-open (2026-12-30): the page's process is alive but stopped in the
 * middle of a run. The run is the bridge's: it goes on, and the page shows where it really is as soon as it can. */
(function () {
  const { log, q, qa, txt, st, sleep, check, until, hands, ask, shot, at, post } = QA;
  const RUFF = 'uv:ruff', BREW = 'machine:laptop:brew', SAMBA = 'ha:update.samba_share_update', OS = 'ha:update.home_assistant_operating_system_update';
  const IDS = [OS, BREW, SAMBA, RUFF];
  const restart = () => qa('.hero .actions .btn').find(b => /Restart now/.test(b.textContent));
  const where = () => `${st().view} | ${txt('#brand-sub')} | ${qa('.step').map(s => txt('.t', s) + ':' + s.className.split(' ')[1]).join(', ')} | ` + IDS.map(id => id.split(':').pop().slice(0, 12) + ':' + ((st().ewRuns[id] || {}).phase || 'waits')).join(', ');
  // what the page says about each row against what the bridge last said of the run
  async function honest(what) {
    const t0 = Date.now();
    await until(() => !!st().run && st().run.lanes.every(l => l.ids.every(id => l.done.includes(id) === ((st().ewRuns[id] || {}).phase === 'done'))), what + ': every row says what the run says', 1500);
    await until(() => !restart() || restart().disabled === (st().run.phase !== 'over'), what + ': Restart now is offered only when everything is over', 1500);
    log(what + ': true after ' + (Date.now() - t0) + ' ms');
  }
  async function begin() {
    await until(() => q(`.ew-row[data-id="${BREW}"] .cb`), 'the list is up');
    st().selected.clear();
    qa('.row:not(.cluster):not(.routine) > .cb[data-action="toggle-row"]:not(.disabled)')[0].click();
    IDS.forEach(id => q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click());
    q('[data-action="update-now"]').click();
    await until(() => st().run && st().ewRuns[BREW] && st().ewRuns[OS], 'three places work');
    await QA.settled(() => IDS.filter(id => (st().ewRuns[id] || {}).phase === 'running').length, 1000);
  }
  async function thawed(asked, clicks) {
    const t0 = Date.now();
    await until(() => Date.now() - t0 > 400, '');
    log('0.4 s after the thaw: ' + where());
    await honest('after the thaw');
    const a = await until(() => QA.answers().find(x => x.n === asked), 'the hands are done');
    log('while it was frozen: ' + JSON.stringify(a.steps.map(s => s.pids || s.seen || s.frame && s.frame.w || s.pressed || 0)));
  }
  async function toTheEnd() {
    await until(() => st().run && st().run.phase === 'over', 'the run is over', 60000);
    await honest('at the end');
    log('the end: ' + where());
    check(st().view === 'done' && !!restart() && !restart().disabled, 'the result is on screen and the restart is offered');
    check(IDS.every(id => (st().ewRuns[id] || {}).ok === true) && st().ewTicked.size === 0, 'all four rows are done, nothing is ticked any more');
    QA.fine('the result');
    await shot(SCENARIO + '-result');
  }
  QA.start(async () => {
    if (st().run) {                                       // frozen-open: the new page
      log('a new page: ' + where());
      check(/open|alone/.test(SCENARIO) && st().view !== 'updates', 'the new page shows the run');
      await honest('the new page');
      check(st().run.phase === 'running', 'and it still goes on');
      await shot(SCENARIO + '-new');
      return toTheEnd();
    }
    await begin();
    const theme = QA.theme(), [x, y] = at('#theme-btn'), click = { do: 'click', x, y, ih: innerHeight };
    const mid = [Math.round(innerWidth / 2), Math.round(innerHeight / 2)];
    log('frozen now: ' + where());
    let gap = 0, last = Date.now();
    const beat = setInterval(() => { gap = Math.max(gap, Date.now() - last); last = Date.now(); }, 50);
    if (SCENARIO === 'frozen-open') { ask({ do: 'seq', steps: [{ do: 'stop' }, { do: 'wait', ms: 6000 }, { do: 'snap', name: 'frozen-open-stopped' }, { do: 'open' }] }); return new Promise(() => {}); }
    if (SCENARIO === 'frozen-alone') { ask({ do: 'stop' }); return new Promise(() => {}); }
    // somebody clicks at a window that does not answer: an even number on the theme button, some in the middle
    const steps = [{ do: 'stop' }, { do: 'wait', ms: 4000 }, click, click, Object.assign({}, click, { x: mid[0], y: mid[1] })];
    steps.push(...(SCENARIO === 'frozen' ? [{ do: 'wait', ms: 14000 }] : [{ do: 'until', log: 'run 1: pc is done' }, { do: 'until', log: 'run 1: ha is done' }, { do: 'until', log: 'run 1: m:laptop is done' }, { do: 'wait', ms: 3000 }]), { do: 'cont' });
    let clicks = 0; q('#theme-btn').addEventListener('click', () => { clicks++; });
    const id = ask({ do: 'seq', steps });
    await until(() => gap > 5000, 'the page stood still', 70000);
    clearInterval(beat);
    log(`it stood still for ${Math.round(gap / 1000)} s`);
    check(gap > (SCENARIO === 'frozen' ? 17000 : 7000), 'for as long as it was meant to');
    await thawed(id);
    await until(() => clicks === 2 && QA.theme() === theme, 'the two clicks on the theme button both counted, late');
    if (SCENARIO === 'frozen') {
      check(st().run.phase === 'running', 'the run still goes on');
      await shot('frozen-thawed');
    } else check(st().run && st().run.phase === 'over' && st().view === 'done', 'the run ended meanwhile and the result is there at once');
    await toTheEnd();
  });
})();
