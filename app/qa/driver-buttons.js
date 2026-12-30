/* Driver for qa-e2e.sh buttons / buttons-dark / buttons-run / buttons-fix (2026-12-30): every button, link and checkbox of every main screen is
 * pressed once, and what it opens too (the menu, Preferences, a row's details, a question). The app is brought to
 * the screen for real; then the bridge goes deaf (qaDeaf: it writes down what the page asks and does nothing) and
 * the page is put back to where it was after every press, so nothing a press asks for ever happens.
 * A press has to change something on the page or ask the app for something. A grey button has to say why. */
(function () {
  const { log, q, qa, st, theme, sleep, check, until, hands, post, shot, seen } = QA;
  const HOST = window.webkit.messageHandlers.rivet, tell = HOST.postMessage.bind(HOST), receive = window.rivet.receive;
  let sent = [], errors = [], away = [];
  HOST.postMessage = (m) => { sent.push(m); return tell(m); };
  const err = console.error; console.error = (...a) => { errors.push(a.join(' ').slice(0, 300)); err.apply(console, a); };
  window.addEventListener('error', e => errors.push(e.message));
  document.addEventListener('click', e => { const a = e.target.closest && e.target.closest('a[href]'); if (a && !e.defaultPrevented) { away.push(a.href); e.preventDefault(); } });
  const label = (e) => (e.innerText || e.title || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  const sig = (e) => [e.dataset.action || e.id || e.tagName, ...Object.entries(e.dataset).filter(([k]) => k !== 'action').map(([, v]) => v), e.dataset.action === 'toggle-theme' ? '' : label(e)].join('|').slice(0, 220);
  const all = () => qa('[data-action], button, a[href], select, input').filter(e => seen(e) && !e.classList.contains('backdrop'));
  const off = (e) => e.disabled || e.classList.contains('disabled') || (e.tagName === 'LABEL' && !!e.querySelector('.cb.disabled'));
  // pressing what is already chosen changes nothing, and may
  const chosen = (e) => /true/.test(e.getAttribute('aria-checked') || e.getAttribute('aria-selected') || e.getAttribute('aria-pressed') || '') || /(^|\s)(on|active|sel|selected)(\s|$)/.test(e.className);
  const look = () => document.documentElement.outerHTML + qa('*').filter(e => e.scrollTop).map(e => e.className + e.scrollTop).join() + (document.activeElement || {}).id;
  const root = document.documentElement, attrs = () => root.getAttributeNames().map(k => [k, root.getAttribute(k)]);
  let face = [];
  const home = (snap) => { const s = st(); root.getAttributeNames().forEach(k => root.removeAttribute(k)); face.forEach(([k, v]) => root.setAttribute(k, v)); if (s.toastTimer) clearTimeout(s.toastTimer); for (const k of Object.keys(s)) if (!(k in snap)) delete s[k]; Object.assign(s, structuredClone(snap)); if (document.activeElement) document.activeElement.blur(); window.rivet.render(); };
  const settle = () => new Promise(r => setTimeout(r, 12));
  // a press that opens nothing new needs no second visit
  const press = async (e) => {
    if (e.tagName === 'SELECT') { e.selectedIndex = (e.selectedIndex + 1) % e.options.length; e.dispatchEvent(new Event('change', { bubbles: true })); return; }
    if (e.tagName === 'INPUT') { e.focus(); e.value = 'ker'; e.dispatchEvent(new Event('input', { bubbles: true })); return; }
    e.click();
  };
  async function sweep(screen, quiet) {
    face = attrs();
    const where = `${screen}, ${theme()}, ${innerWidth} px`, t0 = Date.now();
    const known = new Set(), dead = [], grey = [], cut = new Set(), bad = []; let n = 0;
    // a way: the presses that lead to a view. Each view is one press further than the one it was found in.
    const ways = [[]];
    const go = async (way) => { home(quiet); await settle(); for (const s of way) { const e = all().find(x => sig(x) === s); if (!e) return false; await press(e); await settle(); } return true; };
    while (ways.length && Date.now() - t0 < 300000) {      // 45 s on a quiet PC; the cap is only against a sweep without an end
      const way = ways.shift();
      if (!await go(way)) continue;
      if (screen !== 'list' && st().view === 'updates') continue;            // the list has its own turn
      const fresh = all().filter(e => !known.has(sig(e))).map(e => [sig(e), label(e) || e.dataset.action || e.id]);
      if (!fresh.length) continue;
      QA.fits().forEach(x => cut.add(x));
      for (const [s, name] of fresh) {
        if (known.has(s)) continue;
        known.add(s);
        await go(way);
        const e = all().find(x => sig(x) === s);
        if (!e) continue;
        const what = `${name} (${s.split('|')[0]}${way.length ? ', after ' + way.map(w => w.split('|')[0]).join(' > ') : ''})`;
        if (off(e)) { const why = e.title || (e.closest('[title]') || {}).title; if (!why) grey.push(what); continue; }
        n++; sent = []; errors = []; away = [];
        const was = look(), free = chosen(e);
        await press(e); await settle();
        for (let k = 0; k < 20 && !free && look() === was && !sent.length; k++) await sleep(75);
        if (look() === was && !sent.length && !free) dead.push(what);
        if (errors.length) bad.push(what + ': ' + errors[0]);
        if (away.length) bad.push(what + ': would leave the page for ' + away[0]);
        if (way.length < 3 && all().some(x => !known.has(sig(x)))) ways.push([...way, s]);
      }
    }
    home(quiet); await settle();
    const say = (xs, good, ill) => check(!xs.length, `${where}: ${xs.length ? xs.length + ' ' + ill + ': ' + xs.slice(0, 12).join(' || ') : good}`);
    const took = `${n} buttons and links pressed in ${((Date.now() - t0) / 1000).toFixed(1)} s`;
    if (ways.length) check(false, `${where}: TIME RAN OUT, this says nothing about a button: ${took}, ${ways.length} views not looked at`);
    else log(`ok: ${where}: ${took}`);
    say(dead, 'every one did something', 'did nothing and said nothing');
    say(grey, 'every grey one says why', 'grey without a word');
    say([...cut], 'nothing cut off or covered', 'cut off or covered');
    say(bad, 'no error in the console', 'errors');
  }
  // light in a window of ordinary size, dark in a small one; what the bridge says meanwhile is read afterwards
  async function both(screen, only) {
    const later = [];
    post({ cmd: 'qaDeaf', on: true }); window.rivet.receive = (m) => later.push(m);
    const freeze = () => structuredClone(Object.assign({}, st(), { toast: null, toastTimer: null }));
    let quiet = freeze();
    if (theme() !== 'light') { q('#theme-btn').click(); quiet = freeze(); await sleep(200); }
    if (only !== 'dark') { await sweep(screen, quiet); await shot(SCENARIO + '-' + screen.replace(/\W+/g, '-')); }
    q('#theme-btn').click(); quiet = freeze();
    await hands({ do: 'resize', w: 700, h: 760 }); await until(() => innerWidth === 700, '', 5000); await sleep(200);
    if (only !== 'light') await sweep(screen, quiet);
    await shot(SCENARIO + '-' + screen.replace(/\W+/g, '-'));
    await hands({ do: 'resize', w: 1280, h: 860 }); await until(() => innerWidth === 1280, '', 5000); q('#theme-btn').click();
    window.rivet.receive = receive; post({ cmd: 'qaDeaf', on: false }); later.forEach(m => receive(m)); await sleep(200);
  }
  const run = {
    buttons: async () => {
      await until(() => q('.ew-row[data-id^="machine:"]') && q('[data-action="update-now"]:not([disabled])'), 'the list is up');
      await sleep(1500);
      await both('list', SCENARIO === 'buttons' ? 'light' : 'dark');
    },
    'buttons-run': async () => {
      await until(() => q('.ew-row[data-id="machine:laptop:brew"]') && q('[data-action="update-now"]:not([disabled])'), 'the list is up');
      ['machine:laptop:brew', 'ha:update.samba_share_update', 'uv:ruff'].forEach(id => q(`.ew-row[data-id="${id}"] .cb[data-action="ew-tick"]`).click());
      q('[data-action="update-now"]').click();
      await until(() => st().run && st().run.phase === 'running' && st().apply.log.length > 2 && Object.keys(st().ewRuns).length, 'it runs');
      await both('running');
      await until(() => st().view === 'done' && st().run && st().run.phase === 'over', 'the result', 60000);
      check(!st().apply.failed, 'and it went well');
      await both('result ok');
    },
    'buttons-fix': async () => {
      await until(() => q('[data-action="update-now"]:not([disabled])'), 'the list is up');
      q('[data-action="update-now"]').click();
      await until(() => q('.hero.result [data-action="fix-it"]'), 'the update failed', 30000);
      await both('result failed');
      q('[data-action="fix-it"]').click();
      await until(() => st().view === 'doctor' && st().doctor.log.length > 1, 'Fix it looks into it');
      await both('Fix it working');
      await until(() => q('.doctor-result'), 'what it found', 60000);
      await both('Fix it answer');
    },
  };
  QA.start(run[SCENARIO === 'buttons-dark' ? 'buttons' : SCENARIO]);
})();
