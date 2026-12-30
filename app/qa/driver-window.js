/* Driver for qa-e2e.sh window / window-result / window-fix / window-password (2026-12-30): in every phase the window gets smaller, larger,
 * maximised, back, and (while something runs) closed and opened again. After each the page has to have the window's
 * width, on the SCREEN too: a small square in the page's lower right corner must be in the window's lower right corner. */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, hands, ask, shot, post, press } = QA;
  const RED = '#ff00aaff';
  const mark = document.createElement('div');
  mark.style.cssText = 'position:fixed;right:20px;bottom:0;width:26px;height:12px;background:#ff00aa;z-index:99999;pointer-events:none';
  document.body.appendChild(mark);
  let slowest = 0;
  const CORNER = { right: 33, bottom: 6, want: RED }, LIMIT_MS = 1500; let limit = LIMIT_MS;
  async function follows(what, a, past) {      // past: other sizes came after it, so the page cannot be asked
    const want = a.frame.w;
    if (a.followed === undefined) { const c = await hands({ do: 'colour', ...CORNER }); a = { frame: c.frame, colour: c.colour, followed: c.ms }; }
    if (!past) await until(() => innerWidth === want, '', 4000);
    slowest = Math.max(slowest, a.followed);
    check((past || innerWidth === want) && a.colour === RED && a.followed < limit, `${what}: the page has the window's size, ${want}x${a.frame.h} (${past ? '' : `page ${innerWidth}, `}on the screen after ${a.followed} ms${a.colour === RED ? '' : ', the corner is ' + a.colour})`);
  }
  // modal: a native box is over the page (what is under it is dimmed, so the corner's colour is not the square's)
  async function walk(phase, { reopen, modal } = {}) {
    if (!modal) limit = Math.round(LIMIT_MS * await QA.pace(phase));
    const alive = async (what, a) => { const f = a.frame; if (modal) { await until(() => innerWidth === f.w, `${phase}, ${what}: the page follows under the box`, 4000); } else { await follows(`${phase}, ${what}`, a); QA.fine(`${phase}, ${what}`); } };
    for (const [what, m] of [['small', { do: 'resize', w: 660, h: 560 }], ['large', { do: 'resize', w: 1500, h: 900 }], ['maximised', { do: 'maximize' }], ['back', { do: 'unmaximize' }], ['as before', { do: 'resize', w: 1100, h: 760 }]]) {
      const a = await hands(modal ? m : { ...m, corner: CORNER });
      if (!check(a && a.frame && a.frame.w, `${phase}: ${what}`)) continue;
      await alive(what, a);
      if (what === 'small' || what === 'maximised') { await hands({ do: 'snap', name: `${SCENARIO}-${phase.replace(/ /g, '-')}-${what}-${theme()}` }); if (what === 'small') q('#theme-btn').click(); }
    }
    q('#theme-btn').click();
    if (!reopen) return;
    const a = await hands({ do: 'seq', steps: [{ do: 'close' }, { do: 'wait', ms: 1500 }, { do: 'open' }] });
    check(a.steps[0].frame && !a.steps[0].frame.w && a.steps[2].frame.w > 0, `${phase}: closed (gone from the screen) and opened again`);
    log(`${phase}: it came back ${a.steps[2].frame.w}x${a.steps[2].frame.h}`);
    check(a.steps[2].frame.w === 1100, `${phase}: and it has the size it had`);
    await alive('opened again', { frame: a.steps[2].frame });
  }
  const run = {
    window: async () => {
      await until(() => q('.ew-row[data-id="npm:pnpm"] .cb'), 'the list is up');
      if (SCENARIO === 'window') await walk('list');
      ['npm:pnpm', 'ha:update.samba_share_update'].forEach(id => q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click());
      // asked for before the run starts and timed outside: the first burst of output is when the window once stood still
      const burst = SCENARIO === 'window' && hands({ do: 'seq', steps: [{ do: 'wait', ms: 2500 }, { do: 'resize', w: 1400, h: 800, corner: CORNER }, { do: 'wait', ms: 700 }, { do: 'resize', w: 1100, h: 760, corner: CORNER }] }, 60000);
      q('[data-action="update-now"]').click();
      if (burst) { const a = await burst; await follows('the first burst, larger', a.steps[1], true); await follows('the first burst, smaller', a.steps[3], true); }
      await until(() => st().apply && st().apply.log.length > 50, 'output comes in');
      if (SCENARIO === 'window') await walk('running', { reopen: true });
      const n = st().apply.steps.find(s => s.id === 'install').detail;
      await until(() => st().apply.steps.find(s => s.id === 'install').detail !== n, '', 5000);
      check(st().apply.steps.find(s => s.id === 'install').detail !== n && st().run.phase === 'running', 'the run went on all the time, and the page still shows it: ' + n);
      await hands({ do: 'touch', name: 'flood-enough' });
      await until(() => st().view === 'done' && st().run && st().run.phase === 'over', 'the result', 20000);
      check(!st().apply.failed && ['npm:pnpm', 'ha:update.samba_share_update'].every(id => st().ewRuns[id].ok), 'all of it went well');
      if (SCENARIO === 'window') return;
      await walk('result');
      q('.hero .actions [data-action="restart-later"]').click();
      await until(() => st().view === 'loading', 'checking');
      await walk('checking');
      // the bar and the grey rows move for as long as it checks: that is not idle, so the scenario ends after it
      await hands({ do: 'touch', name: 'collect-enough' });
      await until(() => st().view === 'updates', 'the check is over, the list is back', 30000);
    },
    'window-fix': async () => {
      await until(() => q('[data-action="update-now"]:not([disabled])'), 'the list is up');
      q('[data-action="update-now"]').click();
      await until(() => q('.hero.result [data-action="fix-it"]'), 'the update failed', 30000);
      await walk('failed');
      q('[data-action="fix-it"]').click();
      await until(() => st().view === 'doctor' && st().doctor.log.length > 1, 'Fix it looks into it');
      await walk('fix it', { reopen: true });
      check(st().view === 'doctor', 'Fix it is still on screen: ' + txt('#brand-sub'));
      await until(() => q('.doctor-result'), 'what it found', 60000);
      await walk('diagnosis');
    },
    'window-password': async () => {
      const BREW = 'machine:laptop:brew';
      await until(() => q(`.ew-row[data-id="${BREW}"] [data-action="ew-update"]`), 'the list is up');
      q(`.ew-row[data-id="${BREW}"] [data-action="ew-update"]`).click();
      await sleep(900);
      await walk('password box', { modal: true });
      post({ cmd: 'qaPassword', text: 'qa-c4nary-pw', press: 'ok' });
      await until(() => (st().ewRuns[BREW] || {}).phase === 'done', 'the password was taken and the update ran', 30000);
      check(st().ewRuns[BREW].ok, 'and went well');
      // a second box, for a ticked run; closing the window then ends it: nothing has started
      q('.ew-row[data-id="machine:nas:apt"] .cb[data-action="ew-tick"]').click(); st().selected.clear();
      q('[data-action="update-now"]').click();
      await until(() => st().run && st().run.phase === 'asking', 'the box before a run');
    },
  };
  QA.start(async () => { await run[SCENARIO === 'window-result' ? 'window' : SCENARIO](); log(`the slowest the screen followed: ${slowest} ms (limit in the last phase ${limit})`); });
})();
