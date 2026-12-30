/* What the window scenarios share (2026-12-30; qa-e2e.sh puts it in front of driver-window.js and its siblings).
 * QA_ANSWERS is the file app/qa/hands.py answers in. */
const QA = (function () {
  const log = (m) => console.log('[QA] ' + SCENARIO + ': ' + m);
  const q = (s, r) => (r || document).querySelector(s), qa = (s, r) => [...(r || document).querySelectorAll(s)];
  const txt = (s, r) => ((typeof s === 'string' ? q(s, r) : s) || { textContent: '' }).textContent.replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const st = () => window.rivet.state;
  const theme = () => document.documentElement.getAttribute('data-theme');
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const painted = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)));
  let bad = 0, n = 0;
  const check = (c, what) => { if (c) log('ok: ' + what); else { bad++; log('CHECK FAILED: ' + what); } return !!c; };
  async function until(pred, what, ms) {
    const t0 = Date.now();
    for (;;) {
      let v = null; try { v = await pred(); } catch (e) { /* not there yet */ }
      if (v) { if (what) log('ok: ' + what); return v; }
      if (Date.now() - t0 > 3 * (ms || 15000)) { bad++; log('CHECK FAILED (waited ' + Math.round((Date.now() - t0) / 1000) + ' s): ' + (what || pred)); return null; }
      await sleep(50);
    }
  }
  // ---- the hands: ask, and wait for the answer
  function answers() {
    const x = new XMLHttpRequest(); x.open('GET', 'file://' + QA_ANSWERS + '?' + Date.now() + Math.random(), false); x.send();
    return x.responseText.trim().split('\n').filter(Boolean).map(l => JSON.parse(l));
  }
  try { n = Math.max(0, ...answers().map(a => a.n)) + 1; } catch (e) { /* no file yet */ }      // a page loaded again counts on
  const ask = (m) => { m.n = ++n; console.log('[HANDS] ' + JSON.stringify(m)); return m.n; };
  const hands = async (m, ms) => { const id = ask(m); const a = await until(() => answers().find(x => x.n === id), '', ms || 20000); if (!a || a.error) throw new Error('hands: ' + m.do + ': ' + (a ? a.error : 'no answer')); return a; };
  // a click with the real mouse in the middle of what is there NOW; watch = [x, y] of the page: how long until it shows
  function at(e) { const r = (typeof e === 'string' ? q(e) : e).getBoundingClientRect(); return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)]; }
  const press = (e, more) => { const [x, y] = Array.isArray(e) ? e : at(e); return hands(Object.assign({ do: 'click', x, y, ih: innerHeight }, more || {})); };
  // ---- how fast is this PC right now? (2026-12-30, round 2) Limits are for a quiet one; on a busy one they are
  // multiplied, never by more than PACE_MAX. Nothing in here goes through Rivet's own code, or a page that got
  // slow would raise its own limit: `crowd` is measured by a process outside, `glass` is a real click on a plain
  // page of our own over the window (the mouse, WebKit, the compositor, the screen), `work` is a table built out of sight.
  const PACE_MAX = 5, QUIET = { glass: 60, work: 30 };
  let _pace = { x: 1, glass: 0, work: 0, crowd: 1 };
  async function pace(why) {
    const box = document.createElement('div'); let on = false;
    box.style.cssText = 'position:fixed;inset:0;overflow:hidden;font:14px sans-serif;color:#fff;background:#00aa88;z-index:99999';
    box.innerHTML = '<p style="margin:0 30px">a plain line of text, as long as a row of a list is, once more and once more</p>'.repeat(60);      // a click redraws a whole window, as one in Rivet does
    ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click'].forEach(t => box.addEventListener(t, e => { e.stopPropagation(); if (t === 'click') { on = !on; box.style.background = on ? '#aa0088' : '#00aa88'; } }));
    document.body.appendChild(box);
    const glass = [], work = [];
    try {
      await press(box); await settled(() => on, 100);      // the first click after a start draws much for the first time: not counted
      for (let i = 0; i < 3; i++) { const r = box.getBoundingClientRect(); const a = await press(box, { watch: [Math.round(r.left + 12), Math.round(r.top + 300)] }); if (a.glass == null) throw new Error('pace: a click on our own page did not show: the harness is broken, not the page'); glass.push(a.glass); }
      for (let i = 0; i < 5; i++) {
        const t = performance.now(), d = document.createElement('div'); d.style.cssText = 'position:fixed;left:-3000px;width:900px';
        d.innerHTML = '<div style="display:flex"><b>name</b><span>one two three</span></div>'.repeat(1500); document.body.appendChild(d); void d.offsetHeight; work.push(performance.now() - t); d.remove(); await sleep(20);
      }
    } finally { box.remove(); }
    const c = (await hands({ do: 'crowd' })).crowd, w = work.sort((a, b) => a - b)[2], g = Math.max(...glass);
    const raw = Math.max(1, g / QUIET.glass, w / QUIET.work, c);
    _pace = { x: Math.min(PACE_MAX, raw < 1.25 ? 1 : raw), glass: g, work: w, crowd: c };
    log(`pace${why ? ', ' + why : ''}: limits x${_pace.x.toFixed(1)}${_pace.x > 1 ? ' (the PC is busy' + (raw > PACE_MAX ? `, x${raw.toFixed(1)}, more than x${PACE_MAX} is not given` : '') + ')' : ' (the PC is quiet)'}: a plain click ${glass.join(', ')} ms, plain work ${w.toFixed(0)} ms, crowd ${c}`);
    return _pace.x;
  }
  // `take` measures once: [ms, words], ms null = never shown. The pace is read right before; after a miss it is read again
  // (the PC may have got busy meanwhile, the busier of the two counts), then all is measured again, three times at
  // most: what is slow because of the page is slow every time.
  async function within(what, limit, take) {
    for (let i = 1; ; i++) {
      let x = await pace(what); const [ms, words] = await take(), good = () => ms != null && ms <= limit * x;
      if (!good()) x = Math.max(x, await pace(what + ', after a miss'));
      const ok = good(), max = Math.round(limit * x);
      if (ok || i === 3) return check(ok, `${what}: ${words}, limit ${max} ms (${limit} x${x.toFixed(1)}${i > 1 ? ', measured ' + i + ' times' : ''})`);
      log(`${what}: ${words}, over ${max} ms, once more`);
    }
  }
  // a value once it has stopped changing: the same for `ms` and for 10 frames of the page
  async function settled(get, ms) {
    let was = get(), t = Date.now(), frames = 0; const end = Date.now() + 20000;
    while (Date.now() < end && (Date.now() - t < (ms || 500) || frames < 10)) { await painted(); frames++; const now = get(); if (now !== was) { was = now; t = Date.now(); frames = 0; } await sleep(15); }
    return was;
  }
  const shot = async (name) => { post({ cmd: 'qaShot', name: name + '-' + theme() }); await sleep(700); };
  // ---- is everything where it can be read and clicked? returns a list of complaints
  const seen = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const nameOf = (e) => (e.dataset && e.dataset.action || e.className || e.tagName) + ' "' + txt(e).slice(0, 40) + '"';
  function fits() {
    const W = innerWidth, H = innerHeight, out = [];
    if (document.documentElement.scrollWidth > W + 1) out.push('the page is wider than the window: ' + document.documentElement.scrollWidth + ' > ' + W);
    const win = q('#window').getBoundingClientRect();
    if (Math.abs(win.width - W) > 1 || Math.abs(win.height - H) > 1) out.push('the page is ' + win.width + 'x' + win.height + ' in a window of ' + W + 'x' + H);
    const modal = q('#overlay .backdrop');
    const clip = (e) => { for (let p = e.parentElement; p; p = p.parentElement) { const s = getComputedStyle(p); if (/auto|scroll/.test(s.overflowY) && p.scrollHeight > p.clientHeight) { const r = p.getBoundingClientRect(); return [r.top, r.bottom]; } } return [0, H]; };
    for (const e of qa('button, .btn, a, .cb, select, .chip, .stat, .badge, h1, .brand-name, .brand-sub, .t, .ew-sub-t, .then-sum, .drawer-h, .toast, .applying-note, .then-note, .rebootline')) {
      if (!seen(e) || (modal && !modal.contains(e) && !e.classList.contains('toast'))) continue;
      const r = e.getBoundingClientRect(), [top, bottom] = clip(e);
      if (r.left < -1 || r.right > W + 1) out.push('outside the window: ' + nameOf(e) + ' at ' + Math.round(r.left) + '..' + Math.round(r.right) + ' of ' + W);
      const s = getComputedStyle(e);
      if (e.scrollWidth > e.clientWidth + 1 && s.display !== 'inline' && (s.overflowX !== 'visible' || e.tagName === 'BUTTON') && !(s.textOverflow === 'ellipsis' && e.title)) out.push('cut off: ' + nameOf(e) + ' needs ' + e.scrollWidth + ', has ' + e.clientWidth);
      if (!/^(BUTTON|A|SELECT)$/.test(e.tagName) && !e.classList.contains('cb')) continue;
      const x = r.left + r.width / 2, y = r.top + r.height / 2;
      if (y < top || y > bottom || y > H || y < 0) continue;            // scrolled away: reachable by scrolling
      const hit = document.elementFromPoint(x, y);
      if (hit && hit !== e && !e.contains(hit) && !hit.contains(e) && !hit.closest('.dropdown')) out.push('covered: ' + nameOf(e) + ' by ' + nameOf(hit));
    }
    // two buttons on top of each other
    const bs = qa('button').filter(seen).filter(e => !modal || modal.contains(e)).map(e => [e, e.getBoundingClientRect()]).filter(([e, r]) => { const [t, b] = clip(e); return r.top >= t - 1 && r.bottom <= b + 1; });
    for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
      const [a, x] = bs[i], [b, y] = bs[j];
      if (!a.contains(b) && !b.contains(a) && x.left < y.right - 1 && y.left < x.right - 1 && x.top < y.bottom - 1 && y.top < x.bottom - 1 && !a.closest('.dropdown') && !b.closest('.dropdown')) out.push('overlap: ' + nameOf(a) + ' and ' + nameOf(b));
    }
    return [...new Set(out)];
  }
  const fine = (what) => { const xs = fits(); check(!xs.length, what + ' (' + innerWidth + 'x' + innerHeight + '): nothing cut off or covered' + (xs.length ? ': ' + xs.slice(0, 6).join(' | ') : '')); return xs; };
  const end = () => log(bad ? 'DRIVER FAILED (' + bad + ')' : 'DRIVER DONE');
  const start = (fn) => setTimeout(() => { fn().catch(e => { bad++; log('CHECK FAILED: ' + (e.stack || e)); }).then(end); }, 600);
  const failed = () => bad;
  return { log, q, qa, txt, post, st, theme, sleep, painted, check, until, answers, ask, hands, at, press, shot, seen, nameOf, fits, fine, end, start, failed, pace, within, settled };
})();
