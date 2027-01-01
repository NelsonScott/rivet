/* Rivet UI — vanilla-JS state machine driven by the app↔UI bridge in CONTRACT.md.
 *
 * In:  window.rivet.receive({type:"state"|"settings"|"progress"|"held"|"error", ...})
 * Out: window.webkit.messageHandlers.rivet.postMessage(JSON.stringify({cmd, ...}))
 *
 * With ?mock=1 there is no host: sample-state.json is loaded and a fake progress
 * stream is generated locally, so the page works in a plain browser.
 */
(function () {
  'use strict';

  const params = new URLSearchParams(location.search);
  const MOCK = params.get('mock') === '1';
  const FORCE_THEME = ['dark', 'light'].includes(params.get('theme')) ? params.get('theme') : null;
  const HOST = (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rivet) || null;

  /* ------------------------------------------------------------------ */
  /* State                                                               */
  /* ------------------------------------------------------------------ */
  const DEFAULT_SETTINGS = { check_interval_min: 60, notify: true, red_includes_reboot: false, theme: 'system', look: 'periwinkle', type_size: 'compact', show_containers: false, ai_triage: false };

  /* Looks (2026-10-31): style.css is Periwinkle; each other look is ui/looks/<id>.css re-pointing the
     same custom properties under :root[data-look="<id>"]. Light/dark stays separate (data-theme).
     sw = the picker's mini preview per theme: [chrome, ground, card, accent, text] (keep in step with
     the look's CSS; qa/looks-contrast.py checks the CSS itself). Nothing is fetched: a look's face is
     used when it is installed on the system (Fedora packages it), else the stack falls back to the
     bundled Inter. Periwinkle's Manrope is bundled (fonts/Manrope.woff2). */
  const LOOKS = [
    { id: 'periwinkle', name: 'Periwinkle', blurb: 'Today’s look: cool white, periwinkle gradient, Manrope', font: "'Manrope','Inter',sans-serif",
      sw: { light: ['#f5f6fa', '#f5f6fa', '#ffffff', '#5b7cfa', '#171a22'], dark: ['#0b0c10', '#0b0c10', '#14151a', '#6b7cf8', '#eef0f6'] } },
    { id: 'nord', name: 'Nord', blurb: 'Polar night or snow storm, frost blue, three quiet layers, Fira Sans', font: "'Fira Sans','Inter',sans-serif",
      sw: { light: ['#e5e9f0', '#eceff4', '#f9fafc', '#4c6e9a', '#2e3440'], dark: ['#262b35', '#2e3440', '#3b4252', '#88c0d0', '#eceff4'] } },
    { id: 'poster', name: 'Poster', blurb: 'The beaver’s palette: cream, ink band, navy action, red rule, Archivo', font: "'Archivo','Inter',sans-serif",
      sw: { light: ['#171614', '#eee5d1', '#f8f2e4', '#1f3a6e', '#171614'], dark: ['#0b0a09', '#1f1c18', '#29251f', '#3a5fa3', '#f4ebd8'] } },
    { id: 'workshop', name: 'Workshop', blurb: 'Warm greys, oxblood buttons, amber links, IBM Plex', font: "'IBM Plex Sans','Inter',sans-serif",
      sw: { light: ['#e8e2d9', '#f2eee8', '#fbf9f6', '#7e2833', '#24201c'], dark: ['#1c1a18', '#252220', '#2f2b28', '#a33a47', '#f2ebe3'] } },
    { id: 'terminal', name: 'Terminal', blurb: 'Near-black or paper, one indigo, mono metadata, tighter rows', font: "'JetBrains Mono',monospace",
      sw: { light: ['#eeeff2', '#f6f7f9', '#ffffff', '#4f46e5', '#16171c'], dark: ['#0b0c0f', '#101116', '#15171d', '#5b5ee6', '#dadde4'] } },
  ];
  const lookById = (id) => LOOKS.find(l => l.id === id) || LOOKS[0];
  const FORCE_LOOK = LOOKS.some(l => l.id === params.get('look')) ? params.get('look') : null;
  function readLS(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function writeLS(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode, blocked storage */ } }

  const state = {
    doc: null,                  // the state.json document
    settings: Object.assign({}, DEFAULT_SETTINGS),
    view: 'boot',               // boot | updates | loading | empty | applying | done | error | held
    selected: new Set(),
    expanded: new Set(),        // item ids (and cluster ids) whose notes/reasoning are open
    openClusters: new Set(),    // cluster ids whose member list is open
    routineOpen: readLS('rivet.routineOpen') === '1',   // the "Routine updates" accordion
    ewOpen: new Set(),          // Other-software row ids whose details are open (not pruned by state pushes)
    shakes: {},                 // system update id -> the package in it that makes other machines and Home Assistant wait (lanes.SHAKES)
    ewRuns: {},                 // Other-software row id -> {phase: running|done, lines, msg, pct, ok, summary, restart}
    ewConfirm: null,            // the row id whose major-update confirmation is open
    ewBulkAsk: null,            // {group, ids}: the "Update the safe ones" confirmation on screen
    ewRemoveAsk: null,          // the row id whose Remove confirmation is on screen (otherRemove)
    ewRemovePkg: null,          // and, on another machine, the package it is about ("cask:rar")
    run: null,                  // 2026-12-30: the run as the bridge reports it, see onRun; the page only shows it
    dropped: false,             // the run could not start: the next error is the reason, a line over the list
    starting: false,            // Update now was clicked and the bridge has not answered yet
    ewBatch: null,              // {ticked, ids, done, stopping, lanes}: the Other-software rows of a run in progress
    ewHaRestart: null,          // {phase, msg}: rivet-apply --ha-restart running (after an integration install)
    ewRestartAsk: null,         // the row id whose "Restart Home Assistant?" confirm is open
    leftTick: false,            // 2026-12-30: "remove the packages nothing needs any more" is ticked; only a direct click ticks it
    leftOpen: false,            // and its details are open
    leftKeeping: null,          // "name.arch" (Keep it / Offer it again) or "p:name.arch" (Remove it too / Leave it) was clicked, the fresh state has not come yet
    ewTicked: new Set(),        // Other-software row ids ticked for Update now (2026-11-10): only a direct click ticks one
    localAsk: null,             // 2026-12-29: {id, name, text, label}: a local action waits for Continue / Not now
    mgChanged: new Set(),       // 2026-12-27 r: machine ids whose "What changed" is open
    mgKeeping: null,            // "<machine>|<package>": Keep it was clicked, the fresh state has not come yet
    mgRoutine: null,            // the machine id whose routine question was just answered, until the fresh state
    query: '',
    menuOpen: false,
    modal: null,                // 'settings' | null
    toast: null,
    toastTimer: null,
    apply: null,                // { steps, byId, log, result, failed, planned }
    held: null,                 // a held-back trial in progress, see startHeld()
    doctor: null,               // "Fix it": Claude's diagnosis / the fix run, see newDoctor()
    error: null,
    checking: false,            // doc.status === "checking" while the list stays on screen (hourly check)
    checkingSince: null,        // when this UI first saw the current "checking" document
    checkStartedAt: null,       // when THIS UI asked for a check (the app's stub keeps the old generated_at)
    staleCheck: false,          // a "checking" document nobody is working on any more
    listStale: false,           // the groups on screen predate an apply/trial: skeleton, not the list, while re-checking
    caps: { claude: null },     // 2026-11-01: {"type":"caps"}; claude false = no Claude Code CLI, Fix it is not offered
    health: null,               // 2026-11-01: health.json {checked_at, checks:[{id,title,detail,fix_label}]}
    version: null,              // 2026-12-27 j: {text, started_at, disk: null | {text, newer}}, see renderNewer
    restarting: false,          // Restart Rivet was clicked: this window is about to close
    healthRun: null,            // {id, phase: running|done, ok, summary}: a health fix in progress
  };

  // Tunable so a QA driver can shorten the waits (window.rivet.config).
  const config = {
    CHECK_BUTTON_MS: 90 * 1000,   // "Check for updates" appears on the skeleton after this long
    STALE_MS: 10 * 60 * 1000,     // a checking stub older than this is a dead collector
  };

  /* ------------------------------------------------------------------ */
  /* Bridge                                                              */
  /* ------------------------------------------------------------------ */
  function send(msg) {
    if (HOST) { try { HOST.postMessage(JSON.stringify(msg)); } catch (e) { console.error(e); } return; }
    mockHandle(msg);
  }

  function receive(msg) {
    if (typeof msg === 'string') { try { msg = JSON.parse(msg); } catch (e) { console.error('[rivet] receive: not JSON', e); return; } }
    if (!msg || !msg.type) return;
    // A bug while handling one message must not take the UI down with it: the next
    // message (and the next click) still gets handled.
    try {
      if (msg.type === 'state') { if (msg.shakes) state.shakes = msg.shakes; onState(msg.state); }
      else if (msg.type === 'settings') onSettings(msg.settings);
      else if (msg.type === 'progress') onProgress(msg.event);
      else if (msg.type === 'many') onMany(msg.msgs || []);
      else if (msg.type === 'held') onHeld(msg.event);
      else if (msg.type === 'doctor') onDoctor(msg.mode, msg.event);
      else if (msg.type === 'other') onOther(msg.event);
      else if (msg.type === 'run') onRun(msg);
      else if (msg.type === 'local') onLocalAsk(msg.ask);
      else if (msg.type === 'caps') { state.caps = Object.assign({}, state.caps, msg.caps || {}); render(); }
      else if (msg.type === 'health') onHealth(msg);
      else if (msg.type === 'version') onVersion(msg);
      else if (msg.type === 'steam') onSteam(msg.event);
      else if (msg.type === 'error') onError(msg.msg || 'Unknown error');
    } catch (err) {
      console.error('[rivet] receive(' + msg.type + ') failed: ' + ((err && err.stack) || err));
      state.lastBug = { where: 'receive ' + msg.type, error: String((err && err.message) || err) };
      try { toast('Rivet hit a bug handling a ' + msg.type + ' message (see the console)', false, 6000); } catch (e) { /* render itself is guarded */ }
    }
  }

  // Lines of output of a run, up to a few hundred at once (rivet_app.py PageQueue): one paint for all of them
  function onMany(msgs) {
    const was = _quiet;
    _quiet = true;
    try { msgs.forEach(receive); } finally { _quiet = was; }
    renderProgress();
  }

  function onError(msg) {
    state.error = msg;
    state.mgKeeping = null; state.mgRoutine = null;        // an answer that could not be saved: the buttons are back
    // "Update now" pre-sets the applying view before the app answers. If the answer is a
    // refusal (the bridge is busy: "Not now: another operation is still running"), there is
    // nothing to show on that screen: back to the list, with the message.
    state.leftKeeping = null;
    if (state.starting || state.dropped || runOn()) {           // nothing started, or something else went wrong while a run goes on
      const presets = (state.starting || state.dropped) && state.view === 'applying' && state.apply && !state.apply.started;
      state.starting = false; state.dropped = false;
      if (!presets) { toast(msg, false, 7000); return; }
    }
    if (state.view === 'applying' && state.apply && !state.apply.started) {
      const held = (state.apply.then || []).length;       // ticked Other rows wait for a system run that never started
      state.apply = null;
      state.view = allItems().length ? 'updates' : 'empty';
      toast(msg + (held ? ` The ticked Other software did not run either; ${held === 1 ? 'it is' : 'they are'} still ticked.` : ''), false, 7000);
      return;
    }
    if (state.view !== 'applying' && state.view !== 'held' && state.view !== 'doctor') state.view = 'error';
    render();
  }

  // The Steam-only re-check (2026-11-10). Its state.json change arrives as a normal state push;
  // this only says how a Quit Steam went (focus re-checks are silent).
  function onSteam(ev) {
    if (!ev || ev.reason !== 'quit') return;
    if (ev.steam_running === false) toast('Steam closed. Flatpak runtime updates are unblocked.', false, 4000);
    else if (ev.steam_running === true) toast(`Steam did not quit within ${Math.max(1, Math.round((ev.waited_ms || 5000) / 1000))} s. Quit it from Steam itself (Steam > Exit); Rivet notices when you come back to this window.`, false, 9000);
    else toast('Could not tell whether Steam quit' + (ev.skipped ? ` (${ev.skipped})` : '') + '. Check again to be sure.', false, 7000);
  }

  /* ------------------------------------------------------------------ */
  /* Incoming: state.json                                                */
  /* ------------------------------------------------------------------ */
  function onState(doc) {
    if (!doc || typeof doc !== 'object') return;
    if (!Array.isArray(doc.groups)) doc.groups = [];   // a malformed document must not poison every later render
    const first = !state.doc;
    state.doc = doc;
    state.error = interrupted(doc) ? null : (doc.error || null);

    reindex();

    // Re-seed the selection: keep the user's picks for items we already showed,
    // fall back to selected_default for anything new *or* just unblocked, and
    // drop whatever is blocked now.
    const items = allItems();
    const seen = state._seen instanceof Map ? state._seen : new Map();
    const known = state.selected;
    const next = new Set();
    for (const it of items) {
      if (it.blocked_by) continue;
      const wasBlocked = seen.get(it.id);         // true | false | undefined (new)
      const keep = wasBlocked === false ? known.has(it.id) : !!it.selected_default;
      if (keep) next.add(it.id);
    }
    state.selected = next;
    state._seen = new Map(items.map(i => [i.id, !!i.blocked_by]));
    for (const id of [...state.expanded]) if (!state._seen.has(id) && !_clusters.has(id)) state.expanded.delete(id);
    for (const id of [...state.openClusters]) if (!_clusters.has(id)) state.openClusters.delete(id);
    const ewIds = new Set(((doc.elsewhere && doc.elsewhere.items) || []).map(i => i.id));
    // the result screen keeps the outcome of the rows Update now ran, even once a check drops them
    const shown = new Set((state.apply && state.apply.then) || []);
    for (const id of Object.keys(state.ewRuns)) if (!ewIds.has(id) && !shown.has(id) && state.ewRuns[id].phase !== 'running') delete state.ewRuns[id];
    // 2026-12-27 r: a result on another machine's row goes by itself at the next check (no Dismiss)
    const checkedAt = (doc.elsewhere && doc.elsewhere.checked_at) || null;
    for (const id of Object.keys(state.ewRuns)) { const r = state.ewRuns[id]; if (/^machine:/.test(id) && r.phase === 'done' && r.at !== undefined && checkedAt && r.at !== checkedAt && !shown.has(id)) delete state.ewRuns[id]; }
    state.leftKeeping = null; if (!leftCount()) state.leftTick = false;
    state.mgKeeping = null; state.mgRoutine = null;        // their answer is in this document
    // a ticked row stays ticked while it exists and can still be updated from its row
    for (const id of [...state.ewTicked]) { const it = ewItemById(id); if (!it || !ewTickable(it)) state.ewTicked.delete(id); }

    // Track how long the collector has been "checking": per check (a new stub carries a new
    // generated_at), not per push (the file monitor may push the same stub more than once).
    if (doc.status === 'checking') {
      const key = String(doc.generated_at || '');
      if (!state.checkingSince || key !== state.checkingKey) { state.checkingSince = Date.now(); state.checkingKey = key; }
    } else { state.checkingSince = null; state.checkingKey = null; state.checkStartedAt = null; state.listStale = false; }

    // A state push never replaces a screen that is mid-flight (or showing its verdict).
    if (state.view === 'applying' || state.view === 'done' || state.view === 'held' || state.view === 'doctor') { render(); return; }
    decideView();
    if (first) applyTheme();
    render();
  }

  // The collector carries the previous groups in its "checking" stub on purpose:
  // during the hourly check the list stays (selection, scroll, header buttons), with a
  // progress bar and "Checking…" in the header. The skeleton is only for a check with
  // nothing to show. A stub that nobody is working on any more (killed collector,
  // reboot mid-check) must not trap the user: it is treated as finished-with-nothing.
  function checkingIsStale(doc) {
    if (!doc || doc.status !== 'checking') return false;
    const now = Date.now();
    // the app's own stub (cmd refresh) keeps the OLD generated_at, so a check this UI
    // started within the window is fresh whatever the stamp says
    if (state.checkStartedAt && now - state.checkStartedAt < config.STALE_MS) return false;
    const gen = Date.parse(doc.generated_at);
    const age = isNaN(gen) ? now - (state.checkingSince || now) : now - gen;
    return age > config.STALE_MS;
  }
  function decideView() {
    const doc = state.doc;
    state.checking = false; state.staleCheck = false;
    if (doc.status === 'checking') {
      const stale = checkingIsStale(doc);
      if (allItems().length && !state.listStale) { state.view = 'updates'; state.checking = !stale; state.staleCheck = stale; }
      else if (stale) { state.view = 'error'; state.staleCheck = true; }
      else state.view = 'loading';
    }
    else if (doc.status === 'error' && interrupted(doc)) {
      // the collector was killed mid-check (SIGTERM, timeout) and carried the previous
      // groups: that is "not finished", not "broken"; keep the list if there is one
      if (allItems().length && !state.listStale) { state.view = 'updates'; state.staleCheck = true; }
      else { state.view = 'error'; state.staleCheck = true; }
    }
    else if (doc.status === 'error') state.view = 'error';
    else if (!doc.summary || !doc.summary.total) state.view = 'empty';
    else state.view = 'updates';
  }
  function interrupted(doc) { return !!doc && doc.status === 'error' && /^interrupted\b/i.test(String(doc.error || '')); }
  // While a checking document is on screen, time alone changes what to show (the
  // escape-hatch button after CHECK_BUTTON_MS, staleness after STALE_MS).
  let checkTimer = null;
  function scheduleCheckTick() {
    if (checkTimer) { clearTimeout(checkTimer); checkTimer = null; }
    if (!state.doc || state.doc.status !== 'checking' || !state.checkingSince) return;
    const since = Math.max(state.checkingSince, state.checkStartedAt || 0);
    const waited = Date.now() - since;
    const next = waited < config.CHECK_BUTTON_MS ? config.CHECK_BUTTON_MS - waited : config.STALE_MS - waited;
    if (next <= 0 && waited >= config.STALE_MS) return;
    checkTimer = setTimeout(() => {
      checkTimer = null;
      if (!state.doc || state.doc.status !== 'checking') return;
      if (state.view === 'loading' || state.view === 'updates' || state.view === 'empty' || state.view === 'error') decideView();
      render();
    }, Math.max(50, next) + 20);
  }
  function checkWaited() { return state.checkingSince ? Date.now() - Math.max(state.checkingSince, state.checkStartedAt || 0) : 0; }
  function showCheckButton() { return state.doc && state.doc.status === 'checking' && checkWaited() >= config.CHECK_BUTTON_MS; }

  function onSettings(s) {
    state.settings = Object.assign({}, DEFAULT_SETTINGS, s || {});
    applyTheme();
    applyLook();
    render();
  }

  /* ------------------------------------------------------------------ */
  /* Incoming: apply progress events                                     */
  /* ------------------------------------------------------------------ */
  // `release` (2026-11-03): the newer-Fedora download, last of all (CONTRACT "Release upgrade")
  const STEP_ORDER = ['download', 'install', 'akmod', 'flatpak', 'fwupd', 'verify', 'leftovers', 'release'];
  const STEP_LABEL = {
    download: 'Download',
    install: 'Install packages',
    akmod: 'Build NVIDIA kernel module',
    flatpak: 'Update Flatpaks',
    fwupd: 'Firmware',
    verify: 'Verify',
    leftovers: 'Remove what nothing needs',
    release: 'Download the new Fedora',
  };
  function stepLabel(id, ids) {
    if (id === 'leftovers' && (ids || []).includes(LEFT_UNDO)) return 'Put packages back';
    if (id === 'release') { const r = releaseItem(); return r ? `Download Fedora ${r.to}` : STEP_LABEL.release; }
    return STEP_LABEL[id] || id;
  }

  function planSteps(ids) {
    const items = ids.map(byId).filter(Boolean);
    const has = (src) => items.some(i => i.source === src);
    const kmod = items.some(i => !isRelease(i) && (/^kernel/.test(i.name) || /^akmod-|^kmod-/.test(i.name)));
    const left = ids.includes(LEFT_REMOVE) || ids.includes(LEFT_UNDO);
    const want = new Set(left && !items.length ? [] : ['download', 'verify']);
    if (left) want.add('leftovers');
    if (items.some(i => i.source === 'dnf' && !isRelease(i))) want.add('install');
    if (kmod) want.add('akmod');
    if (has('flatpak')) want.add('flatpak');
    if (has('fwupd')) want.add('fwupd');
    if (items.some(isRelease)) want.add('release');
    return STEP_ORDER.filter(s => want.has(s));
  }

  function newApply(ids) {
    const steps = planSteps(ids).map(id => ({
      id, label: stepLabel(id, ids), state: 'pending', pct: null, detail: '',
      warn: id === 'akmod',
    }));
    const byStep = {};
    steps.forEach(s => { byStep[s.id] = s; });
    return { steps, byId: byStep, log: [], result: null, failed: false, planned: ids.slice(), drawer: true };
  }

  function ensureStep(a, id) {
    if (a.byId[id]) return a.byId[id];
    const s = { id, label: stepLabel(id, a.planned), state: 'pending', pct: null, detail: '', warn: id === 'akmod' };
    a.byId[id] = s;
    // keep canonical order
    const want = STEP_ORDER.indexOf(id);
    const at = want < 0 ? a.steps.length : a.steps.findIndex(x => STEP_ORDER.indexOf(x.id) > want);
    a.steps.splice(at < 0 ? a.steps.length : at, 0, s);
    return s;
  }

  function onProgress(ev) {
    if (!ev) return;
    if (!state.apply) state.apply = newApply([...state.selected]);
    const a = state.apply;
    a.started = true;                     // the first event: rivet-apply really is running
    if (state.view !== 'applying' && state.view !== 'done') state.view = 'applying';

    if (ev.log) pushLog(a, ev.log, ev.status === 'fail' ? 'warn' : null);

    if (ev.step === 'done') {
      // The first done event is the verdict. Nothing may replace it (2026-09-21: a
      // synthetic "rivet-apply exited 1." used to overwrite the real summary).
      if (a.result) return;
      a.result = ev;
      a.failed = ev.status === 'fail';
      a.warned = !a.failed && (ev.status === 'warn' || (ev.warnings || []).length > 0);
      a.steps.forEach(s => {
        if (s.state === 'active' && a.failed) s.state = 'fail'; else if (s.state === 'active') finishStep(s);
        else if (s.state === 'pending' && !a.failed) { s.state = 'skip'; s.detail = 'nothing to do'; }
      });
      const left = (ev.results || {}).leftovers;
      if (left && left.status !== 'skip') state.leftTick = false;      // it had its turn: what stayed is not tried again by itself
      if (ev.summary) pushLog(a, ev.summary, a.failed || a.warned ? 'warn' : 'ok');
      state.view = 'done';
      render();
      return;
    }

    const s = ensureStep(a, ev.step);
    // A step earlier in the pipeline that was running is finished; one that never
    // reported at all is marked skipped rather than claimed as done.
    const idx = a.steps.indexOf(s);
    for (let i = 0; i < idx; i++) {
      if (a.steps[i].state === 'active') finishStep(a.steps[i]);
      else if (a.steps[i].state === 'pending') { a.steps[i].state = 'skip'; a.steps[i].detail = 'nothing to do'; }
    }

    if (ev.status === 'fail') { s.state = 'fail'; a.failed = true; }
    else if (ev.status === 'ok') { finishStep(s); s.pct = 100; s.warned = !!ev.warning; }
    else if (ev.status === 'skip') { s.state = 'skip'; }
    else { s.state = 'active'; }
    if (ev.pct != null) s.pct = ev.pct;
    if (ev.msg) {
      s.detail = ev.msg;
      // a verdict line (ok / fail) always reaches the details log, next to its raw tool line
      if (!ev.log || ev.status === 'ok' || ev.status === 'fail') pushLog(a, ev.msg, ev.status === 'fail' || ev.warning ? 'warn' : ev.status === 'ok' ? 'ok' : null);
    }
    renderProgress();
  }
  // What a step said last while it worked ("42 %", "3 of 9") is not true of a finished one (2026-12-29, a real
  // run: Download, done, 42 %). Its own last word, when it has one, comes with its ok event.
  function finishStep(s) { if (s.state === 'active') s.detail = ''; s.state = 'done'; }
  // 2026-12-29: a release download sends 11,000 lines in 30 s (one per package). A full render per line
  // left the page minutes behind: stuck on an old step, blank rows, clicks dead, and the "done" that
  // starts the ticked rows never handled. So: the first line of a burst paints at once, the rest at
  // most every 100 ms. Every other render (a click, the verdict) is immediate and cancels the timer.
  // 2026-12-30: and on a slow or busy computer never more than about a third of the time goes into painting.
  let _progressAt = 0, _progressTimer = null, _paintMs = 0;
  function renderProgress() {
    if (_quiet) return;
    const gap = Math.max(100, Math.min(1000, _paintMs * 3)), since = Date.now() - _progressAt;
    if (since >= gap && !_progressTimer) { paintProgress(); return; }
    if (!_progressTimer) _progressTimer = setTimeout(() => { _progressTimer = null; paintProgress(); }, Math.max(0, gap - since));
  }
  function paintProgress() {
    const t0 = performance.now();
    render();
    _progressAt = Date.now(); _paintMs = performance.now() - t0;
  }

  /* ---- the run (2026-12-30, CONTRACT.md "Side by side") ----
     The bridge owns it: what runs where, what comes after, when it is over. {"type":"run"} says so on every
     change; the events of the system update and of the rows come as before. With `replay` (this page was
     loaded while it ran, or after) the message has the whole story, read here as if it had just happened. */
  function runOn() { return !!state.run && state.run.phase === 'running'; }
  function runAsks() { return !!state.run && state.run.phase === 'asking'; }
  function onRun(msg) {
    const run = msg.run || null, rp = msg.replay || null, old = state.run;
    state.run = run;
    if (!run) {                                                  // it never started: the error that follows says why
      state.dropped = !!old; state.ewBatch = null; render(); return;     // (after a password box the list is on screen: it stays there)
    }
    state.starting = false;
    if (run.phase === 'asking') { render(); return; }
    if (rp || !old || old.id !== run.id || old.phase === 'asking') beginRun(run, rp);
    if (!rp && (!old || old.id !== run.id || old.phase === 'asking') && (run.later || []).length && !run.items.length) toast(laterWords(run), false, 8000);
    const a = state.apply && state.apply.runId === run.id ? state.apply : null, over = run.phase === 'over';
    const was = state.ewBatch ? state.ewBatch.done : [];
    state.ewBatch = over || !run.ids.length ? null
      : { ticked: run.ticked, ids: run.ids, stopping: run.stop, lanes: run.lanes, done: run.ids.filter(id => was.includes(id) || run.lanes.some(l => l.done.includes(id))) };
    if (a) {
      a.held = [].concat(...run.lanes.map(l => l.held));
      a.thenState = !run.ids.length ? null : !over ? 'running' : a.held.length === run.ids.length ? 'held' : 'done';
    }
    if (rp) readReplay(run, rp, a);
    if (over) dropWaiting();
    if (over && !run.items.length) {        // only rows: they say it themselves, there is no result screen to leave
      send({ cmd: 'runSeen', id: run.id }); state.run = null;
    }
    render();
  }
  function beginRun(run, rp) {
    run.ids.forEach(id => { delete state.ewRuns[id]; });
    state.ewHaRestart = null;
    if (!run.items.length) return;
    if (rp || !state.apply || state.apply.runId || state.apply.started) state.apply = newApply(run.items);
    const a = state.apply;
    a.runId = run.id; a.then = run.ids.slice(); a.thenRows = {}; a.lanes = null;
    for (const id of run.ids) { const it = ((rp && rp.rows) || []).find(i => i.id === id) || ewItemById(id); if (it) a.thenRows[id] = it; }
    state.view = 'applying';
  }
  function readReplay(run, rp, a) {
    _quiet = true;
    try {
      if (run.ticked) for (const l of run.lanes) for (const id of l.ids) if (!l.ran.includes(id) || l.now === id) state.ewTicked.add(id);
      for (const id of run.later || []) state.ewTicked.add(id);
      for (const ev of rp.system || []) onProgress(ev);
      if (a) a.log = (rp.log || []).slice(-LOG_LINES).map(line => ({ line: clipLine(line), cls: '' }));
      for (const ev of rp.other || []) onOther(ev);
    } finally { _quiet = false; }
  }
  // it was looked at: a page loaded later starts on the list
  function runSeen() { if (state.run && state.run.phase === 'over') { send({ cmd: 'runSeen', id: state.run.id }); state.run = null; } }
  // The status line: what runs right now, in words
  function andList(xs) { return xs.length < 2 ? xs.join('') : xs.slice(0, -1).join(', ') + ' and ' + xs[xs.length - 1]; }
  function placeName(l) {
    if (l.kind === 'pc' || l.kind === 'local') return 'this PC';
    if (l.kind === 'ha') return l.label;
    return /^[A-Z0-9]/.test(l.label) && !/['’]s?\s|^(The|My)\s/.test(l.label) ? 'the ' + l.label : l.label;
  }
  // more rows than one run takes (Bridge.RUN_ROWS): said while it runs and at its end
  function laterWords(run) {
    const n = (run.later || []).length;
    return !n ? '' : `One run takes ${run.ids.length} rows. ${n === 1 ? '1 more waits for the next run' : `${n} more wait for the next run`}${run.ticked ? `; ${n === 1 ? 'it stays' : 'they stay'} ticked` : ''}.`;
  }
  // why the buttons of the result screen are grey, by name (2026-12-30 b): never a grey button without a word
  function runWaits() {
    const names = [...new Set(state.run.lanes.filter(l => !l.over).map(l => l.kind === 'local' ? 'your own scripts' : placeName(l)))];
    return names.length ? `The buttons below work when ${andList(names)} ${names.length > 1 || names[0] === 'your own scripts' ? 'are' : 'is'} finished.` : 'The buttons below work in a moment.';
  }
  function runWords() {
    const run = state.run;
    if (runAsks()) return 'Waiting for a password';
    if (!runOn()) return '';
    if (state.localAsk) return 'Waiting for you';
    const now = [...new Set(run.lanes.filter(l => l.now && !l.over).map(placeName))];
    return now.length ? 'Updating ' + andList(now) : 'Finishing…';
  }

  // What the page keeps of a run's output: the last lines, each cut where nobody reads on. The log file has all of
  // it. (2026-12-30: 800 lines, some of 4,000 characters, were written out again at every paint: the page froze.)
  const LOG_LINES = 200, LOG_CHARS = 400;
  function clipLine(line) { const s = String(line); return s.length > LOG_CHARS ? s.slice(0, LOG_CHARS) + ' … (cut here; the log file has the whole line)' : s; }
  function pushLog(a, line, cls) {
    a.log.push({ line: clipLine(line), cls: cls || '' });
    if (a.log.length > LOG_LINES) a.log.splice(0, a.log.length - LOG_LINES);
  }

  /* ------------------------------------------------------------------ */
  /* Derived helpers                                                     */
  /* ------------------------------------------------------------------ */
  // Rebuilt once per state document: 136+ items are normal, so no linear scans
  // per render (see _index()).
  let _items = [], _index = new Map(), _clusters = new Map();
  function reindex() {
    _items = groups().reduce((a, g) => a.concat(g.items || []), []);
    _index = new Map(_items.map(i => [i.id, i]));
    // The System (dnf) group is shown one row per CLUSTER: the packages of one Fedora
    // advisory, or, without one, a package family at one target version. Same rule as
    // cluster_key() in backend/triage.py, so the verdict really is shared by the members.
    _clusters = new Map();
    for (const g of groups()) {
      if (!CLUSTERED_GROUPS.has(g.id)) continue;
      for (const it of g.items || []) {
        const id = 'cluster:' + clusterKey(it);
        let c = _clusters.get(id);
        if (!c) { c = { id, group: g.id, members: [], twins: [], kind: clusterKind(it) }; _clusters.set(id, c); }
        // One ref installed for the user AND system-wide arrives as two items with one id:
        // one member (one checkbox, the plan carries ids), the twin only adds its download.
        if (c.members.some(m => m.id === it.id)) c.twins.push(it);
        else c.members.push(it);     // document order (the collector lists a cluster's packages together)
      }
    }
  }
  const CLUSTERED_GROUPS = new Set(['dnf', 'flatpak']);
  const ROUTINE_GROUPS = new Set(['dnf']);     // Flatpak rows are apps people know: grouped, never folded away
  // Flatpak (UI only, 2026-12-07): every NVIDIA driver runtime (GL + GL32, each driver
  // version) is one row, and a ref is one row with its .Locale extension and its twin in
  // the other installation. Anything else stays a row of its own.
  const NVIDIA_GL_RE = /^org\.freedesktop\.Platform\.(GL32|GL)\.nvidia-(\d+(?:-\d+)*)$/;
  function nvidiaGl(it) {
    const m = NVIDIA_GL_RE.exec(String((it && it.name) || ''));
    return m ? { bits: m[1] === 'GL32' ? '32-bit' : '64-bit', version: m[2].replace(/-/g, '.') } : null;
  }
  function clusterKind(it) { return it.source !== 'flatpak' ? 'dnf' : nvidiaGl(it) ? 'nvidia' : 'flatpak'; }
  function flatpakKey(it) {
    if (nvidiaGl(it)) return 'flatpak:nvidia-gl';
    const branch = String(it.ref || it.id || '').split('/').pop();
    return `flatpak:${String(it.name || '').replace(/\.Locale$/, '')}:${branch}`;
  }
  function memberName(it) {
    const nv = nvidiaGl(it);
    return nv ? `${nv.version} · ${nv.bits}` : (it.display_name || it.name);
  }
  function clusterKey(it) {
    if (it.source === 'flatpak') return flatpakKey(it);
    const a = it.advisory;
    if (a && a.id) return 'adv:' + a.id;
    return `${it.source}:${String(it.name || '').split(/[-_]/)[0].toLowerCase()}:${it.to}`;
  }
  function clustersOf(groupId) { return [..._clusters.values()].filter(c => c.group === groupId); }
  function clusterById(id) { return _clusters.get(id) || null; }
  // The longest common prefix of the member names that ends on a name boundary: "kernel"
  // for kernel + kernel-core + kernel-devel, "grub2" for grub2-common + grub2-efi-x64,
  // "python3-urllib3" for python3-urllib3 + python3-urllib3+socks (never "libav" for
  // libavcodec-free + libavdevice-free); with no common prefix, the first member's name
  // (ffmpeg-free for ffmpeg-free + libavcodec-free + …).
  function familyName(members) {
    if (members.length === 1) return members[0].display_name || members[0].name;
    const names = members.map(it => String(it.name || it.display_name || ''));
    let p = names[0];
    for (const n of names) { let i = 0; while (i < p.length && i < n.length && p[i] === n[i]) i++; p = p.slice(0, i); }
    const whole = (s) => s && names.every(n => n === s || /[-_+.]/.test(n.charAt(s.length)));
    if (!whole(p)) { const cut = Math.max(p.lastIndexOf('-'), p.lastIndexOf('_')); p = cut > 0 ? p.slice(0, cut) : ''; }
    return whole(p) ? p.replace(/[-_+.]+$/, '') : names[0];
  }
  const BADGE_RANK = { blocked: 0, rebuild: 1, reboot: 2, security: 3 };
  // Per render (effRisk depends on a setting): the worst of the members, and whether the
  // cluster is routine (every member green, no badge, no reboot, not blocked, no advisory
  // of type security), which is what folds it into the "Routine updates" accordion.
  function clusterInfo(c) {
    const ms = c.members;
    const sorted = sortItems(ms);
    let risk = 'green', badge = null;
    for (const it of ms) {
      const r = effRisk(it);
      if ((RANK[r] || 9) < (RANK[risk] || 9)) risk = r;
      if (it.badge && (badge == null || (BADGE_RANK[it.badge] != null ? BADGE_RANK[it.badge] : 9) < (BADGE_RANK[badge] != null ? BADGE_RANK[badge] : 9))) badge = it.badge;
    }
    const crit = ms.some(isCritical);
    const reboot = ms.some(it => it.requires_reboot);
    const blocked = ms.some(isBlocked);
    const security = ms.some(isSecurity);
    return {
      rep: sorted[0], sorted, crit, risk, badge, reboot, blocked, security,
      size: ms.concat(c.twins || []).reduce((s, it) => s + (it.size_bytes || 0), 0),
      sameTo: ms.every(it => it.to === ms[0].to), sameFrom: ms.every(it => it.from === ms[0].from),
      routine: ROUTINE_GROUPS.has(c.group) && !crit && risk === 'green' && !badge && !reboot && !blocked && !security,
      name: c.kind === 'nvidia' ? 'NVIDIA driver for Flatpak apps'
        : c.kind === 'flatpak' ? (b => b.display_name || b.name)(ms.find(it => !/\.Locale$/.test(it.name || '')) || ms[0])
        : familyName(ms),
    };
  }
  // What a checkbox id stands for: an item, every member of a cluster, or every routine
  // package of a group. The selection itself stays a set of item ids (the plan the host gets).
  function targets(id) {
    const it = byId(id);
    if (it) return [it];
    const c = clusterById(id);
    if (c) return c.members;
    if (typeof id === 'string' && id.startsWith('routine:')) {
      const g = id.slice('routine:'.length);
      return clustersOf(g).filter(c => clusterInfo(c).routine).reduce((a, c) => a.concat(c.members), []);
    }
    return [];
  }
  // Held-back (pinned) refs live in their own group and are never part of the pool:
  // not selectable, not counted, not sent in a plan.
  function groups() { return ((state.doc && state.doc.groups) || []).filter(g => g.id !== 'held'); }
  function heldItems() {
    const g = ((state.doc && state.doc.groups) || []).find(x => x.id === 'held');
    return (g && g.items) || [];
  }
  function heldByRef(ref) { return heldItems().find(i => i.ref === ref) || null; }
  function allItems() { return _items; }
  function byId(id) { return _index.get(id) || null; }
  function flags() { return (state.doc && state.doc.flags) || {}; }
  function host() { return (state.doc && state.doc.host) || {}; }

  function isBlocked(it) { return !!it.blocked_by; }
  function selectable(it) { return !isBlocked(it); }
  // The newer-Fedora row (collector release.py, `op: "release"`): shown with the dnf rows,
  // ticked only by hand (never by Select all / Safe only / Security only), applied last.
  function isRelease(it) { return !!it && it.op === 'release'; }
  function releaseItem() { return allItems().find(isRelease) || null; }
  // what the bulk selectors and the "all on" checkboxes reason about
  function sweepable(it) { return selectable(it) && !isRelease(it); }
  function effRisk(it) {
    if (state.settings.red_includes_reboot && it.requires_reboot && it.risk !== 'red') return 'red';
    return it.risk || 'green';
  }
  function isCritical(it) {
    const a = it.advisory;
    return !!(a && a.type === 'security' && (a.severity === 'critical' || a.severity === 'important'));
  }
  function riskLabel(it) {
    const r = effRisk(it);
    if (r === 'red') return isCritical(it) ? 'Critical security' : isBlocked(it) ? 'Blocked' : 'Conflict';
    return r === 'yellow' ? 'Caution' : 'Safe';
  }
  const BADGE_TEXT = { security: 'SECURITY', reboot: 'REBOOT', rebuild: 'REBUILD', blocked: 'BLOCKED' };

  function selected(pick, same) {
    const was = [...state.selected].sort().join('\n'); pick();
    if ([...state.selected].sort().join('\n') === was) toast(same, false, 3000);
  }
  function selectSafe() {
    state.selected = new Set(allItems().filter(it => sweepable(it) && (effRisk(it) !== 'red' || isCritical(it))).map(it => it.id));
  }
  function selectAll() { state.selected = new Set(allItems().filter(sweepable).map(it => it.id)); }
  // "Security" = carries a security advisory (any severity), or is badged as one.
  // Not the badge alone: a kernel with a security advisory is badged REBOOT (contract
  // badge precedence), and the user still means it with "all security updates".
  function isSecurity(it) {
    const a = it.advisory;
    return !!((a && a.type === 'security') || it.badge === 'security' || isCritical(it));
  }
  function selectSecurity() {
    state.selected = new Set(allItems().filter(it => selectable(it) && isSecurity(it)).map(it => it.id));
  }

  const fmtBytes = (b) => {
    b = Number(b) || 0;
    if (b >= 1e9) return (b / 1e9).toFixed(b < 1e10 ? 1 : 0) + ' GB';
    if (b >= 1e6) return (b / 1e6 < 10 ? (b / 1e6).toFixed(1) : Math.round(b / 1e6)) + ' MB';
    if (b >= 1e3) return Math.round(b / 1e3) + ' KB';
    return b + ' B';
  };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  function hhmm(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (isNaN(d)) return String(iso);
    return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  }

  /* ------------------------------------------------------------------ */
  /* Theme                                                               */
  /* ------------------------------------------------------------------ */
  const mqDark = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function resolvedTheme() {
    if (FORCE_THEME) return FORCE_THEME;
    const t = state.settings.theme || 'system';
    if (t === 'dark' || t === 'light') return t;
    return mqDark && mqDark.matches ? 'dark' : 'light';
  }
  function applyTheme() {
    document.documentElement.setAttribute('data-theme', resolvedTheme());
    try { localStorage.setItem('rivet.theme', state.settings.theme); } catch (e) {}
  }
  if (mqDark && mqDark.addEventListener) mqDark.addEventListener('change', () => { if ((state.settings.theme || 'system') === 'system') { applyTheme(); render(); } });

  function setTheme(t) {
    state.settings.theme = t;
    applyTheme();
    send({ cmd: 'setSetting', key: 'theme', value: t });
  }

  /* Look + type size. The look is a data-look attribute (index.html sets it before first paint from
     localStorage); type size is the host's WebKit page zoom (rivet_app.py), so every look scales as
     one, layout included. Both persist in settings.json like the theme. */
  function currentLook() { return lookById(FORCE_LOOK || state.settings.look); }
  function applyLook() {
    const look = currentLook();
    document.documentElement.setAttribute('data-look', look.id);
    document.documentElement.setAttribute('data-size', state.settings.type_size === 'comfortable' ? 'comfortable' : 'compact');
    writeLS('rivet.look', look.id);
  }
  function setLook(id, announce) {
    state.settings.look = lookById(id).id;
    applyLook();
    send({ cmd: 'setSetting', key: 'look', value: state.settings.look });
    if (announce) toast('Look: ' + lookById(id).name + ' · g y for the next one', false, 1800);
  }
  function nextLook() {
    const i = LOOKS.findIndex(l => l.id === currentLook().id);
    setLook(LOOKS[(i + 1) % LOOKS.length].id, true);
  }
  function setTypeSize(v) {
    state.settings.type_size = v === 'comfortable' ? 'comfortable' : 'compact';
    applyLook();
    send({ cmd: 'setSetting', key: 'type_size', value: state.settings.type_size });
  }
  applyLook();

  // "Other software is still updating" is untrue the moment the run is over: it goes then, not when its time is up
  function dropWaiting() {
    if (!state.toast || !/still updating/i.test(state.toast.msg)) return;
    clearTimeout(state.toastTimer); state.toast = null;
  }
  function toast(msg, spin, ms) {
    if (_quiet) return;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toast = { msg, spin: !!spin };
    if (ms) state.toastTimer = setTimeout(() => { state.toast = null; render(); }, ms);
    render();
  }

  /* ------------------------------------------------------------------ */
  /* Rendering                                                           */
  /* ------------------------------------------------------------------ */
  const $ = (s) => document.querySelector(s);
  const el = {
    win: $('#window'), main: $('#main'), sub: $('#brand-sub'), name: $('#brand-name'),
    actions: $('#header-actions'), menu: $('#menu'), overlay: $('#overlay'),
    search: $('#search'), searchWrap: $('#search-wrap'), themeBtn: $('#theme-btn'),
    steamItem: $('#steam-item'), menuCheck: $('#menu [data-action="check-now"]'),
    menuVersion: $('#menu-version'),
    menuSecurity: $('#menu [data-action="select-security"]'), menuSafe: $('#menu [data-action="select-safe"]'),
  };
  const svgChev = '<svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
  const svgCopy = '<svg class="ic-copy" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>';
  const svgX = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>';

  if (MOCK) {
    ['#menu-mock', '#menu-mock-sep', '#menu-mock-hint'].forEach(s => { const n = $(s); if (n) n.hidden = false; });
  }

  const VIEWS = {
    boot: () => `<div class="hero"><div class="inner"><h1>Rivet</h1><p>Connecting…</p></div></div>`,
    updates: renderUpdates, loading: renderLoading, empty: renderEmpty,
    applying: renderApplying, done: renderDone, error: renderError, held: renderHeld,
    doctor: renderDoctor,
  };

  // Scroll containers whose position survives a re-render (innerHTML replaces them).
  const SCROLLERS = ['#list', '.hero.result', '.empty-held', '.applying', '.loading', '.modal-b'];

  let _quiet = false;            // a replay is being read: one paint at its end
  // 2026-12-30: a paint replaces every element, and a click only counts when the element that was pressed is still
  // there at the release. While output came in (a paint every 100 ms) that was hardly ever so: 0 of 10 clicks with a
  // real mouse did anything. So while a button of the mouse is down nothing is painted; what came in meanwhile is
  // painted right after the click. Not for longer than PRESS_MS: a release can get lost outside the window.
  const PRESS_MS = 3000;
  let _pressed = false, _owed = false, _pressTimer = null;
  function released() {
    if (!_pressed) return;
    _pressed = false; clearTimeout(_pressTimer);
    setTimeout(() => { if (_owed && !_pressed) render(); }, 0);          // after the click itself
  }
  document.addEventListener('pointerdown', () => { _pressed = true; clearTimeout(_pressTimer); _pressTimer = setTimeout(released, PRESS_MS); }, true);
  document.addEventListener('pointerup', released, true);
  document.addEventListener('pointercancel', released, true);
  window.addEventListener('blur', released);

  function render() {
    if (_quiet) return;
    if (_pressed) { _owed = true; return; }
    _owed = false;
    if (_progressTimer) { clearTimeout(_progressTimer); _progressTimer = null; }
    try {
      renderAll();
    } catch (err) {
      renderCrash(err);
    }
  }

  let _overlay = '';
  // what has the keyboard, so that it still has it in the new copy of the screen
  function focusKey(n) {
    if (!n || !n.dataset || !n.dataset.action || !(el.main.contains(n) || el.overlay.contains(n) || el.actions.contains(n))) return '';
    return ['action', 'id', 'group', 'value', 'key', 'machine', 'pkg'].filter(k => n.dataset[k] != null).map(k => `[data-${k}="${CSS.escape(n.dataset[k])}"]`).join('');
  }
  // 2026-12-30: a scroller stays the same element for as long as its screen is up. It used to be replaced with
  // everything else, ten times a second during a run, and a turn of the wheel that was under way went with it.
  function put(was, now) {
    const inside = SCROLLERS.join(','), a = [...was.childNodes], b = [...now.childNodes];
    const same = (x, y) => x.nodeName === y.nodeName && (x.nodeType !== 1 || !y.matches(inside) && !x.matches(inside) || x.classList[0] === y.classList[0] && x.id === y.id);
    if (a.length !== b.length || !now.querySelector(inside) || !a.every((x, i) => same(x, b[i]))) { was.replaceChildren(...b); return; }
    a.forEach((x, i) => {
      const y = b[i];
      if (x.isEqualNode(y)) return;
      if (y.nodeType !== 1 || !(y.matches(inside) || y.querySelector(inside))) { x.replaceWith(y); return; }
      for (const k of x.getAttributeNames()) if (!y.hasAttribute(k)) x.removeAttribute(k);
      for (const k of y.getAttributeNames()) if (x.getAttribute(k) !== y.getAttribute(k)) x.setAttribute(k, y.getAttribute(k));
      put(x, y);
    });
  }
  function renderAll() {
    el.menu.hidden = !state.menuOpen;
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    el.themeBtn.querySelector('.sun').style.display = dark ? '' : 'none';
    el.themeBtn.querySelector('.moon').style.display = dark ? 'none' : '';
    el.searchWrap.style.display = state.view === 'updates' ? '' : 'none';
    if (el.steamItem) el.steamItem.textContent = flags().steam_running ? 'Steam: running · pretend it quit' : 'Steam: closed · pretend it started';
    if (el.menuCheck) { const busy = checkBusy(); el.menuCheck.disabled = busy; el.menuCheck.title = busy ? 'Not while an update or a fix is running' : ''; }
    // the selection shortcuts live in the menu too: the header buttons hide below 720 px
    if (el.menuSecurity) el.menuSecurity.disabled = state.view !== 'updates' || !securityCount();
    if (el.menuSafe) el.menuSafe.disabled = state.view !== 'updates';
    if (el.menuVersion) { el.menuVersion.hidden = !state.version; el.menuVersion.textContent = versionNote(); }
    // The view HTML is built BEFORE anything on screen changes, so a renderer that
    // throws leaves the old screen (and header) intact instead of half-updated.
    const html = (/^(updates|empty|error)$/.test(state.view) ? renderNewer() : '') + (state.view === 'updates' || state.view === 'empty' ? renderHealth() : '') + (VIEWS[state.view] || VIEWS.boot)();
    const overlay = (state.modal === 'settings' ? renderSettings() : state.modal === 'held-confirm' ? renderHeldConfirm()
      : state.modal === 'ew-bulk' ? renderEwBulkConfirm() : state.modal === 'ew-remove' ? renderEwRemoveConfirm() : '')
      + renderLocalAsk() + (state.toast ? renderToast() : '');
    const keep = SCROLLERS.map(sel => { const n = el.win.querySelector(sel); return n && n.scrollTop ? [sel, n.scrollTop] : null; }).filter(Boolean);
    const shown = new Set(entering().map(enterKey)), focus = focusKey(document.activeElement);
    // somebody who scrolled up in the running log is reading: it follows the output again once it is at its end
    const was = el.main.querySelector('.log'), reading = was && was.scrollHeight - was.scrollTop - was.clientHeight > 40 ? was.scrollTop : null;
    renderHeader();
    const next = document.createElement('template'); next.innerHTML = html;
    put(el.main, next.content);
    if (overlay !== _overlay) { el.overlay.innerHTML = overlay; _overlay = overlay; }      // an open list in Preferences survives the output of a run
    keep.forEach(([sel, top]) => { const n = el.win.querySelector(sel); if (n && n.scrollTop !== top) n.scrollTop = top; });
    if (state.view === 'applying' || (state.view === 'doctor' && state.doctor && /working|fixing/.test(state.doctor.phase))) { const log = el.main.querySelector('.log'); if (log) log.scrollTop = reading == null ? log.scrollHeight : reading; }
    if (focus && !document.activeElement.matches(focus)) { const n = el.win.querySelector(focus); if (n) n.focus({ preventScroll: true }); }
    holdStill(shown);
    scheduleCheckTick();
  }

  // Every event re-renders with innerHTML, and a run emits one per output line. Without this
  // an open details panel (fade-in) blinked out and back on every line, and every spinner
  // jumped back to its first frame (Dec 22 2026: "it sometimes flashes"). An element that was
  // already on screen skips its entrance animation; looping animations (spinners, pulse,
  // shimmer) run on the document clock, so a fresh copy continues where the old one was.
  const ENTER_SEL = '.expand, .backdrop, .toast';
  function entering() { return [...el.main.querySelectorAll(ENTER_SEL), ...el.overlay.querySelectorAll(ENTER_SEL)]; }
  function enterKey(n) {
    const prev = n.previousElementSibling;
    return n.className.replace(/\s*\bstill\b/, '') + '|' + (n.dataset.id || (prev && prev.dataset.id) || '');
  }
  function holdStill(shown) {
    entering().forEach(n => { if (shown.has(enterKey(n))) n.classList.add('still'); });
    if (!document.getAnimations) return;
    for (const a of document.getAnimations()) {
      const t = a.effect && a.effect.getTiming && a.effect.getTiming();
      if (t && t.iterations === Infinity && a.startTime !== 0) a.startTime = 0;
    }
  }

  /* ---- version, newer on disk (backend/app_version.py, 2026-12-27 j) ---- */
  function onVersion(msg) {
    state.version = msg.version || null;
    if (msg.refused) { state.restarting = false; toast(`Rivet did not restart: ${msg.refused}.`, false, 5000); }
    render();
  }
  function versionNote() {
    const v = state.version;
    return v ? `Rivet ${v.text} · opened ${ewWhen(v.started_at)}` : '';
  }
  // "0.2.0.78 (4889aa9)" -> "0.2.0.78" for the line; the commit stays in the tooltip and in Preferences.
  // Two builds with the same number (a different commit) keep the whole text, or the line would say nothing.
  function versionShort(v) {
    const cut = (t) => String(t || '').replace(/\s*\([^)]*\)\s*$/, '');
    const a = cut(v.disk.text), b = cut(v.text);
    return a && b && a !== b ? [a, b] : [v.disk.text, v.text];
  }
  // Why Restart Rivet has to wait, as far as the page knows (the bridge checks again)
  function restartWait() {
    if (runAsks()) return 'a password was asked for and its update has not run yet';
    if (checkBusy() || ewBusy()) return 'an update is running';
    if (state.healthRun && state.healthRun.phase === 'running') return 'a fix is running';
    if (state.checking) return 'a check is running';
    return '';
  }
  // 2026-12-27 r (the redesign): one sentence, one button, and the button is never dead. While
  // something runs it reads "Restart when it is done" (restartApp {when_done}); once pressed the line
  // says so and offers "Do not restart" (restartCancel).
  function renderNewer() {
    const v = state.version;
    if (!v || !v.disk) return '';
    const wait = restartWait(), [disk, mine] = versionShort(v);
    const tip = `${v.disk.text} is on disk; this window runs ${v.text}`;
    if (v.queued) {
      const what = /fix/.test(wait) ? 'the fix' : /check/.test(wait) ? 'the check' : 'the update';
      return `<div class="newer-line queued" role="status" title="${esc(tip)}"><span class="nl-text"><b>Rivet restarts when ${what} is done.</b> It becomes <span class="mono">${esc(disk)}</span>.</span>
        <button class="btn small" data-action="restart-cancel">Do not restart</button></div>`;
    }
    const head = v.disk.newer === false ? `A different Rivet, <span class="mono">${esc(disk)}</span>, is installed.` : `Rivet <span class="mono">${esc(disk)}</span> is installed.`;
    return `<div class="newer-line${wait ? ' waits' : ''}" role="status" title="${esc(tip)}"><span class="nl-text"><b>${head}</b> This window still runs <span class="mono">${esc(mine)}</span>.${
      wait ? ` ${esc(wait[0].toUpperCase() + wait.slice(1))}.` : ''}</span>
      <button class="btn small" data-action="restart-app"${state.restarting ? ' disabled' : ''}>${state.restarting ? 'Restarting…' : wait ? 'Restart when it is done' : 'Restart Rivet'}</button></div>`;
  }
  // Preferences, under the title: what this window runs, and what is installed when that is something else
  function versionPrefs() {
    const v = state.version;
    if (!v) return '';
    const more = v.disk ? ` · <b><span class="mono">${esc(v.disk.text)}</span> is installed</b> <button class="ew-link" data-action="restart-app"${state.restarting || v.queued ? ' disabled' : ''}>${v.queued ? 'Restarts when it is done' : restartWait() ? 'Restart when it is done' : 'Restart Rivet'}</button>` : '';
    return `<div class="ver-note">Rivet <span class="mono">${esc(v.text)}</span> · opened ${esc(mgWhen(v.started_at))}${more}</div>`;
  }

  /* ---- health checks (backend/health.py, 2026-11-01) ---- */
  function onHealth(msg) {
    if (msg.health && Array.isArray(msg.health.checks)) state.health = msg.health;
    const ev = msg.event;
    if (ev && state.healthRun) {
      if (ev.step === 'done') {
        state.healthRun = Object.assign({}, state.healthRun, { phase: 'done', ok: ev.status === 'ok', summary: ev.summary || ev.msg || '' });
        if (ev.health && Array.isArray(ev.health.checks)) state.health = ev.health;
        if (ev.status === 'ok') { toast(ev.summary || 'Fixed.', false, 5000); state.healthRun = null; }
      } else if (ev.msg) state.healthRun.msg = ev.msg;
    }
    render();
  }
  function renderHealth() {
    const checks = ((state.health || {}).checks || []).filter(c => c && c.id);
    if (!checks.length) return '';
    return `<div class="health">${checks.map(c => {
      const r = state.healthRun && state.healthRun.id === c.id ? state.healthRun : null;
      const running = r && r.phase === 'running', failed = r && r.phase === 'done' && !r.ok;
      return `<div class="health-banner${failed ? ' fail' : ''}" data-id="${esc(c.id)}" role="status">
        <span class="glyph warn" aria-hidden="true">!</span>
        <div class="hb-body"><div class="hb-title">${esc(c.title)}</div><div class="hb-detail">${esc(c.detail)}</div>
          ${failed ? `<div class="hb-fail">${esc(r.summary)}</div>` : ''}</div>
        ${running ? `<span class="hb-busy"><span class="spin"></span>${esc(r.msg || 'Working…')}</span>`
          : `<button class="btn small primary" data-action="health-fix" data-id="${esc(c.id)}"${checkBusy() ? ' disabled title="Not while an update or a fix is running"' : ''}>${esc(failed ? 'Try again' : c.fix_label || 'Fix it')}</button>`}
      </div>`; }).join('')}</div>`;
  }

  // A view renderer threw: say so on screen, with a way out, instead of leaving a stale
  // DOM whose every later event throws again.
  function renderCrash(err) {
    const text = String((err && err.message) || err || 'unknown error');
    console.error('[rivet] render failed in view "' + state.view + '": ' + ((err && err.stack) || err));
    state.lastBug = { where: 'render ' + state.view, error: text };
    try {
      el.name.textContent = 'Rivet';
      el.sub.textContent = 'something went wrong drawing this screen';
      el.actions.innerHTML = '';
      el.searchWrap.style.display = 'none';
      el.menu.hidden = true; state.menuOpen = false;
      el.overlay.innerHTML = ''; _overlay = '';
      el.main.innerHTML = `<div class="hero crash" data-crash="1"><div class="inner">
        <div class="ring bad">!</div>
        <h1>Rivet hit a bug drawing this screen</h1>
        <p>The “${esc(state.view)}” screen could not be drawn. Nothing on the system was touched by this; checking again rebuilds the screen from scratch.</p>
        <pre class="crash-msg">${esc(text)}</pre>
        <div class="actions"><button class="btn primary" data-action="check-now" data-force="1">Check for updates</button></div>
      </div></div>`;
    } catch (e2) {
      console.error('[rivet] crash screen failed too: ' + e2);
    }
  }

  function renderHeader() {
    const nOther = ewTickedIds().length;          // 2026-11-10: ticked Other-software rows run after the system ones
    const nLeft = leftOn() ? 1 : 0;
    const n = state.selected.size + nOther + nLeft;
    const away = ewTickedIds().map(ewItemById).some(it => it && (ewMachine(it) || it.source === 'ha')), shaker = ewShaker();
    const when = !away || !state.selected.size ? '' : shaker ? `. Other machines and Home Assistant start when the system updates are over, because they replace ${esc(shaker)}` : '. Other machines and Home Assistant run at the same time as this PC';
    const nowTitle = !n ? ' title="Nothing is ticked"' : nOther || nLeft ? ` title="${andList([state.selected.size ? plural(state.selected.size, 'system update') : '', nLeft ? `removing ${plural(leftCount(), 'package')} nothing needs any more` : '', nOther ? plural(nOther, 'Other software update') : ''].filter(Boolean))}${when}"` : '';
    const h = host();
    const os = h.os || 'Fedora';
    let sub;
    switch (state.view) {
      case 'loading': sub = showCheckButton() ? 'Still checking… this is taking longer than usual' : 'Checking for updates…'; break;
      case 'applying': sub = applyingSub(); break;
      case 'done': sub = state.apply && state.apply.failed ? `${os} · update failed`
        : state.apply && state.apply.warned ? `${os} · updated, with a warning` : `${os} · updated just now`; break;
      case 'error': sub = state.staleCheck ? `${os} · the last check did not finish` : `${os} · could not check`; break;
      case 'held': sub = `${os} · ` + (state.held && state.held.phase === 'result'
        ? ({ kept: 'pinned build kept', rolled_back: 'rolled back, pinned again' }[(state.held.result || {}).kind] || 'pinned build')
        : 'trying a pinned build'); break;
      case 'doctor': sub = `${os} · ` + ({ working: 'looking into it', fixing: 'running the fix',
        fixed: state.doctor && state.doctor.result && state.doctor.result.ok ? 'fixed' : 'the fix did not work' }[(state.doctor || {}).phase] || 'diagnosis'); break;
      case 'boot': sub = 'Starting…'; break;
      default: sub = state.checking ? `${os} · checking…${showCheckButton() ? ' (taking a while)' : ''}`
        : state.staleCheck ? `${os} · checked ${hhmm(state.doc && state.doc.checked_at)} · the last check did not finish`
        : `${os} · checked ${hhmm(state.doc && state.doc.checked_at)}`;
    }
    const words = runWords();                    // 2026-12-30: while a run goes on, what it is doing, whatever is on screen
    if (words && /^(updates|empty|done)$/.test(state.view)) sub = words;
    el.name.textContent = state.view === 'applying' || (state.view === 'done' && runOn()) ? 'Updating…' : 'Rivet';
    // Other software's pointer lives here, not as a summary chip: the summary row is full at 1280 px
    // 2026-11-10: a visible way to re-check, right where the time of the last check is shown
    // (the menu entry and the R key were the only ones). Hidden while a check is running.
    const recheck = state.view === 'updates' && !state.checking && !words
      ? ` <button class="recheck" data-action="check-now" title="Check for updates now (R)" aria-label="Check for updates now"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 1 0-2.3 6.2"/><path d="M20 4v7h-7"/></svg></button>` : '';
    el.sub.innerHTML = esc(sub) + recheck + (state.view === 'updates' ? ewPointer() : '');

    let html = '';
    if (state.view === 'updates') {
      const nSec = securityCount();
      html = `<button class="btn" data-action="select-security" ${nSec ? '' : 'disabled'} title="Select only the updates that carry a security advisory">Security only</button>
              <button class="btn" data-action="select-safe" title="Select everything except conflicts, plus any critical security fix">Safe only</button>
              <button class="btn primary" data-action="update-now" ${n ? '' : 'disabled'}${nowTitle}>Update now <span class="count">${n}</span></button>`;
    } else if (state.view === 'empty' || state.view === 'error') {
      html = `<button class="btn" data-action="check-now">Check now</button>`;
      // nothing pending in dnf/Flatpak/fwupd, but Other-software rows can be ticked: they need the button too
      if (state.view === 'empty' && (leftCount() || ewItems().some(ewTickable))) html += `<button class="btn primary" data-action="update-now" ${n ? '' : 'disabled'}${nowTitle}>Update now <span class="count">${n}</span></button>`;
    } else if (state.view === 'loading' && showCheckButton()) {
      html = `<button class="btn" data-action="check-now" data-force="1">Check for updates</button>`;
    }
    el.actions.innerHTML = html;
  }

  function securityCount() { return allItems().filter(it => selectable(it) && isSecurity(it)).length; }

  function applyingSub() {
    const a = state.apply;
    if (!a) return '';
    const done = a.steps.filter(s => s.state === 'done' || s.state === 'skip').length;
    const cur = a.steps.find(s => s.state === 'active');
    const step = `Step ${Math.min(done + 1, a.steps.length)} of ${a.steps.length}${cur ? ' · ' + cur.label.toLowerCase() : ''}`;
    return runOn() && state.run.lanes.length > 1 ? `${runWords()} · ${step[0].toLowerCase()}${step.slice(1)}` : step;
  }

  /* ---- Updates list ---- */
  function renderUpdates() {
    const q = state.query.trim().toLowerCase();
    const matches = (it) => !q || (`${it.display_name} ${it.name} ${it.verdict} ${it.from} ${it.to} ${it.ref} ${it.advisory ? it.advisory.id : ''} ${it.needs ? `${it.needs.what || ''} ${it.needs.line || ''}` : ''}`).toLowerCase().includes(q);
    const all = sortItems(allItems());
    const f = flags();
    const reboot = all.filter(it => it.requires_reboot).length;
    const security = f.security_count != null ? f.security_count : all.filter(isCritical).length;
    const blocked = f.blocked_count != null ? f.blocked_count : all.filter(isBlocked).length;
    const sel = [...state.selected].map(byId).filter(Boolean);
    const selSize = sel.reduce((s, it) => s + (it.size_bytes || 0), 0);
    const totalSize = (state.doc.summary && state.doc.summary.total_bytes) || all.reduce((s, it) => s + (it.size_bytes || 0), 0);
    const pool = all.filter(sweepable);
    const allOn = pool.length && pool.every(it => state.selected.has(it.id));
    const anyOn = pool.some(it => state.selected.has(it.id));
    const selReboot = sel.some(it => it.requires_reboot);

    let out = (state.checking ? `<div class="progress indet checking" title="Checking for updates…"><i></i></div>` : '') + `<div class="summary">
      <span class="stat"><b>${all.length}</b> update${all.length === 1 ? '' : 's'}</span>
      <span class="stat warn"><b>${reboot}</b> need reboot</span>
      <span class="stat bad"><b>${security}</b> security</span>
      <span class="stat bad"><b>${blocked}</b> blocked</span>
      ${selReboot ? `<span class="chip" title="The selection needs a restart to finish"><span class="dot"></span>REBOOT REQUIRED</span>` : ''}
      ${security ? `<span class="chip red"><span class="dot"></span>SECURITY</span>` : ''}
      ${heldItems().some(i => i.hold_state === 'candidate' || i.hold_state === 'trial') ? `<span class="chip held-chip" data-action="scroll-held" role="button" title="A newer build of something you pinned is out. Scroll to Held back."><span class="dot"></span>PINNED BUILD TO TRY ↓</span>` : ''}
      <span class="spacer"></span>
      <span class="meta"><span>${fmtBytes(selSize)} selected · ${fmtBytes(totalSize)} total</span>
        <label class="selall" data-action="select-all-global"><span class="cb ${allOn ? 'on' : anyOn ? 'mixed' : ''}"></span>Select all</label></span>
    </div>
    <div class="list" id="list">`;

    let shown = 0;
    for (const g of groups()) {
      // System (dnf): one row per cluster, routine clusters folded into one accordion row.
      // A cluster is shown when any member matches the filter; its member list then
      // shows the matching members. Everything else: one row per item, as before.
      const clustered = CLUSTERED_GROUPS.has(g.id)
        ? clustersOf(g.id).map(c => ({ c, info: clusterInfo(c), hit: c.members.filter(matches) })).filter(x => x.hit.length) : null;
      const items = clustered ? clustered.reduce((a, x) => a.concat(x.hit), []) : sortItems((g.items || []).filter(matches));
      if (!items.length) continue;
      const pick = items.filter(sweepable);
      const gAll = pick.length && pick.every(it => state.selected.has(it.id));
      const gAny = pick.some(it => state.selected.has(it.id));
      const gBlocked = items.some(isBlocked);
      const title = `${(g.title || g.id)}${g.subtitle ? ' · ' + g.subtitle : ''}`.toUpperCase();
      let body, rows;
      if (clustered) {
        const routine = clustered.filter(x => x.info.routine);
        const rest = sortClusters(clustered.filter(x => !x.info.routine));
        rows = rest.length + (routine.length ? 1 : 0);
        body = rest.map(x => renderCluster(x, q)).join('') + (routine.length ? renderRoutine(g, routine, q) : '');
      } else {
        rows = items.length;
        body = items.map(renderRow).join('');
      }
      shown += rows;
      out += `<div class="group-h"><span class="group-title">${esc(title)}<span class="n">${items.length}</span>${rows < items.length ? `<span class="rows" title="${items.length} packages shown as ${rows} rows">in ${rows} row${rows === 1 ? '' : 's'}</span>` : ''}</span>
        <label class="selall" data-action="select-group" data-group="${esc(g.id)}"${pick.length ? '' : ` title="Nothing here can be ticked now${gBlocked ? ': Steam is running' : ''}"`}><span>Select all</span><span class="cb ${gAll ? 'on' : gAny ? 'mixed' : ''} ${pick.length ? '' : 'disabled'}"></span></label></div>
        <div class="card" data-group="${esc(g.id)}">`;
      if (gBlocked) {
        out += `<div class="banner red"><span class="risk red"></span><span>Steam is running. Quit Steam before applying Flatpak runtime updates, or game launches break until Steam restarts.</span>
          <span class="spacer"></span><button class="btn danger" data-action="quit-steam">Quit Steam</button></div>`;
      }
      out += body;
      out += `</div>`;
    }
    if (!shown) out += `<div class="empty-search">Nothing matches “${esc(state.query)}”. <button class="btn small ghost" data-action="clear-search">Clear</button></div>`;
    out += renderLeftovers(q);
    out += renderElsewhereSection(q);
    out += renderHeldSection();      // last: pins are the user's own "not now" (2026-11-03)
    out += `</div>`;
    return out;
  }

  /* ---- Leftovers (2026-12-30, CONTRACT.md "Leftovers") ----
     state.json's top-level `leftovers`: ONE row for the packages of this PC that nothing needs any more. Like Other
     software it is never in `selected`, a bulk button or a count; its own tick is the consent, and it goes into the
     system part of the run as the id `leftovers:dnf`. "Put them back" is a run of its own, `leftovers:undo`. */
  const LEFT_REMOVE = 'leftovers:dnf', LEFT_UNDO = 'leftovers:undo';
  function leftovers() { const l = state.doc && state.doc.leftovers; return l && typeof l === 'object' && l.status === 'ok' ? l : null; }
  function leftCount() { const l = leftovers(); return l ? (l.members || []).length : 0; }
  function leftOn() { return state.leftTick && leftCount() > 0; }
  function leftShown() { const l = leftovers(); return !!l && (leftCount() > 0 || !!l.undo || (l.kept || []).length > 0 || (l.programs || []).length > 0); }
  // an update of a package nothing needs: the row says so and points here (not while the owner keeps it)
  function isLeftover(it) { return !!(it.needs && it.needs.leftover) && ((leftovers() || {}).members || []).some(m => m.name === it.name); }
  function leftTag(items) {
    const n = items.filter(isLeftover).length;
    if (!n) return '';
    return `<button class="left-tag" data-action="scroll-left" title="Go to the packages nothing needs any more: you can remove them there">${n === items.length ? 'Nothing needs this any more' : `Nothing needs ${n} of these any more`} ↓</button>`;
  }
  function leftWait() { return ewBusy() || state.starting ? 'Wait: an update is still running' : ''; }
  function renderLeftovers(q) {
    const l = leftovers();
    if (!leftShown()) return '';
    const hit = (m) => !q || `${m.name} ${m.summary || ''} ${m.why || ''} ${(m.starts || []).join(' ')}`.toLowerCase().includes(q);
    const members = (l.members || []).filter(hit), kept = (l.kept || []).filter(hit), stays = (l.stays || []).filter(hit), progs = (l.programs || []).filter(hit), n = leftCount(), u = l.undo, np = (l.programs || []).length;
    if (q && !members.length && !kept.length && !stays.length && !progs.length) return '';
    const more = n + np + (l.kept || []).length + (l.stays || []).length > 0;       // something to open the row for
    const on = leftOn(), open = more && (state.leftOpen || !!q), wait = leftWait(), off = wait || state.leftKeeping ? ` disabled title="${esc(wait || 'Saving your answer')}"` : '';
    const days = (iso) => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }); };
    // a program with a command or a launcher (2026-12-30 e): in the tick only after "Remove it too". Once it is there it is a
    // package like the others (one button, Keep it); "Leave it" shows only where a chosen one stays for a reason of its own
    const progBtn = (m, go) => `<button class="btn small ghost" data-action="left-program" data-id="${esc(m.id)}" data-on="${go ? 1 : 0}" aria-label="${go ? `Remove ${esc(m.name)} too` : `Leave ${esc(m.name)}`}"${off || ` title="${go ? `List ${esc(m.name)} with the others; it goes when you tick them` : `Not with the others: ${esc(m.name)} stays`}"`}>${state.leftKeeping === 'p:' + m.id ? 'Saving…' : go ? 'Remove it too' : 'Leave it'}</button>`;
    // "Keep it": on a package in the tick and on a program in its block. It also takes back "Remove it too".
    const keepBtn = (m) => `<button class="btn small ghost" data-action="left-keep" data-id="${esc(m.id)}" data-on="1" aria-label="Keep ${esc(m.name)}"${off || ` title="Never offer to remove ${esc(m.name)} again"`}>${state.leftKeeping === m.id ? 'Keeping…' : 'Keep it'}</button>`;
    const names = (xs) => xs.map(m => `<div class="left-m quiet"><span class="name">${esc(m.name)}</span><span class="what">${esc((m.why || '').replace(/^(it|its|you|your|no|several|the)\b/, w => w.charAt(0).toUpperCase() + w.slice(1)))}</span>${m.chosen ? progBtn(m, false) : ''}</div>`).join('');
    const some = (xs) => andList(xs.slice(0, 3).map(m => m.name).concat(xs.length > 3 ? [`${xs.length - 3} more`] : []));
    const starts = (m) => { const s = m.starts || []; return s.length > 4 ? `${s.slice(0, 3).join(', ')} and ${s.length - 3} more` : andList(s); };
    let html = `<div class="group-h left-h"><span class="group-title">NOT NEEDED ANY MORE${n ? `<span class="n">${n}</span>` : ''}</span></div><div class="card left-card">`;
    html += `<div class="row left-row ${open ? 'open' : ''}"${more ? ` data-action="left-expand" role="button" aria-expanded="${open}"` : ''}>
      ${n ? `<span class="cb ${on ? 'on' : ''}" data-action="left-tick" role="checkbox" aria-checked="${on}" aria-label="Remove them in this run" tabindex="0" title="Remove them in this run, after the updates"></span>` : ''}
      <div class="body"><div class="hd"><span class="name">${esc(n ? l.summary : 'Nothing to remove now')}</span></div>
        <div class="verdict">${n ? 'They came along with something that no longer uses them. Tick to remove them; you can put them back for 30 days.' : np ? `No package needs ${esc(some(l.programs))}, but you may be starting ${np === 1 ? 'it' : 'them'} yourself. Open this to decide.` : (l.kept || []).length ? `You keep ${esc(some(l.kept))}.` : (l.stays || []).length ? 'What nothing needs stays for a reason: open this to see it.' : 'Every package on this PC is used by something, or was installed by you.'}</div></div>${more ? svgChev : ''}</div>`;
    if (open) {
      html += `<div class="left-d">
        ${n ? `<p class="left-p">No installed package needs these, and nobody asked for them by name. No program you have running now has them loaded, and none of them has a service switched on. Rivet looks again right before it removes them and stops if dnf wants to touch anything else. What nobody can see from here: a program you built yourself might use one.</p>` : ''}
        ${members.map(m => `<div class="left-m"><span class="name">${esc(m.name)}</span><span class="what" title="${esc(m.summary || '')}">${esc(m.summary || '')}</span><span class="size">${fmtBytes(m.size_bytes)}</span>${keepBtn(m)}</div>`).join('')}
        ${progs.length ? `<h4>PROGRAMS NOTHING NEEDS</h4><p class="left-p">No package needs these${n ? ' either' : ''}, but you may be starting them yourself, so they are not part of the tick.</p>${progs.map(m => `<div class="left-m prog"><span class="name">${esc(m.name)}</span><span class="what" title="${esc(m.summary || '')}">${esc(m.summary || '')}<span class="cmd" title="${esc((m.starts || []).join(', '))}">You start it with: <b>${esc(starts(m))}</b></span></span><span class="size">${fmtBytes(m.size_bytes)}</span>${progBtn(m, true)}${keepBtn(m)}</div>`).join('')}` : ''}
        ${kept.length ? `<h4>YOU KEEP</h4>${kept.map(m => `<div class="left-m"><span class="name">${esc(m.name)}</span><span class="what">Nothing needs it, and Rivet leaves it alone.</span><button class="btn small ghost" data-action="left-keep" data-id="${esc(m.id)}" data-on="0" aria-label="Offer ${esc(m.name)} again"${off || ' title="List it with the others again"'}>Offer it again</button></div>`).join('')}` : ''}
        ${stays.length ? `<h4>LEFT ALONE BY RIVET</h4>${names(stays)}` : ''}</div>`;
    }
    if (u && !q) html += `<div class="left-undo"><span>${esc(`${plural(u.count, 'package')} removed ${days(u.at)} (${fmtBytes(u.size_bytes)}). You can put ${u.count === 1 ? 'it' : 'them'} back until ${days(u.until)}.`)}</span>
      <button class="btn small" data-action="left-undo"${wait ? ` disabled title="${wait}"` : ` title="${esc(u.names.slice(0, 12).join(', ') + (u.names.length > 12 ? ` and ${u.names.length - 12} more` : ''))}"`}>Put ${u.count === 1 ? 'it' : 'them'} back</button></div>`;
    return html + '</div>';
  }

  /* ---- Other software (npm, pipx, uv, cargo, HA, podman, GNOME ext, AppImage) ---- */
  // A top-level state.json object (`elsewhere`, its name until 2026-10-31), never a group: never
  // in `selected` or an apply plan, never counted in the summary or the top-bar badge. Each row
  // says what the thing is and who uses it, and offers one button by its `action`: Update /
  // Install in HA (otherUpdate, streamed into the row), Open, or Copy. Since 2026-11-10 an
  // Update / Install in HA row also has a checkbox of its own (`ewTicked`): ticked rows run after
  // Update now's system run, through otherUpdateMany. CONTRACT.md "Other software".
  const EW_SRC = { npm: 'npm', pipx: 'pipx', uv: 'uv', cargo: 'cargo', ha: 'HA', podman: 'podman', 'gnome-ext': 'GNOME ext', appimage: 'AppImage' };
  const EW_BADGE = { major: ['major', 'MAJOR'], minor: ['minor', 'MINOR'], patch: ['patch', 'PATCH'], unknown: ['grey', 'NEW VERSION'] };
  // Where a row lives, in the order the section shows them (CONTRACT.md "Front page", 2026-10-31 c)
  const EW_GROUPS = [
    { id: 'pc', title: 'This PC', sources: ['npm', 'pipx', 'uv', 'cargo', 'gnome-ext', 'appimage'] },
    { id: 'ha', title: 'Home Assistant', sources: ['ha'] },
    { id: 'containers', title: 'Containers', sources: ['podman'] },
  ];
  const EW_SEV = { major: 0, minor: 1, patch: 2, unknown: 3 };
  const EW_STATUS = { ok: 0, updated: 0, failed: 1, cant_check: 2, rebuilt: 3 };
  function elsewhere() { const e = state.doc && state.doc.elsewhere; return e && typeof e === 'object' ? e : null; }
  // settings.show_containers (2026-11-01, default off): no Containers section, no podman rows anywhere
  function ewShowContainers() { return state.settings.show_containers === true; }
  function ewItems() {
    const e = elsewhere(), all = (e && Array.isArray(e.items)) ? e.items : [];
    return ewShowContainers() ? all : all.filter(i => i.source !== 'podman');
  }
  // what waits for the person: on another machine only the rows with a button (2026-12-27 r)
  function ewStale() { return ewItems().filter(i => i.status === 'ok' && (!ewMachine(i) || (!i.as_of && (mgIsRow(i) || mgRemovables(i).length > 0)))).length; }
  function ewRunning() { return Object.values(state.ewRuns).find(r => r.phase === 'running') || null; }
  // one row streaming, a bulk run between two rows, or Home Assistant restarting: no other Update now
  function ewBusy() { return !!(ewRunning() || state.ewBatch || state.ewHaRestart || runOn() || runAsks()); }
  const EW_FAILED = ['failed', 'fix_failed'];      // update failures; a failed Remove keeps its HA link
  // a row whose last run failed (and is not running now) can ask Claude to fix it (otherFix)
  // 2026-12-27 b: `partial` (another machine: some packages went in, the rest need you there) reads the same way
  function ewNeedsYou(it) { return /^(needs_you|partial)$/.test((it.last_run || {}).result || ''); }
  function ewRunFailed(it) { return EW_FAILED.includes((it.last_run || {}).result) && !(state.ewRuns[it.id] && state.ewRuns[it.id].phase === 'running'); }
  // a row of another machine (2026-12-27 i): only when the backend says so (`can_fix`: "steps" = Rivet
  // does it itself, "claude" = only Claude can look into it); a clean row has no button
  function ewFixable(it) { return ewLocal(it) ? false : it.action === 'restart_update' || it.restarting || it.login ? false : it.source === 'machine' ? !!it.can_fix && !(state.ewRuns[it.id] && state.ewRuns[it.id].phase === 'running') : ewRunFailed(it); }
  function ewFixNeedsClaude(it) { return noClaude() && it.can_fix !== 'steps'; }
  function ewFixTitle(it) {
    if (it.source !== 'machine') return 'Claude looks into it (Home Assistant state and logs), retries once, restarts Home Assistant only if a restart is pending';
    const where = it.machine_label || 'the other machine';
    return it.can_fix === 'steps' ? `Puts it right on ${where} (restarts the service, links or installs what is missing), then checks again. Deletes nothing.` : `Claude looks into it on ${where} and can try the update once more. Deletes nothing.`;
  }
  // Fix it needs the Claude Code CLI (2026-11-01 abuse pass): without it the button is a quiet note
  const NO_CLAUDE_TITLE = 'Fix it asks Claude Code to look into a failure. Install Claude Code (claude.com/claude-code), run claude once to log in, then reopen Rivet.';
  function noClaude() { return state.caps.claude === false; }
  function noClaudeNote(cls) { return `<span class="no-claude ${cls || ''}" title="${NO_CLAUDE_TITLE}">Install Claude Code to enable Fix it</span>`; }
  function ewIntegration(it) { return it.source === 'ha' && it.kind === 'integration'; }
  // Other machines (2026-12-27, CONTRACT.md "Other machines"): one group per entry of
  // elsewhere.machines, after the built-in ones, shown even with no rows (its status line says why).
  // A machine row whose machine is not listed (an older state.json, the config row) lands in "Other machines".
  function ewMachines() { const e = elsewhere(); return (e && Array.isArray(e.machines)) ? e.machines : []; }
  function ewMachine(it) { return it.source === 'machine'; }
  // Updating another machine (2026-12-27 b, CONTRACT.md "Applying"). A machine whose entry says
  // hold_when_unwell is left alone while this PC reports a problem: the same two facts
  // rivet-apply reads (machines_apply.unwell), so the page offers nothing it would refuse.
  function ewUnwell() { return ((state.health || {}).checks || []).length > 0 || !!(state.doc && state.doc.status === 'error'); }
  function ewHeld(it) {
    if (!it || !ewMachine(it) || !/^(update|turn_on|restart_update)$/.test(it.action || '') || it.status !== 'ok') return null;
    return ewHeldMachine(it);
  }
  function ewHeldMachine(it) {
    const m = ewMachines().find(x => x.id === it.machine);
    return m && m.hold_when_unwell === true && ewUnwell()
      ? `Not now: this PC reported a problem, and ${m.label || it.machine_label || 'that machine'} is set to be left alone until that is cleared` : null;
  }
  // 2026-12-27 h: some packages of this row go in only with that machine's password. The bridge asks for it
  // in a native box; it never reaches this page.
  function ewPassword(it) { return it && ewMachine(it) && /^(update|restart_update)$/.test(it.action || '') && it.password && (it.password.names || []).length ? it.password : null; }
  function ewPasswordTitle(it) { return ewPassword(it) ? `Asks for the password of ${it.machine_label || 'that machine'} first. ` : ''; }
  // Homebrew packages that can only be removed (2026-12-27 g, machines_remove.py): `remove` on a member is
  // the command, there only when apply is on and Homebrew no longer offers a package of yours
  function ewPkgKey(p) { return (p.cask ? 'cask:' : 'formula:') + p.name; }
  function ewRemovables(it) { return ewMachine(it) && it.status === 'ok' && !it.as_of && !ewHeldMachine(it) ? (it.members || []).filter(p => p.remove) : []; }
  function ewLeftovers(it) { return (it.members || []).filter(p => p.leftover && !p.stuck); }
  function ewAfterOff(it) { return !!it && ewMachine(it) && !!it.after_check && it.after_check.ok === false; }
  // the first thing an update left off on another machine that is still so (a service on its old version is a note)
  function ewOpen(it) {
    const ac = it.after_check || {};
    return String((ac.problems || [])[0] || (it.can_fix === 'steps' && (ac.notes || [])[0]) || '').replace(/ \(brew [^)]*\)/, '');
  }
  // the line of a run (an Update, a Remove) with that open problem behind it, unless the line names it itself
  function ewNote(it, text) {
    const open = ewMachine(it) ? ewOpen(it) : '', last = it.last_run || {};
    if (!open || last.needs_password && !last.package || text.replace(/ \(brew [^)]*\)/g, '').toLowerCase().includes(open.toLowerCase())) return text;
    return `${text.replace(/\.$/, '')}. Since the last update: ${open}.`;
  }
  function ewGroups() {
    const ms = ewMachines();
    const stray = ewItems().some(i => ewMachine(i) && !ms.some(m => m.id === i.machine));
    return EW_GROUPS.concat(ms.map(m => ({ id: 'm:' + m.id, title: m.label || m.host || m.id, sources: [], machine: m })),
      stray ? [{ id: 'm:', title: 'Other machines', sources: [] }] : []);
  }
  function ewGroupOf(it) {
    if (ewMachine(it)) return 'm:' + (ewMachines().some(m => m.id === it.machine) ? it.machine : '');
    const g = EW_GROUPS.find(x => x.sources.includes(it.source)); return g ? g.id : 'pc';
  }
  const EW_RISK = { red: 0, yellow: 1, green: 2 };
  // a machine's rows: "did not answer" first, then red, yellow, green; failed and can't-check last
  function ewMachineSort(items) {
    const rank = (it) => /:_host$/.test(it.id) ? -1 : it.status === 'ok' ? (it.risk in EW_RISK ? EW_RISK[it.risk] : 1) : it.status === 'failed' ? 5 : 6;
    return items.map((it, i) => [it, i]).sort((a, b) => (rank(a[0]) - rank(b[0])) || (a[1] - b[1])).map(p => p[0]);
  }
  // "13:02" today, "Dec 26 13:02" otherwise
  function ewWhen(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return String(iso || '');
    return (d.toDateString() === new Date().toDateString() ? '' : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ' ') + hhmm(iso);
  }
  // the status line beside a machine's name: its system, then what machines.py says about it
  function ewMachineNote(m) {
    const text = [m.os, m.note].filter(Boolean).join(' · ');
    return text ? `<span class="ew-mnote ${m.status === 'failed' ? 'bad' : m.status === 'unreachable' ? 'off' : ''}" title="${esc(text + (m.error ? ' (' + m.error + ')' : ''))}">${esc(text)}</span>` : '';
  }
  // stale rows major -> minor -> patch -> unknown (an updated row keeps its place), then failed, then can't check
  function ewSort(items) {
    const rank = (m, k, d) => (k in m ? m[k] : d);
    return items.map((it, i) => [it, i]).sort((a, b) =>
      (rank(EW_STATUS, a[0].status, 1) - rank(EW_STATUS, b[0].status, 1))
      || (rank(EW_SEV, a[0].severity, 3) - rank(EW_SEV, b[0].severity, 3)) || (a[1] - b[1])).map(p => p[0]);
  }
  // The safe set (same rule as Bridge.other_safe): patch releases and image pulls that need no
  // confirmation, carry no warning and do not restart or reboot Home Assistant or a device.
  // 2026-11-01: Home Assistant add-ons and integrations at any non-major bump too (a major
  // still asks in its own row); an integration makes Home Assistant restart ONCE at the end.
  function ewSafe(it) {
    return !ewMachine(it) && it.status === 'ok' && (it.action === 'update' || it.action === 'ha_install') && !it.confirm
      && it.severity !== 'major' && !it.warning && !it.pulled && !/^(core|os|supervisor|firmware)$/.test(it.kind || '')
      && (it.severity === 'patch' || it.source === 'podman' || (it.source === 'ha' && /^(addon|integration)$/.test(it.kind || '')));
  }
  // Ticked for Update now (2026-11-10, same rule as Bridge.other_tickable): a row whose own button
  // is Update / Install in HA. Unticked by default, and no Select all / Safe only / Security only
  // ever ticks one: only a click on its checkbox does, so a major version is never swept in.
  // The tick is the consent (2026-12-29): no question behind it, not for HA core (runs last, restarts Home
  // Assistant) and not for a yellow row of another machine. What the row will do is in the checkbox's title.
  // 2026-12-29: HA OS, the supervisor and firmware too, where Home Assistant can install them (HA OS runs last).
  // Never: a setting (turn_on), macOS itself (restart_update), a row that only removes things, one on hold.
  function ewTickable(it) {
    if (ewLocal(it)) return true;      // 2026-12-29: your own script, firmware included
    return !!it && it.button !== 'Clean up' && !ewHeld(it) && it.status === 'ok' && (it.action === 'update' || it.action === 'ha_install');
  }
  function ewShaker() { return [...state.selected].map(id => state.shakes[id]).find(Boolean); }
  function ewTickTitle(it) {
    if (state.ewTicked.has(it.id)) return 'Leave it out of Update now';
    // 2026-12-30: on a day the system update restarts what the others are reached over, they come after it
    const shaker = ewShaker(), beside = shaker ? `after the system updates, because they replace ${shaker}` : 'at the same time as the system updates';
    const when = ewCore(it) ? 'runs last and restarts Home Assistant: automations pause for a few minutes'
      : ewLocal(it) ? 'after everything else' : ewMachine(it) || it.source === 'ha' ? beside : 'after the system updates';
    return `Include in Update now (${when}): ${ewPasswordTitle(it)}${ewDoes(it, true)}`;
  }
  function ewCheckbox(it) {
    const on = state.ewTicked.has(it.id);
    return !ewTickable(it) ? ewNoCheckbox : `<span class="cb ${on ? 'on' : ''}" data-action="ew-tick" data-id="${esc(it.id)}" role="checkbox" aria-checked="${on}" aria-label="Include ${esc(ewName(it))} in Update now" tabindex="0" title="${esc(ewTickTitle(it))}"></span>`;
  }
  const ewNoCheckbox = '<span class="cb-slot" aria-hidden="true"></span>';
  // Local actions (2026-12-29, backend/local_actions.py): a script of the owner's behind a row Rivet cannot
  // update itself. Its `before` is a step for the person ("plug it in"), asked by the bridge when the row's
  // turn comes ({"type":"local","ask":{...}}) and answered with localAnswer; only here is it drawn.
  function ewLocal(it) { return !!it && it.action === 'local' && it.status === 'ok' && !ewMachine(it); }
  function onLocalAsk(ask) {
    const was = state.localAsk;
    if (!ask && !was) return;
    state.localAsk = ask || null;
    const r = state.ewRuns[(ask || was).id];
    if (ask) state.ewRuns[ask.id] = { id: ask.id, phase: 'running', lines: [], msg: 'Waiting for you…', pct: null };
    else if (r && r.phase === 'running') r.msg = 'Starting…';
    render();
  }
  function localAnswer(go) { if (state.localAsk) send({ cmd: 'localAnswer', id: state.localAsk.id, go }); }
  function renderLocalAsk() {
    const a = state.localAsk;
    if (!a) return '';
    return `<div class="backdrop"><div class="modal small local-ask" role="alertdialog" aria-label="${esc(a.name)}" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><span class="t">${esc(a.name)}</span></div>
      <div class="modal-b"><p class="confirm-text">${esc(a.text)}</p>
        <div class="confirm-actions"><button class="btn" data-action="local-not-now">Not now</button>
          <button class="btn primary" data-action="local-continue">Continue</button></div></div>
    </div></div>`;
  }
  function ewCore(it) { return !!it && it.source === 'ha' && it.kind === 'core'; }
  // 2026-12-29: HA OS, the supervisor and device firmware, where Home Assistant can install them: a tick or
  // a click runs them without a question (`reason` says what it costs), after every other row, OS last
  function ewSystem(it) { return !!it && it.source === 'ha' && it.action === 'ha_install' && /^(os|supervisor|firmware)$/.test(it.kind || ''); }
  function ewItemById(id) { return ewItems().find(i => i.id === id) || null; }
  function ewTickedIds() { return [...state.ewTicked].filter(id => ewTickable(ewItemById(id))); }
  // ---- where a row of the run stands (2026-12-30): places work side by side, inside one place it is one
  // after the other. The bridge calls a place a lane; the word is never on screen.
  function ewLaneOf(id) { return ((state.ewBatch || {}).lanes || []).find(l => l.ids.includes(id)) || null; }
  function ewWaitText(id) {
    const b = state.ewBatch, l = ewLaneOf(id);
    if (!b || !b.ids.includes(id) || state.ewRuns[id]) return '';
    if (!l) return `Waiting its turn (${b.ids.indexOf(id) + 1} of ${b.ids.length})`;
    if (l.held.includes(id)) return 'Not run: the system update failed. It is still ticked.';
    if (b.stopping) return 'Not started: the run stops before this one';
    if (l.kind === 'local' && b.lanes.some(x => x !== l && !x.over)) return 'Waits until everything else is done';
    if (l.now === '_system' || l.waits) return 'Waiting for the system updates';
    return `Waiting its turn (${l.ids.indexOf(id) + 1} of ${l.ids.length})`;
  }
  // the group on screen a place's progress belongs to: the one of the row it is at
  function ewLaneGroup(l) {
    const at = l.ids.includes(l.now) ? l.now : l.ids.find(x => !state.ewBatch.done.includes(x)) || l.ids[l.ids.length - 1], it = ewItemById(at);
    return it ? ewGroupOf(it) : null;
  }
  function ewLaneBusy(l) { return !l.over && !!l.now && l.now !== '_system' && l.ids.length > 0; }
  // "Updating 2 of 3" beside a group's name. Stop is for the whole run, so there is one: on the first group that works
  function ewBatchRun(gid) {
    const b = state.ewBatch;
    if (!b) return '';
    const busy = b.lanes.filter(ewLaneBusy).map(l => ({ l, g: ewLaneGroup(l) }));
    const order = ewGroups().map(g => g.id), mine = busy.find(x => x.g === gid);
    if (!mine) return '';
    const first = busy.map(x => x.g).sort((x, y) => order.indexOf(x) - order.indexOf(y))[0];
    return ewLaneRun(mine.l, first === gid);
  }
  function ewLaneRun(l, stop) {
    const b = state.ewBatch, i = Math.min(l.ids.filter(id => b.done.includes(id)).length + 1, l.ids.length);
    return `<span class="ew-bulk-run"><span class="spin"></span><span>Updating ${i} of ${l.ids.length}${b.stopping ? ', stopping after this one' : ''}</span>${stop ? ewStopButton() : ''}</span>`;
  }
  function ewStopButton() {
    const b = state.ewBatch;
    if (!b || b.stopping) return '';
    const several = b.lanes.filter(l => l.now && !l.over).length > 1;
    return `<button class="btn small ghost" data-action="ew-bulk-stop"${several ? ' title="Everything that runs now is finished; nothing after it starts"' : ''}>Stop after ${several ? 'these' : 'this one'}</button>`;
  }
  // Remove uninstalls it (otherRemove): only an add-on the backend marked `unused: true`, with its
  // Supervisor slug. The same rule as elsewhere_apply.remove_refusal (CONTRACT.md "Remove").
  function ewRemovable(it) { return it.source === 'ha' && it.status === 'ok' && it.kind === 'addon' && it.unused === true && /^[A-Za-z0-9_.-]{1,80}$/.test(it.addon_slug || ''); }
  function ewUnused(it) { return it.source === 'ha' && it.status === 'ok' && (it.unused === true || /nothing uses it yet/i.test(it.used_by || '')); }
  function ewDigest(it) { return /^sha256:/.test(String(it.installed || '')) || /^sha256:/.test(String(it.latest || '')); }
  function ewName(it) { return it.source === 'podman' ? String(it.name).replace(/^docker\.io\/(library\/)?/, '') : String(it.name || ''); }
  function ewPointer() {
    const n = ewStale();
    return n ? ` · <button class="ew-link" data-action="scroll-elsewhere" title="${n} thing${n === 1 ? '' : 's'} outside dnf and Flatpak with a newer version. Scroll to Other software.">${n} more in Other software ↓</button>` : '';
  }
  // "1.4.0 → 1.34.0" with the bumped tail (from the first differing component) emphasised
  function ewVersion(it) {
    if (it.status === 'updated' && it.pulled) return `<span class="bump patch">${esc(String(it.latest || '').replace(/^sha256:/, ''))}</span> pulled`;
    if (it.status === 'updated' && ewMachine(it) && !it.installed) return esc(it.summary || 'updated');
    if (it.status === 'updated') return `now <span class="bump patch">${esc(String(it.installed || it.latest || '').replace(/^sha256:/, ''))}</span>`;
    const asof = ewMachine(it) && it.as_of ? `<span class="ew-asof" title="This machine did not answer at the last check; this is what it had then.">as of ${esc(ewWhen(it.as_of))}</span>` : '';
    if (ewMachine(it) && it.status === 'ok' && !it.latest) return esc(it.summary || '') + asof;
    if (ewMachine(it) && it.status === 'ok' && !it.installed) return `<span class="bump ${esc(it.severity)}">${esc(it.latest)}</span>` + asof;
    if (it.status !== 'ok' || !it.latest) return it.installed ? esc(it.installed) : '';
    if (asof) return ewVersion(Object.assign({}, it, { as_of: null })) + asof;
    const a = String(it.installed || ''), b = String(it.latest);
    if (/^sha256:/.test(a) || /^sha256:/.test(b)) return `${esc(a.replace(/^sha256:/, ''))} → <span class="bump ${esc(it.severity)}">${esc(b.replace(/^sha256:/, ''))}</span>`;
    const pa = a.split('.'), pb = b.split('.');
    let i = 0;
    while (i < pb.length - 1 && pa[i] === pb[i]) i++;
    const head = pb.slice(0, i).join('.') + (i ? '.' : '');
    return `${esc(a)} → ${esc(head)}<span class="bump ${esc(it.severity)}">${esc(pb.slice(i).join('.'))}</span>`;
  }
  // one badge family for every source; a digest-only change (podman) is UNKNOWN, labelled NEW BUILD
  function ewBadge(it) {
    if (it.status === 'rebuilt') return '';          // same version, new digest: nothing to do (2026-11-01)
    if (it.status === 'failed') return `<span class="badge critical">CHECK FAILED</span>`;
    if (it.status === 'cant_check') return `<span class="badge grey">${it.restarting ? 'RESTARTING' : it.login ? 'LOG IN THERE' : it.unreachable ? 'UNREACHABLE' : 'CAN’T CHECK'}</span>`;
    if (ewMachine(it) && it.status === 'ok') {     // the colour is the row's risk (machines.py), the word says why
      const cls = { green: 'patch', yellow: 'minor', red: 'major' }[it.risk] || 'minor';
      const text = it.badge === 'restart' ? 'RESTART' : it.badge === 'security' ? 'SECURITY' : it.badge === 'cleanup' ? 'CLEAN UP' : it.badge === 'retired' ? 'RETIRED' : it.count ? 'UPDATES'
        : it.severity in EW_BADGE && it.severity !== 'unknown' ? EW_BADGE[it.severity][1] : it.risk === 'red' ? 'NEEDS A LOOK' : 'NEW VERSION';
      if (it.badge === 'retired' && it.risk === 'green') return `<span class="badge grey" data-risk="green" title="Homebrew no longer offers it">${text}</span>`;
      return `<span class="badge ${cls}" data-risk="${esc(it.risk || '')}" title="${esc({ green: 'Green: routine', yellow: 'Yellow: look before you do it', red: 'Red: needs attention' }[it.risk] || '')}">${text}</span>`;
    }
    const did = it.badge === 'done' ? 'DONE' : 'UPDATED';        // g: packages were removed, nothing was updated
    if (it.status === 'updated' && ewAfterOff(it)) return `<span class="badge minor" title="${did === 'DONE' ? 'Done' : 'Updated'}, but something is off afterwards. See the details.">${did}</span>`;
    if (it.status === 'updated') return `<span class="badge patch">${it.pulled ? 'PULLED' : did}</span>`;
    const cc = ewCore(it) && it.core_check;
    if (cc) {        // HA core (2026-11-10): the step in code (PATCH / MONTHLY), the colour from the check
      const cls = { green: 'patch', yellow: 'minor', red: 'major' }[cc.risk] || 'minor';
      return `<span class="badge ${cls}" title="${esc(cc.step === 'patch' ? 'A patch release in the same month' : 'A monthly release: it can carry breaking changes')}">${cc.step === 'patch' ? 'PATCH' : 'MONTHLY'}</span>`;
    }
    const [sev, text] = EW_BADGE[it.severity] || EW_BADGE.unknown;
    const cls = ewSystem(it) && it.risk === 'yellow' ? 'minor' : sev;      // 2026-12-29: amber whatever the step, the word still says which
    return `<span class="badge ${cls}">${cls === 'grey' && ewDigest(it) ? 'NEW BUILD' : text}</span>`;
  }
  // the one muted line a row may carry under its name: what matters BEFORE pressing its button
  function ewHint(it) {
    if (it.status === 'failed') return ['bad', it.hint || 'The check failed.'];
    if (it.status === 'cant_check') return ['', it.hint || 'Rivet cannot check this one.'];
    if (it.restart_pending && !state.ewRuns[it.id]) return ['warn', 'Downloaded; Home Assistant needs a restart to load it.'];
    // 2026-12-13: waiting on the user in Home Assistant (HACS's one-time warning): amber, no Fix it
    if (ewNeedsYou(it) && !state.ewRuns[it.id]) return ['warn', ewNote(it, it.last_run.note || 'Home Assistant is waiting for you.')];
    if (ewMachine(it) && /^(fixed|fix_failed)$/.test((it.last_run || {}).result || '') && !state.ewRuns[it.id]) return [it.last_run.result === 'fixed' ? '' : 'warn', it.last_run.note || ''];
    if (ewLocal(it) && ewRunFailed(it) && !state.ewRuns[it.id]) return ['bad', it.last_run.note || 'The last run of your script failed.'];
    if (ewLocal(it) && it.local && it.local.says) return ['', it.local.says];
    if (ewFixable(it) && !ewMachine(it) && !state.ewRuns[it.id]) return ['bad', (it.last_run.note || 'The last update failed.').replace(/^(Not fixed: )?/, it.last_run.result === 'fix_failed' ? 'Not fixed: ' : '')];
    // another machine (2026-12-27 b): updated but something is off afterwards; a failed run (no Fix it); on hold
    if (it.status === 'updated' && ewAfterOff(it)) return ['warn', (it.badge !== 'done' ? 'Updated, but ' : it.summary === 'nothing removed' ? 'Not removed, and ' : 'Removed, but ') + ((it.after_check.problems || [])[0] || 'something is off afterwards') + '.'];
    if (it.status === 'updated' && ewFixable(it)) return ['warn', String(((it.after_check || {}).notes || [])[0] || 'Fix it has something to put right').replace(/ \(brew [^)]*\)$/, '') + '.'];
    if (ewMachine(it) && ewRunFailed(it) && !state.ewRuns[it.id]) return ['bad', ewNote(it, it.last_run.note || 'The last update failed.')];
    if (it.status === 'updated' || it.status === 'rebuilt') return null;
    if (ewHeld(it)) return ['warn', ewHeld(it)];
    // 2026-12-27 i: what the last update left off stays on the row until a check finds it right
    if (ewMachine(it) && ewOpen(it)) return ['warn', `Since the last update: ${ewOpen(it)}. ${it.reason || ''}`.trim()];
    if (ewMachine(it)) return it.reason ? [it.risk === 'red' ? 'bad' : '', it.reason] : null;
    // HA core (2026-11-10): the release-notes verdict, red when it touches something in use
    if (ewCore(it) && it.core_check && it.action === 'ha_install') {
      const cc = it.core_check;
      return [cc.risk === 'red' ? 'bad' : cc.status === 'checked' || cc.status === 'no_breaking' ? '' : 'warn', cc.line, !!cc.ai];
    }
    if (ewSystem(it)) return it.reason ? ['', it.reason] : null;
    if (it.source === 'ha' && /^(core|os|supervisor)$/.test(it.kind || '')) return ['', 'Open only: Home Assistant cannot install this one by itself here.'];
    if (it.pulled) return ['', it.hint || 'Pulled. Restart it to use the new image.'];
    if (it.warning && state.ewConfirm !== it.id) return ['warn', it.warning];
    if (ewUnused(it)) return ['', 'Nothing uses it; consider removing.'];
    return null;
  }
  const AI_TITLE = 'Written by the optional helper. It may be wrong.';
  const aiTag = (it, field) => (it.ai || []).includes(field) ? ` <span class="ai-tag" title="${AI_TITLE}">Suggested</span>` : '';
  // the exact thing a button will do, as the confirm panel and the details show it
  // (another machine by its name, like every other word; `alias`: as ssh knows it, for the tooltips)
  function ewDoes(it, alias) {
    if (it.action === 'ha_install' && ewCore(it)) return `Home Assistant: check_config, then update.install ${it.entity_id || ''} ${it.latest || ''}${it.backup ? ' (backup first)' : ' (no backup: this Home Assistant cannot take one with the update)'}, then wait while it restarts (up to 30 min)`;
    if (ewSystem(it)) return `Home Assistant: ${it.kind === 'os' ? 'check_config, then ' : ''}update.install ${it.entity_id || ''} ${it.latest || ''}${it.backup ? ' (backup first)' : ''}, then wait until it is back on ${it.latest || 'the new version'}`;
    if (it.action === 'ha_install') return `Home Assistant: update.install ${it.entity_id || ''} ${it.latest || ''}${it.backup ? ' (backup first)' : ''}${ewIntegration(it) ? ', then one Home Assistant restart to load it' : ''}`;
    // another machine: the exact remote commands, as rivet-apply rebuilds them (machines_apply.plan)
    if (ewMachine(it) && /^(update|turn_on|restart_update)$/.test(it.action || '')) return (it.does || []).map(c => `${(!alias && it.machine_label) || it.host || 'ssh'} $ ${c}`).join('\n');
    if (ewLocal(it)) return (it.local || {}).script ? '$ ' + it.local.script : '';
    return it.command ? '$ ' + it.command : '';
  }
  function ewButton(it) {
    const why = ewBusy() ? ' disabled title="Another update is running"' : '';
    switch (it.action) {
      case 'update': if (ewHeld(it)) return `<span class="ew-manual" title="${esc(ewHeld(it))}">On hold</span>`;
        return `<button class="btn small primary ew-do" data-action="ew-update" data-id="${esc(it.id)}"${why || ` title="${esc(ewPasswordTitle(it) + ewDoes(it, true))}"`}>${esc(it.button || 'Update')}</button>`;
      // 2026-12-27 f: a setting on another machine (a Mac's Tailscale updates itself): one click, no checkbox, never in a batch
      case 'turn_on': if (ewHeld(it)) return `<span class="ew-manual" title="${esc(ewHeld(it))}">On hold</span>`;
        return `<button class="btn small primary ew-do ew-turn-on" data-action="ew-update" data-id="${esc(it.id)}"${why || ` title="${esc(ewDoes(it, true))}"`}>${esc(it.button || 'Turn on')}</button>`;
      // 2026-12-27 k: macOS itself. It restarts that Mac, so it always asks first; no checkbox, never in a batch
      case 'restart_update': if (ewHeld(it)) return `<span class="ew-manual" title="${esc(ewHeld(it))}">On hold</span>`;
        return `<button class="btn small primary ew-do ew-restart-update" data-action="ew-update" data-id="${esc(it.id)}"${why || ` title="Asks first, then for the password of ${esc(it.machine_label || 'that machine')}"`}>${esc(it.button || 'Install and restart')}</button>`;
      case 'ha_install': return `<button class="btn small primary ew-do" data-action="ew-update" data-id="${esc(it.id)}"${why || ` title="${esc(ewDoes(it))}"`}>Install in HA</button>`;
      case 'local': return `<button class="btn small primary ew-do ew-local" data-action="ew-update" data-id="${esc(it.id)}"${why || ` title="${esc(ewDoes(it))}"`}>${esc(it.button || 'Update')}</button>`;
      case 'copy': return it.command ? `<button class="btn small ew-copy" data-action="ew-copy" data-text="${esc(it.command)}" title="Copy: ${esc(it.command)}" aria-label="Copy the command">${svgCopy}Copy</button>` : '';
      case 'open': return it.link ? `<button class="btn small ew-open" data-action="open-url" data-url="${esc(it.link)}" title="${esc(it.link)}">${it.source === 'ha' ? 'Open in HA' : 'Open'} ↗</button>` : '';
      // a container that holds data (2026-11-01): its runbook, never Update; no runbook = plain text
      case 'runbook': return it.runbook ? `<button class="btn small ew-open ew-runbook" data-action="open-url" data-url="${esc(it.runbook)}" title="${esc(it.runbook_title || it.runbook)}">Open runbook ↗</button>` : '';
      default: if (!it.manual && ewRemovables(it).length) return ewPkgRemoveButton(it);       // g: all this row offers
        return (ewMachine(it) || (it.source === 'podman' && it.stateful)) && it.status === 'ok' && it.manual ? `<span class="ew-manual" title="${esc(it.manual)}">${esc(it.manual)}</span>` : '';
    }
  }
  // the add-on's own page in Home Assistant (Remove's fallback, and the link for older rows)
  function ewRemoveLink(it) {
    if (it.addon_link) return it.addon_link;
    try { return new URL(it.link).origin + '/config/apps'; } catch (e) { return null; }
  }
  // Remove for an add-on nothing uses (2026-11-01: uninstalls it after a confirmation). A row
  // that only says "nothing uses it yet" (no `unused: true`, from before 2026-10-31 c, or an
  // integration) keeps a link to do it in Home Assistant.
  function ewSecondary(it) {
    const busy = ewBusy() ? ' disabled title="Another update is running"' : '';
    let extra = '';
    if (ewFixable(it) && !state.ewRuns[it.id] && ewFixNeedsClaude(it)) extra += noClaudeNote('small');
    else if (ewFixable(it) && !state.ewRuns[it.id]) extra += `<button class="btn small ew-fix" data-action="ew-fix" data-id="${esc(it.id)}"${busy || ` title="${esc(ewFixTitle(it))}"`}>Fix it</button>`;
    if (ewNeedsYou(it) && it.last_run.link && !state.ewRuns[it.id]) extra += `<button class="btn small ew-open" data-action="open-url" data-url="${esc(it.last_run.link)}" title="${esc(it.last_run.link)}">Open HACS ↗</button>`;
    if (it.restart_pending && it.source === 'ha' && !state.ewRuns[it.id]) extra += `<button class="btn small ew-restart" data-action="ew-restart-ask" data-id="${esc(it.id)}"${busy || ' title="Restart Home Assistant so it loads the downloaded version (asks first)"'}>Restart HA</button>`;
    return extra + ewSecondaryRemove(it);
  }
  // one package: its Remove; several: the details, where each has its own
  function ewPkgRemoveButton(it, p, cls) {
    const all = ewRemovables(it), one = p || (all.length === 1 ? all[0] : null);
    if (!one) return `<button class="btn small ew-pkg-remove" data-action="ew-expand" data-id="${esc(it.id)}" title="Homebrew no longer offers ${esc(all.map(x => x.name).join(', '))}">Remove…</button>`;
    return `<button class="btn small ew-pkg-remove${cls || ''}" data-action="ew-remove" data-id="${esc(it.id)}" data-pkg="${esc(ewPkgKey(one))}"${ewBusy() ? ' disabled title="Another update is running"' : ` title="Remove ${esc(one.name)} from ${esc(it.machine_label || 'that machine')} (asks first)"`}>Remove${p ? '' : ' ' + esc(one.name)}</button>`;
  }
  function ewSecondaryRemove(it) {
    if (ewMachine(it)) return (it.action || it.manual) && ewRemovables(it).length ? ewPkgRemoveButton(it) : '';
    if (ewRemovable(it)) {
      const why = ewBusy() ? ' disabled title="Another update is running"' : ` title="Uninstall ${esc(it.name)} from Home Assistant (asks first)"`;
      return `<button class="btn small ghost ew-remove" data-action="ew-remove" data-id="${esc(it.id)}"${why}>Remove</button>`;
    }
    if (!ewUnused(it)) return '';
    const url = ewRemoveLink(it);
    return url ? `<button class="btn small ghost ew-remove" data-action="open-url" data-url="${esc(url)}" title="Opens ${esc(it.name)} in Home Assistant, where you can uninstall it.">Remove in HA ↗</button>` : '';
  }
  // the Remove confirmation, in the style of "Update the safe ones"
  function renderEwRemoveConfirm() {
    const it = ewItems().find(i => i.id === state.ewRemoveAsk);
    if (!it) return '';
    if (ewMachine(it)) return renderEwPkgRemoveConfirm(it);
    const m = /\((0 [^)]*entities)\)/.exec(it.used_by || '');
    return `<div class="backdrop" data-action="ew-remove-cancel"><div class="modal small ew-remove-modal" role="dialog" aria-label="Remove ${esc(it.name)}" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><span class="t">Remove ${esc(it.name)}?</span>
        <button class="btn icon" data-action="ew-remove-cancel" aria-label="Close">${svgX}</button></div>
      <div class="modal-b"><p class="confirm-text"><b>Nothing in Home Assistant uses it</b>${m ? ` (${esc(m[1])})` : ''}. Rivet counts that again right before it removes anything, and stops if it changed.</p>
        <p class="confirm-text">Home Assistant uninstalls the add-on and deletes the data it keeps. Integrations that depended on it are not touched: they stay configured and will report that they cannot connect.</p>
        <div class="cmd mono">Home Assistant: supervisor/api POST /addons/${esc(it.addon_slug)}/uninstall</div>
        <div class="confirm-actions"><button class="btn" data-action="ew-remove-cancel">Cancel</button>
          <button class="btn danger" data-action="ew-remove-go" data-id="${esc(it.id)}">Remove</button></div></div>
    </div></div>`;
  }
  function renderEwPkgRemoveConfirm(it) {
    const p = ewRemovables(it).find(x => ewPkgKey(x) === state.ewRemovePkg);
    if (!p) return '';
    const where = it.machine_label || it.host || 'that machine';
    return `<div class="backdrop" data-action="ew-remove-cancel"><div class="modal small ew-remove-modal" role="dialog" aria-label="Remove ${esc(p.name)}" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><span class="t">Remove ${esc(p.name)} from ${esc(where)}?</span>
        <button class="btn icon" data-action="ew-remove-cancel" aria-label="Close">${svgX}</button></div>
      <div class="modal-b"><p class="confirm-text"><b>Homebrew no longer offers it:</b> ${esc(p.disabled)}. It gets no more updates.</p>
        <p class="confirm-text"><b>It cannot be installed again from Homebrew.</b> Keep it if you still use it.</p>
        <div class="cmd mono" title="${esc(`${it.host || 'ssh'} $ ${p.remove}`)}">${esc(where)} $ ${esc(p.remove)}</div>
        <div class="confirm-actions"><button class="btn" data-action="ew-remove-cancel">Cancel</button>
          <button class="btn danger" data-action="ew-remove-go" data-id="${esc(it.id)}">Remove</button></div></div>
    </div></div>`;
  }
  function renderEwRun(it, r) {
    const lines = r.lines.slice(-8);
    if (r.phase === 'running') {
      return `<div class="ew-run running" data-id="${esc(it.id)}"><div class="st"><span class="spin"></span>${esc(r.msg || 'Working…')}${r.pct && r.pct < 100 && !/%/.test(r.msg || '') ? ` <b>${r.pct}%</b>` : ''}</div>
        ${lines.length ? `<pre class="ew-log mono">${lines.map(esc).join('\n')}</pre>` : ''}</div>`;
    }
    if (r.ok && it.restart_pending && state.ewHaRestart) {     // installed, now Home Assistant restarts to load it
      return `<div class="ew-run running" data-id="${esc(it.id)}"><div class="st"><span class="spin"></span>${esc(r.summary || 'Downloaded.')} ${esc(state.ewHaRestart.msg || 'Restarting Home Assistant…')}</div></div>`;
    }
    const restart = r.restart ? `<button class="btn small ew-copy" data-action="ew-copy" data-text="${esc(r.restart)}" title="Copy: ${esc(r.restart)}">${svgCopy}Copy restart</button>` : '';
    const ha = r.kind === 'remove' && !r.ok && (r.link || ewRemoveLink(it));
    const fallback = ha ? `<button class="btn small ew-open" data-action="open-url" data-url="${esc(ha)}" title="${esc(ha)}">Open in Home Assistant ↗</button>` : '';
    // waiting on the user (in HA, or at another machine; an update that left something off): amber, no Fix it
    const needs = r.result === 'needs_you' || (ewMachine(it) && r.result === 'not_fixed') || r.result === 'partial' || (r.ok && ewAfterOff(it));
    const hacs = needs && r.link ? `<button class="btn small ew-open" data-action="open-url" data-url="${esc(r.link)}" title="${esc(r.link)}">Open HACS ↗</button>` : '';
    const fixable = !r.ok && !needs && r.result !== 'refused' && r.result !== 'skipped' && r.kind !== 'remove' && !ewMachine(it) && !ewLocal(it) || ewMachine(it) && ewFixable(it) && r.result !== 'refused' && !(r.password && (r.kind === 'remove' || !ewPassword(it)));
    const fix = fixable && ewFixNeedsClaude(it) ? noClaudeNote('small') : fixable ? `<button class="btn small ew-fix" data-action="ew-fix" data-id="${esc(it.id)}"${ewBusy() ? ' disabled title="Another update is running"' : ` title="${esc(ewFixTitle(it))}"`}>${r.kind === 'fix' ? 'Try again' : 'Fix it'}</button>` : '';
    // 2026-12-27 h: it stopped on that machine's password; when the row's own Update does not ask for it, this does (a Remove always: g)
    const pw = r.password && (r.kind === 'remove' || !ewPassword(it)) ? `<button class="btn small primary ew-password" data-action="ew-password" data-id="${esc(it.id)}"${ewBusy() ? ' disabled title="Another update is running"' : ''}>${r.kind === 'remove' ? 'Remove' : r.kind === 'fix' ? 'Fix it' : esc(it.button || 'Update')} with the password of ${esc(it.machine_label || 'that machine')}</button>` : '';
    const away = r.result === 'restarting';       // k: that Mac restarts now; the next check says how it went
    const skipped = away || r.result === 'skipped';       // nothing ran (HA went away mid-bulk): neutral, not red
    return `<div class="ew-run ${skipped ? 'skipped' : needs ? 'needs' : r.ok ? 'ok' : 'fail'}${r.kind === 'fix' ? ' fix' : ''}" data-id="${esc(it.id)}"><div class="st">${away ? '↻' : skipped ? '–' : needs ? '⚠' : r.ok ? '✓' : '✕'} ${esc(r.summary || (r.ok ? 'Done.' : 'It did not work.'))}${restart}${fallback}${hacs}${pw}${fix}
        <button class="btn small ghost" data-action="ew-dismiss" data-id="${esc(it.id)}">Dismiss</button></div>
      ${!r.ok && !needs && lines.length ? `<pre class="ew-log mono">${lines.map(esc).join('\n')}</pre>` : ''}</div>`;
  }
  // "Restart Home Assistant?" in the row (the Restart HA button of a downloaded integration)
  function renderEwRestartConfirm(it) {
    return `<div class="ew-confirm ew-restart-confirm" data-id="${esc(it.id)}">
      <p><b>Restart Home Assistant now?</b> It loads ${esc(it.name)} ${esc(it.installed || '')}. About a minute; automations pause while it restarts. Rivet checks the configuration first and does not restart if it is broken.</p>
      <div class="cmd mono">Home Assistant: homeassistant.restart</div>
      <div class="btns"><button class="btn small" data-action="ew-cancel">Cancel</button><button class="btn small primary" data-action="ew-restart-go" data-id="${esc(it.id)}">Restart</button></div>
    </div>`;
  }
  // HA core (2026-11-10): what the release check found, what happens, and the exact calls. For
  // the row's own button only: a tick for Update now asks nothing.
  function renderEwCoreConfirm(it) {
    const cc = it.core_check || {};
    const touches = (cc.touches || []).slice(0, 4);
    const verdict = cc.line ? `<p class="${cc.risk === 'red' ? 'bad' : cc.status === 'checked' || cc.status === 'no_breaking' ? '' : 'warn'}">${cc.ai ? `<span class="ai-tag lead" title="${AI_TITLE}">Suggested</span>` : ''}${esc(cc.line)}</p>` : '';
    return `<div class="ew-confirm ew-core-confirm" data-id="${esc(it.id)}">
      <p><b>Install Home Assistant ${esc(it.latest || '')}?</b> ${cc.step === 'patch' ? 'A patch release.' : 'A monthly release (' + esc(it.installed || '') + ' → ' + esc(it.latest || '') + ').'}
        Home Assistant restarts: automations pause for a few minutes. Rivet checks the configuration first and stops if it is broken${it.backup ? ', and Home Assistant takes a backup before it installs' : '; this Home Assistant cannot take a backup with the update, so there is none'}.</p>
      ${verdict}
      ${touches.length ? `<ul class="ew-core-touches">${touches.map(t => `<li><b>${esc(t.integration)}</b>: ${esc(t.what_changes)}. <span class="todo">${esc(t.what_to_do)}</span></li>`).join('')}</ul>` : ''}
      <div class="cmd mono">${esc(ewDoes(it))}</div>
      <div class="btns">${cc.notes_url || it.link ? `<button class="btn small ew-open" data-action="open-url" data-url="${esc(cc.notes_url || it.link)}">Release notes ↗</button>` : ''}<button class="btn small" data-action="ew-cancel">Cancel</button><button class="btn small ${cc.risk === 'red' ? 'danger' : 'primary'}" data-action="ew-go" data-id="${esc(it.id)}">Install and restart</button></div>
    </div>`;
  }
  // Another machine (2026-12-27 b): what runs where, why the row asks, and the exact remote commands.
  function renderEwMachineConfirm(it) {
    const where = it.machine_label || it.host || 'the other machine', thing = (it.id || '').split(':')[2];
    const extra = thing === 'apt' ? `Runs as root on ${where}${ewPassword(it) ? '' : ', and only if it lets its user do that without a password'}. Rivet never restarts ${where}; afterwards it checks for half-installed packages and newly failed services.`
      : /^su-/.test(thing) ? `Exactly this one update from Apple, nothing else. It does not restart ${where}.`
      : `${it.count ? `Exactly these ${it.count - (it.stuck_count || 0)} packages, nothing else. ` : ''}${ewLeftovers(it).length ? `Removes what nothing on ${where} uses: ${ewLeftovers(it).map(p => p.name).join(', ')}. ` : ''}Afterwards Rivet checks that the services Homebrew runs are still up and that nothing has broken links; it says what it finds and repairs nothing.`;
    return `<div class="ew-confirm ew-machine-confirm" data-id="${esc(it.id)}">
      <p><b>${esc(it.button || 'Update')} ${esc(it.name)} on ${esc(where)}?</b> ${esc(it.summary || (it.installed && it.latest ? it.installed + ' → ' + it.latest : ''))}, over ssh.</p>
      ${it.detail || it.reason ? `<p class="${it.risk === 'red' ? 'bad' : 'warn'}">${esc(it.detail || it.reason)}</p>` : ''}
      <p>${esc(extra)}</p>
      ${ewPassword(it) ? `<p>Rivet then asks for the password of ${esc(where)}.</p>` : ''}
      <div class="cmd mono" title="${esc(ewDoes(it, true))}">${esc(ewDoes(it))}</div>
      <div class="btns"><button class="btn small" data-action="ew-cancel">Cancel</button><button class="btn small primary" data-action="ew-go" data-id="${esc(it.id)}">${esc(it.button || 'Update')}</button></div>
    </div>`;
  }
  // macOS itself on another Mac (2026-12-27 k): the one confirmation says what the restart costs
  function renderEwRestartUpdateConfirm(it) {
    const where = it.machine_label || it.host || 'the other machine';
    return `<div class="ew-confirm ew-machine-confirm ew-restart-update-confirm" data-id="${esc(it.id)}">
      <p><b>Install ${esc(it.name)} ${esc(it.latest || '')} on ${esc(where)} and restart it?</b></p>
      <p class="warn">Save your work there first. ${esc(where)} restarts by itself when the update is ready, and closes what is open.</p>
      <p>Getting it ready takes half an hour or more${it.size_bytes ? ` (${fmtBytes(it.size_bytes)})` : ''}; ${esc(where)} stays usable. Then it is away for about 10 minutes. Leave it plugged in and awake: lid open, or closed with a display attached.</p>
      <p>It may then wait at its login screen. Until you log in there, what runs under your login stays off, and Rivet may not reach it.</p>
      <div class="cmd mono" title="${esc(ewDoes(it, true))}">${esc(ewDoes(it))}</div>
      <div class="btns"><button class="btn small" data-action="ew-cancel">Cancel</button>
        <button class="btn small primary" data-action="ew-go" data-id="${esc(it.id)}"${ewPassword(it) ? ` title="Asks for the password of ${esc(where)}, in a box. Used for this one run, not saved."` : ''}>${ewPassword(it) ? svgKey : ''}${esc(it.button || 'Install and restart')}${ewPassword(it) ? '…' : ''}</button></div>
    </div>`;
  }
  function renderEwConfirm(it) {
    if (ewCore(it)) return renderEwCoreConfirm(it);
    if (it.action === 'restart_update') return renderEwRestartUpdateConfirm(it);
    if (ewMachine(it)) return renderEwMachineConfirm(it);
    const ha = it.action === 'ha_install';
    return `<div class="ew-confirm" data-id="${esc(it.id)}">
      <p><b>Major update, ${esc(it.installed || '')} → ${esc(it.latest || '')}.</b> ${ha ? 'Home Assistant installs it on the HA VM; a major version can change how it behaves.' : 'A major version can change how it behaves.'}</p>
      ${it.warning ? `<p class="warn">${esc(it.warning)}</p>` : ''}
      <div class="cmd mono">${esc(ewDoes(it))}</div>
      <div class="btns"><button class="btn small" data-action="ew-cancel">Cancel</button><button class="btn small primary" data-action="ew-go" data-id="${esc(it.id)}">${ha ? 'Install anyway' : 'Update anyway'}</button></div>
    </div>`;
  }
  // One line per row: [source tag, This PC only] name, version, at most one muted hint, badge,
  // [Remove?], the action button, chevron. Everything else is in the details (the chevron).
  // `ticks`: the card has tickable rows, so every row gets the checkbox column (an empty slot when
  // the row cannot be ticked) and the names line up; the result screen's copy passes false
  function renderEwRow(it, grp, ticks) {
    const open = state.ewOpen.has(it.id);
    const run = state.ewRuns[it.id];
    const hint = open ? null : ewHint(it);        // open: the details say it in full
    const queued = ewWaitText(it.id);
    const cb = ticks ? ewCheckbox(it) : '';
    let html = `<div class="row ew-row ${open ? 'open' : ''}" data-action="ew-expand" data-id="${esc(it.id)}" data-status="${esc(it.status)}" data-severity="${esc(it.severity)}" data-act="${esc(it.action || '')}" data-safe="${ewSafe(it) ? 1 : 0}" role="button" aria-expanded="${open}">
      ${cb}${grp === 'pc' ? `<span class="src mono">${esc(EW_SRC[it.source] || it.source)}</span>` : ''}
      <div class="body"><div class="hd"><span class="name" title="${esc(it.name)}">${esc(ewName(it))}</span><span class="ver">${ewVersion(it)}</span></div>
        ${hint ? `<div class="ew-hint ${hint[0]}" title="${esc(hint[1])}">${hint[0] === 'warn' ? '<span class="ic" aria-hidden="true">⚠</span>' : ''}${hint[2] ? `<span class="ai-tag lead" title="${AI_TITLE}">Suggested</span>` : ''}${esc(hint[1])}</div>` : ''}</div>
      ${ewBadge(it)}${ewSecondary(it)}<span class="ew-btn">${ewButton(it)}</span>${svgChev}</div>`;
    if (state.ewConfirm === it.id) html += renderEwConfirm(it);
    if (state.ewRestartAsk === it.id) html += renderEwRestartConfirm(it);
    if (run) html += renderEwRun(it, run);
    else if (queued) html += `<div class="ew-run queued" data-id="${esc(it.id)}"><div class="st">${esc(queued)}</div></div>`;
    if (open) html += renderEwDetails(it);
    return html;
  }
  // the release check of a pending HA core update, in the details (2026-11-10)
  function ewCoreDetails(it, cc) {
    const tag = cc.ai ? `<span class="ai-tag lead" title="${AI_TITLE}">Suggested</span>` : '';
    let h = `<div class="ew-core"><p class="ew-core-line ${cc.risk === 'red' ? 'bad' : ''}">${tag}${esc(cc.line || '')}</p>`;
    const touches = cc.touches || [];
    if (touches.length) h += `<ul class="ew-core-touches">${touches.map(t => `<li><b>${esc(t.integration)}</b> <span class="small">(${esc(t.release)}${t.by === 'notes' ? ', named in the notes' : ''})</span>: ${esc(t.what_changes)}. <span class="todo">${esc(t.what_to_do)}</span></li>`).join('')}</ul>`;
    const facts = [];
    if (cc.breaking != null) facts.push(`${cc.breaking} breaking change${cc.breaking === 1 ? '' : 's'} in the notes${touches.length && cc.breaking ? `, ${Math.max(0, cc.untouched != null ? cc.untouched : cc.breaking - touches.length)} touch nothing you use` : ''}`);
    if (cc.in_use != null) facts.push(`checked against ${cc.in_use} integrations this Home Assistant uses`);
    if (cc.partial) facts.push(`a long skip: Rivet read the newest ${(cc.releases || []).filter(r => !/\.\d+\.\d+$/.test(r.version)).length} of ${cc.months_total || '?'} monthly releases`);
    if (cc.reason) facts.push(cc.reason);
    if (facts.length) h += `<p class="small">${esc(facts.join('; '))}.</p>`;
    const rels = (cc.releases || []).filter(r => r.url);
    if (rels.length) h += `<p class="small ew-core-rels">Read: ${rels.map(r => `<a href="#" data-action="open-url" data-url="${esc(r.url)}">${esc(r.version)}</a> (${r.breaking} breaking)`).join(' · ')}</p>`;
    h += `<p class="small">${cc.step === 'patch' ? 'A patch release in the same month' : 'A monthly release'}: Rivet rates it ${cc.step === 'patch' ? 'green at best' : 'yellow at least'}; a breaking change in an integration you use makes it red. ${cc.status === 'checked' ? 'Claude may only raise the colour, never lower it.' : ''}</p></div>`;
    return h;
  }
  // a machine row's details: why this colour, how fresh, and for Homebrew / apt the packages behind it
  function ewMachineDetails(it) {
    // 2026-12-27 r: the row shows one short sentence (`reason`); everything the collector knows is `detail`, here
    let h = `<div class="ew-mach">${it.detail || it.reason ? `<p class="${it.risk === 'red' ? 'bad' : ''}"><span class="lbl">Why</span>${esc(it.detail || it.reason)}</p>` : ''}`;
    // a problem comes first, so the row's one button is Fix it: the row's own verb is still here
    if (mgKind(it, true) === 'fix' && it.action && !ewHeld(it)) h += `<p><button class="btn small mg-anyway" data-action="ew-update" data-id="${esc(it.id)}"${ewBusy() || mgWorking(it) ? ' disabled title="Another update is running"' : ''}>${esc(mgVerb(it))} anyway</button></p>`;
    if (it.as_of) h += `<p class="small">${esc(it.machine_label || 'This machine')} did not answer at the last check. This is what it had at ${esc(ewWhen(it.as_of))}.</p>`;
    const ms = Array.isArray(it.members) ? it.members : [];
    const rm = ewRemovables(it);      // one: the row itself has its Remove, so the list has no second one
    if (ms.length) {
      // 2026-12-27 e: a member Rivet could not update at this version says why, in place of its tags
      // g: "needs you" only where being there helps (a password, a macOS permission); a dropped package says so
      const tag = (p) => p.leftover ? 'leftover, ' + (p.stuck ? p.stuck : 'nothing uses it') : p.disabled ? 'Homebrew no longer offers this'
        : p.stuck ? (/password|not permitted/i.test(p.stuck) || /:apt$/.test(it.id) ? 'needs you: ' : 'not updated: ') + p.stuck : [p.password ? 'asks for the password' : '', p.security ? 'security' : '', p.core ? 'restart' : '', p.cask ? 'app' : '', p.leaf && !p.cask ? 'you installed it' : ''].filter(Boolean).join(' · ');
      h += `<div class="ew-members" role="list">${ms.map(p => `<div class="ew-mem${p.leftover || p.disabled ? ' dead' : p.stuck ? ' stuck' : p.leaf || p.security ? ' lead' : ''}" role="listitem"${p.stuck || p.disabled ? ` title="${esc(p.stuck || p.disabled)}"` : ''}><span class="n">${esc(p.name)}</span><span class="v mono">${esc(p.installed || '?')}${p.latest === p.installed || p.leftover || p.disabled ? '' : ` → <span class="bump ${esc(p.severity || 'unknown')}">${esc(p.latest || '?')}</span>`}</span><span class="t">${esc(tag(p))}</span>${rm.length > 1 && rm.includes(p) ? ewPkgRemoveButton(it, p, ' ghost') : ''}</div>`).join('')}</div>`;
      if (it.count > ms.length) h += `<p class="small">and ${it.count - ms.length} more.</p>`;
    }
    return h + '</div>';
  }
  // what Rivet looked at after it updated another machine (after_check), and what the last run left
  function ewAfterDetails(it) {
    const ac = it.after_check, lr = it.last_run || {};
    let h = '';
    if (lr.note && /^(partial|needs_you|failed|fixed|fix_failed)$/.test(lr.result || '')) h += `<p class="${lr.result === 'failed' ? 'bad' : lr.result === 'fixed' ? '' : 'warn'}">${esc(lr.note)}${/[.…]$/.test(lr.note) ? '' : '.'}</p>`;
    if (!ac) return h ? `<div class="ew-after">${h}</div>` : '';
    const list = (cls, lbl, xs) => (xs || []).length ? `<p class="${cls}"><span class="lbl">${lbl}</span>${esc(xs.join('; '))}.</p>` : '';
    h += list('warn', 'Off afterwards', ac.problems) + list('', 'Checked', ac.checked) + list('', 'Not checked', ac.not_checked) + (ac.notes || []).map(n => `<p>${esc(n)}.</p>`).join('');
    h += list('', 'What the run did', (ac.earlier || []).concat(ac.did || []));
    if (it.can_fix) h += `<p class="small">${esc(it.can_fix === 'steps' ? 'Fix it puts this right from here, then checks again.' : 'Fix it asks Claude to look into it.')}</p>`;
    else if (ac.ok === false && !/^fix/.test(lr.result || '')) h += '<p class="small">Rivet changed nothing else: no rollback, no restart, no repair.</p>';
    return `<div class="ew-after ew-mach">${h}</div>`;
  }
  function renderEwDetails(it) {
    const src = ((elsewhere() || {}).sources || []).find(s => s.id === it.source) || {};
    const used = [it.used_by, it.where ? (it.used_by ? 'in ' : '') + it.where : ''].filter(Boolean).join(' · ');
    // HA / extension lines say where the thing runs; an AI line says what it is usually for
    const lbl = (it.ai || []).includes('used_by') ? 'Used for' : (!it.used_by || /^(ha|gnome-ext)$/.test(it.source)) ? 'Where' : 'Used by';
    let about = '';
    const lane = ewWaitText(it.id) ? ewLaneOf(it.id) : null;
    if (lane && lane.waits) about += `<p class="ew-waits">${esc(lane.waits)}</p>`;
    if (it.what) about += `<p class="ew-what">${esc(it.what)}${aiTag(it, 'what')}</p>`;
    if (used) about += `<p class="ew-used"><span class="lbl">${lbl}</span>${esc(used)}${aiTag(it, 'used_by')}</p>`;
    if (it.warning && it.status === 'ok') about += `<p class="ew-warn">${esc(it.warning)}</p>`;
    if (ewRemovable(it)) about += `<p class="small">Nothing in Home Assistant uses it, so it may be safe to remove. Remove uninstalls it from Home Assistant after you confirm.</p>`;
    else if (ewUnused(it)) about += `<p class="small">Nothing in Home Assistant uses it, so it may be safe to remove. Remove in HA opens its page in Home Assistant.</p>`;
    if ((it.status === 'failed' || it.status === 'cant_check' || it.pulled) && it.hint) about += `<p>${esc(it.hint)}</p>`;
    if (ewMachine(it) && it.status === 'failed' && it.ssh_said) about += `<p class="small ew-ssh-said">ssh said: ${esc(it.ssh_said)}</p>`;
    if (it.status === 'rebuilt') about += `<p class="small ew-rebuilt">${esc(it.hint || 'Image rebuilt upstream (same version).')}</p>`;
    if (it.source === 'podman' && it.newest_tag && it.newest_tag !== it.latest && it.status === 'ok') about += `<p class="small">Newest tag in the repo: ${esc(it.newest_tag)}.</p>`;
    if (ewSystem(it) && it.reason && it.status === 'ok') about += `<p>${esc(it.reason)}</p>`;
    if (ewCore(it) && it.core_check && it.status === 'ok') about += ewCoreDetails(it, it.core_check);
    if (ewMachine(it) && it.status === 'ok') about += ewMachineDetails(it);
    if (ewMachine(it)) about += ewAfterDetails(it);
    if (!about) about = `<p>${esc(it.hint || 'Nothing more is known about it.')}</p>`;
    if ((it.ai || []).length) about += '<p class="small">Lines tagged Suggested were written by the optional helper, because nothing else on this box knew. They may be wrong.</p>';
    const all = (elsewhere() || {}).checked_at;     // the machines are read together; a kept row's own time is older
    const facts = [...(ewMachine(it) && src.status === 'ok' && src.checked && all ? [`${src.checked} machine${src.checked === 1 ? '' : 's'} checked ${hhmm(all)}`]
      : [`${esc(src.title || it.source)}: ${esc(src.status || '?')}${src.checked != null ? `, ${src.checked} checked` : ''}`, it.checked_at ? `checked ${hhmm(it.checked_at)}` : '']), it.kind ? `kind: ${esc(it.kind)}` : ''].filter(Boolean);
    const todo = it.status === 'rebuilt' ? 'Nothing to do: the version did not change.'
      : ewMachine(it) && it.status === 'ok' ? (it.self_handled ? 'Nothing to do: this machine installs it by itself.' : it.manual ? it.manual + (/^Needs you/.test(it.manual) ? '. Rivet does not do this from here.' : '.')
        : ewHeld(it) ? ewHeld(it) + '.'
        : !it.action && ewRemovables(it).length ? 'Homebrew no longer offers it, so there is nothing to update. Remove it if you do not need it, or leave it: it keeps working.'
        : it.action === 'restart_update' ? `${it.button || 'Install and restart'} asks first, then for the password of ${it.machine_label || 'that machine'}, and runs this there over ssh. ${it.machine_label || 'That machine'} restarts; the next checks say how it went:`
        : it.action === 'turn_on' ? `${it.button || 'The button'} changes this one setting on ${it.machine_label || 'that machine'} over ssh, then reads it back:`
        : it.action === 'update' ? `${it.button || 'Update'} ${ewPassword(it) ? `asks for the password of ${it.machine_label || 'that machine'}, then ` : ''}runs this on ${it.machine_label || 'that machine'} over ssh, shows the output here, then reads the machine again and checks that things still work:`
        : it.command ? 'Rivet only reads this machine: updating it from here is switched off ("apply": true in its machines.json entry turns it on). To do it yourself, run this in a terminal:' : 'Nothing Rivet can do from here.')
      : it.source === 'podman' && it.stateful ? (it.runbook ? `It holds data, so Rivet never updates it. Upgrade it by hand following the runbook (${it.runbook_title || 'see the link'}).` : 'It holds data, so Rivet never updates it. Upgrade it by hand (back up its data first).')
      : ewLocal(it) ? `Rivet has no way of its own to install this. ${it.button || 'The button'} runs your script (local-actions.json) as you, for at most ${(it.local || {}).minutes || 15} minutes, then checks this row again:`
      : it.action === 'update' ? 'Update runs this as you (no root, no prompt) and shows the output here:'
      : it.action === 'ha_install' && ewCore(it) ? 'Install in HA asks first, checks the configuration, asks Home Assistant to install it (update.install), then waits while Home Assistant restarts and checks it came back on the new version. Ticked for Update now it does the same without asking, after everything else:'
      : ewSystem(it) ? `Install in HA asks Home Assistant to install it, waits until ${it.kind === 'os' ? 'the VM has rebooted' : 'it has restarted'}, and checks that it runs the new version:`
      : it.action === 'ha_install' ? 'Install in HA asks Home Assistant to install it (update.install), then waits until it is done:'
      : it.source === 'ha' && /^(core|os|supervisor)$/.test(it.kind || '') ? 'Home Assistant only reports this one here: update it there.'
      : (it.status === 'failed' ? (src.error || it.hint || 'The check failed; the next check tries again.')
        : it.command ? 'Run this yourself in a terminal:' : (it.hint || 'Nothing Rivet can do from here.'));
    return `<div class="expand ew-expand" data-id="${esc(it.id)}">
        <div><h4>WHAT IT IS</h4><div class="why ew-about">${about}</div></div>
        <div><h4>WHAT TO DO</h4><div class="why"><p>${esc(todo)}</p>
          ${ewDoes(it) && !ewHeld(it) ? `<div class="notes"${ewMachine(it) ? ` title="${esc(ewDoes(it, true))}"` : ''}>${esc(ewDoes(it))}</div>` : ''}
          ${it.command && it.action === 'update' ? `<p class="small"><a href="#" data-action="ew-copy" data-text="${esc(it.command)}">Copy the command</a> to run it yourself instead.</p>` : ''}</div>
          <div class="meta">${facts.map(f => `<span>${f}</span>`).join('')}${it.link ? `<a href="${esc(it.link)}" data-action="open-url" data-url="${esc(it.link)}">${esc(/\/config\/updates$/.test(it.link) ? 'open in Home Assistant ↗' : it.source === 'ha' ? 'release notes ↗' : it.source === 'podman' ? (/\/tags|tab=tags|pkgs\/container/.test(it.link) ? 'tags ↗' : 'release notes ↗') : 'project page ↗')}</a>` : ''}</div></div>
      </div>`;
  }
  /* ---- Other machines, redesigned (2026-12-27 r, CONTRACT.md "The redesign of Other machines") ----
     A machine's group is drawn from its rows' data, never from a list of known ids:
     - a row = a risk dot (or a spinner, or a green tick), a name, ONE sentence and ONE button whose label
       is the verb, in one button column. No word tag, no banner, no Dismiss.
     - left of the dot a checkbox for Update now (2026-12-29) where `ewTickable`; everything else on the page's
       machine cards keeps the empty slot, so names line up. No row anywhere is tickable = no column.
     - what wants nothing from the person is not a row: one quiet line per kind at the foot of the card
       ("Looks after itself: ...", "Left alone: ...").
     - a key and "…" on a button = it asks for that machine's password first (in the native box).
     - a result is the row's own sentence in green with a tick; it goes at the next check.
     - the routine question, asked once per machine, is the first row; "What changed" is the per-machine
       record behind a quiet button in the group's header. */
  const svgKey = '<svg class="ic-key" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="7.5" cy="16.5" r="5"/><path d="m11 13 10-10"/><path d="m15.5 8.5 3.5 3.5"/><path d="m19 5 2.5 2.5"/></svg>';
  const svgLoop = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 0 0-14.6-3.5"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.6 3.5"/><path d="M20 20v-4h-4"/></svg>';
  const svgBar = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="8.5"/><path d="M8.5 12h7"/></svg>';
  const svgTick = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
  const MG_VERB = { update: 'Update', turn_on: 'Turn on', restart_update: 'Install and restart' };
  const MG_RISK = { green: 'Green: routine', yellow: 'Yellow: look before you do it', red: 'Red: needs attention' };
  const MG_KIND = { updated: 'Updated', removed: 'Removed', fixed: 'Fixed', checked: 'Checked after', left: 'Left for you' };
  // the start of a sentence, for the middle of one; a name keeps its capital
  const lowerFirst = (s) => { s = String(s || ''); return /^[A-Z][a-z]/.test(s) && !/^(Homebrew|Rivet|Debian|Apple|Xcode|Tailscale|Claude)\b/.test(s) ? s[0].toLowerCase() + s.slice(1) : s; };
  // "today 10:05", "Dec 26 10:05"
  const mgWhen = (iso) => { const d = new Date(iso); return isNaN(d) ? String(iso || '') : (d.toDateString() === new Date().toDateString() ? 'today ' : '') + ewWhen(iso); };
  const noDot = (s) => String(s || '').replace(/[.\s]+$/, '');
  // the run a row shows. The removal of ONE package belongs to that package's own row for as long as it has one
  function mgRun(it) { const r = state.ewRuns[it.id] || null; return r && mgPkgRun(it, r.pkg) ? null : r; }
  function mgPkgRun(it, key) {
    const r = state.ewRuns[it.id];
    return r && r.kind === 'remove' && key && r.pkg === key && ewRemovables(it).some(p => !p.kept && ewPkgKey(p) === key) ? r : null;
  }
  function mgMachineOf(it) { return ewMachines().find(m => m.id === it.machine) || null; }
  // a routine run is on for this machine (machines[].working): its buttons wait
  function mgWorking(it) { const m = mgMachineOf(it); return !!(m && m.working); }
  // the row's button asks for that machine's password first: whatever the action, as the row says it
  function mgAsks(it) { const p = it.password; return !!it.action && !!p && (p === true || (p.names || []).length > 0); }
  function mgVerb(it) { return it.button || MG_VERB[it.action] || 'Update'; }
  function mgHost(it) { return /:_host$/.test(it.id || ''); }
  // packages of this row Homebrew no longer offers and the person has not said "Keep it" about
  function mgRemovables(it) { return ewRemovables(it).filter(p => !p.kept); }
  // the cure of a refused ssh login is a command: the button copies it
  function mgHostCommand(it) { const m = /\b(ssh-copy-id \S+)/.exec(it.hint || ''); return m ? m[1] : ''; }
  // The ONE thing this row's button does, or null when it has none. `still`: as if nothing were running
  // (the button that was pressed stays where it is, disabled, while its run streams).
  function mgKind(it, still) {
    const r = mgRun(it);
    if (r && r.phase === 'running' && !still) return 'run';
    if (r && r.phase === 'done' && r.password && (r.kind === 'remove' || r.kind === 'fix' || !mgAsks(it))) return 'password';
    if (mgHost(it)) return it.status === 'failed' && mgHostCommand(it) ? 'host' : null;
    if (it.as_of || (it.status !== 'ok' && it.status !== 'updated')) return null;
    if (it.source === 'machine' && !!it.can_fix && !(it.action === 'restart_update' || it.restarting || it.login)) return 'fix';
    if (it.action === 'copy') return it.command ? 'copy' : null;
    if (it.action === 'open') return it.link ? 'open' : null;
    return it.action ? 'do' : null;
  }
  // a row without a button that still has to be seen: a failure, something red, a problem that is open
  function mgNews(it) {
    if (mgHost(it)) return it.status === 'failed' || it.login === true;
    if (it.as_of) return false;
    if (it.status === 'updated') return true;                    // the result of a run, until the next check
    // the last run was about ONE package that has its own row: that row says it
    const lr = it.last_run || {}, theirs = !!lr.package && mgRemovables(it).some(p => ewPkgKey(p) === lr.package);
    // yellow and only doable at that machine: it wants the person, so it is seen (a green one is left alone)
    const there = it.risk === 'yellow' && /^Needs you at /.test(it.manual || '') && it.self_handled !== true;
    return it.status === 'ok' && (it.risk === 'red' || there || ((ewNeedsYou(it) || ewRunFailed(it)) && !theirs) || !!ewOpen(it) || !!ewHeld(it));
  }
  function mgIsRow(it) { return !!mgRun(it) || !!mgKind(it) || mgNews(it); }
  // [class, sentence]: '' plain, ok = green with a tick, warn = the dot goes yellow, bad = red
  function mgSay(it) {
    const r = mgRun(it), lr = it.last_run || {}, waits = ewWaitText(it.id);
    if (waits) return ['', waits];
    if (r && r.phase === 'running') return ['', (r.msg || 'Working…') + (r.pct && r.pct < 100 && !/%/.test(r.msg || '') ? ` ${r.pct}%` : '')];
    if (r && r.phase === 'done') {
      if (/^(refused|skipped|restarting)$/.test(r.result || '')) return ['', r.summary || ''];
      const left = (r.not_fixed || []).length || r.result === 'not_fixed' || (r.kind === 'fix' && !r.ok);
      const words = mgSummary(r)[0];
      if (r.ok && !left && !ewAfterOff(it)) return ['ok', words || 'Done.'];
      if (r.password || r.result === 'needs_you' || r.result === 'partial' || r.ok) return ['warn', words || 'Something is off afterwards.'];
      return ['bad', words || 'It did not work.'];
    }
    if (mgHost(it) && it.login === true) return ['warn', it.hint || 'It waits at its login screen. Log in there once.'];
    if (mgHost(it)) return ['bad', String(it.hint || 'Could not be checked.').replace(/^Cannot log in\.\s*/, '').replace(new RegExp('^' + String(it.machine_label || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' could not be checked: '), '')];
    if (lr.result === 'fixed') return ['ok', lr.note || 'Fixed.'];
    if (lr.result === 'fix_failed') return ['bad', lr.note || 'Not fixed.'];
    const h = ewHint(it);
    if (h) return [h[0], h[1]];
    if (it.status === 'updated') return ['ok', lr.note || noDot(it.summary || 'Updated') + '.'];
    return ['', ''];
  }
  // a finished run's words: [what it came to, what Rivet did on the way ("Done: ..." in a Fix it summary)]
  function mgSummary(r) { const m = /^([\s\S]*?)\s+Done: ([\s\S]+)$/.exec(String((r && r.summary) || '')); return m ? [m[1], m[2]] : [String((r && r.summary) || ''), '']; }
  function mgLead(it, cls) {
    const r = mgRun(it);
    if ((r && r.phase === 'running') || (it.restarting === true && it.status === 'cant_check')) return `<span class="lead"><span class="spin" role="img" aria-label="${r && r.phase === 'running' ? 'Working' : 'Restarting'}"></span></span>`;
    if (cls === 'ok') return `<span class="lead ok" title="Done">${svgTick}</span>`;
    const risk = cls === 'bad' || (mgHost(it) && it.login !== true) ? 'red' : cls === 'warn' && it.risk !== 'red' ? 'yellow' : (it.risk in MG_RISK ? it.risk : 'yellow');
    return `<span class="lead" title="${MG_RISK[risk]}"><span class="risk ${risk}" data-risk="${risk}"></span></span>`;
  }
  function mgButton(it) {
    const r = mgRun(it), running = !!r && r.phase === 'running', kind = mgKind(it, true), where = it.machine_label || 'that machine';
    const off = running ? ' disabled title="It is running now"' : mgWorking(it) ? ` disabled title="Rivet is working on ${esc(where)}"` : ewBusy() ? ' disabled title="Another update is running"' : '';
    const pwTitle = `Asks for the password of ${where}, in a box. Used for this one run, not saved.`;
    if (kind === 'password') {
      const verb = r.kind === 'remove' && r.pkg ? 'Remove' : r.kind === 'fix' ? 'Fix it' : mgVerb(it);
      return `<button class="btn small primary ew-password" data-action="ew-password" data-id="${esc(it.id)}"${off || ` title="${esc(pwTitle)}"`}>${svgKey}${esc(verb)}…</button>`;
    }
    if (kind === 'host') { const c = mgHostCommand(it); return `<button class="btn small ew-copy" data-action="ew-copy" data-text="${esc(c)}" title="${esc(c)}">${svgCopy}Copy the command</button>`; }
    if (kind === 'fix') {
      if (ewFixNeedsClaude(it)) return noClaudeNote('small');
      // "Try again" does not do the thing itself a second time for sure: an outline, like Copy
      const again = (it.last_run || {}).result === 'fix_failed' || (!!r && r.phase === 'done' && (r.kind === 'fix' || r.result === 'not_fixed'));
      return `<button class="btn small ${again ? '' : 'primary '}ew-fix" data-action="ew-fix" data-id="${esc(it.id)}"${off || ` title="${esc(ewFixTitle(it))}"`}>${again ? 'Try again' : 'Fix it'}</button>`;
    }
    if (kind === 'copy') return `<button class="btn small ew-copy" data-action="ew-copy" data-text="${esc(it.command)}" title="${esc(it.command)}">${svgCopy}Copy the command</button>`;
    if (kind === 'open') return `<button class="btn small ew-open" data-action="open-url" data-url="${esc(it.link)}" title="${esc(it.link)}">Open ↗</button>`;
    if (kind !== 'do') return '';
    const asks = mgAsks(it), held = ewHeld(it);
    const label = `${asks ? svgKey : ''}${esc(mgVerb(it))}${asks ? '…' : ''}`;
    const cls = `btn small primary ew-do${it.action === 'turn_on' ? ' ew-turn-on' : ''}${it.action === 'restart_update' ? ' ew-restart-update' : ''}`;
    if (held) return `<button class="${cls}" disabled title="${esc(held)}">${label}</button>`;
    return `<button class="${cls}" data-action="ew-update" data-id="${esc(it.id)}"${off || ` title="${esc((asks ? pwTitle + '\n' : '') + ewDoes(it, true))}"`}>${label}</button>`;
  }
  // the checkbox column of the machine cards: on all of them or on none
  function mgTicks() { return ewItems().some(it => ewMachine(it) && ewTickable(it)); }
  function mgRow(it, ticks) {
    const open = state.ewOpen.has(it.id), run = mgRun(it), say = mgSay(it), host = mgHost(it);
    const name = host ? (it.login === true ? 'Waits at its login screen' : /^Cannot log in\./.test(it.hint || '') ? 'Cannot log in' : 'Could not be checked') : ewName(it);
    let ver = host || (run && run.phase === 'done' && run.ok) ? '' : ewVersion(it);
    // "2 packages" counts what the button takes: a package named in "Left alone" or in its own row is not in it
    const live = (it.members || []).filter(p => !p.stuck && !p.kept && !p.remove).length, n = /^(\d+) packages?$/.exec(ver);
    if (n && live > 0 && live < Number(n[1])) ver = `${live} package${live === 1 ? '' : 's'}`;
    let html = `<div class="row ew-row mg-row ${open ? 'open' : ''}" data-action="ew-expand" data-id="${esc(it.id)}" data-status="${esc(it.status)}" data-severity="${esc(it.severity)}" data-act="${esc(it.action || '')}" data-safe="0" data-say="${say[0]}" role="button" aria-expanded="${open}">
      ${ticks ? ewCheckbox(it) : ''}${mgLead(it, say[0])}
      <div class="body"><div class="hd"><span class="name" title="${esc(it.name)}">${esc(name)}</span>${ver ? `<span class="ver${it.latest ? '' : ' words'}">${ver}</span>` : ''}</div>
        ${say[1] ? `<div class="ew-hint ${say[0]}">${esc(say[1])}</div>` : ''}</div>
      <span class="ew-btn">${mgButton(it)}</span>${svgChev}</div>`;
    if (state.ewConfirm === it.id) html += renderEwConfirm(it);
    const did = run && run.phase === 'done' ? mgSummary(run)[1] : '';
    if (did) html += `<div class="mg-did" data-id="${esc(it.id)}"><b>What the run did:</b> ${esc(did[0].toUpperCase() + did.slice(1))}</div>`;
    const lines = run ? run.lines.slice(-8) : [];
    if (run && lines.length && (run.phase === 'running' || (!run.ok && run.kind !== 'fix' && !run.password && !/^(needs_you|partial|refused|skipped|not_fixed)$/.test(run.result || '')))) html += `<div class="r-log" data-id="${esc(it.id)}"><pre class="ew-log mono">${lines.map(esc).join('\n')}</pre></div>`;
    if (open) html += renderEwDetails(it);
    return html;
  }
  // One row per package Homebrew no longer offers: Remove (it keeps its one confirmation: it cannot be
  // installed again) and a quiet "Keep it" that is remembered (machineKeep) and stops the question.
  function mgRemoveRow(it, p, ticks) {
    const key = ewPkgKey(p), r = mgPkgRun(it, key), where = it.machine_label || 'that machine';
    const mine = !!r && r.phase === 'running', done = !!r && r.phase === 'done', asks = done && !!r.password;
    const keeping = state.mgKeeping === it.machine + '|' + key;
    const off = mine || keeping ? ' disabled title="It is being done now"' : mgWorking(it) ? ` disabled title="Rivet is working on ${esc(where)}"` : ewBusy() ? ' disabled title="Another update is running"' : '';
    const say = mine ? esc(r.msg || 'Removing…') : keeping ? 'Keeping it…' : done && !asks && !r.ok && !/^(refused|skipped)$/.test(r.result || '') ? esc(r.summary || 'It could not be removed.')
      : 'Homebrew no longer offers it. Once removed it cannot be installed again.';
    const btn = asks ? `<button class="btn small mg-rm ew-password" data-action="ew-password" data-id="${esc(it.id)}"${off || ` title="Asks for the password of ${esc(where)}, in a box. Used for this one run, not saved."`}>${svgKey}Remove ${esc(p.name)}…</button>`
      : `<button class="btn small mg-rm ew-pkg-remove" data-action="ew-remove" data-id="${esc(it.id)}" data-pkg="${esc(key)}"${off || ` title="Remove ${esc(p.name)} from ${esc(where)} (asks first)"`}>Remove ${esc(p.name)}</button>`;
    return `<div class="row ew-row mg-row mg-remove" data-of="${esc(it.id)}" data-pkg="${esc(key)}">
      ${ticks ? ewNoCheckbox : ''}<span class="lead">${mine ? '<span class="spin" role="img" aria-label="Working"></span>' : `<span class="risk yellow" data-risk="yellow" title="${MG_RISK.yellow}"></span>`}</span>
      <div class="body"><div class="hd"><span class="name">${esc(p.name)}</span><span class="ver">${esc(p.installed || '')}</span></div>
        <div class="ew-hint${done && !asks && say !== '' && r.summary && !r.ok ? ' bad' : ''}"${p.disabled ? ` title="${esc(p.disabled)}"` : ''}>${say}</div></div>
      <button class="mg-quiet mg-keep" data-action="mg-keep" data-machine="${esc(it.machine)}" data-pkg="${esc(key)}"${off || ` title="Keeps ${esc(p.name)} on ${esc(where)} and stops asking"`}>Keep it</button>
      <span class="ew-btn">${btn}</span><span class="chev-slot" aria-hidden="true"></span></div>`;
  }
  function mgVer(it) { return it.latest ? String(it.latest) : it.summary ? String(it.summary) : ''; }
  // a thing in a quiet line: "Tailscale 1.90.8", "apt: 2 packages" (not "apt packages: 2 packages")
  function mgThing(it) {
    const v = mgVer(it), name = !it.latest && /packages?/.test(v) ? String(it.name || '').replace(/ packages$/, '') : it.name;
    return `${esc(name)}${v ? (it.latest ? ' ' : ': ') + esc(v) : ''}`;
  }
  // the reason of a thing left alone, as a few words in brackets: one clause, where it has to happen last
  function mgWhy(it) {
    const at = /^Needs you at /.test(it.manual || '') ? lowerFirst(it.manual) : '', label = it.machine_label || '';
    let why = noDot(it.reason || '').split(/\.\s+/).map(lowerFirst).join(', ');
    if (at && !(label && why.includes(label))) why = why ? `${why}, ${at}` : at;
    else if (!at && it.manual && !/^Could not be updated$/.test(it.manual)) why = noDot(lowerFirst(it.manual)) + (why ? ': ' + why : '');
    return why;
  }
  // where each row of a machine goes: a row with a button, or words in one of the quiet lines
  function mgSplit(rows) {
    const out = { show: [], self: [], alone: [], lines: [], asleep: null, old: [] };
    for (const it of rows) {
      if (mgHost(it) && it.status !== 'failed' && it.login !== true) out.asleep = it;
      else if (it.as_of && !mgRun(it)) out.old.push(it);
      else if (mgIsRow(it)) out.show.push(it);
      else if (it.status === 'ok' && (it.self_handled === true || /^(Restarts|Installs) itself/.test(it.manual || ''))) out.self.push(it);
      else if (it.status === 'ok' || it.status === 'kept') out.alone.push(it);
      else if (it.status === 'failed' || it.status === 'cant_check') out.lines.push(it);
    }
    return out;
  }
  function mgFoot(mark, html, cls) { return `<div class="foot ${cls || ''}"><span class="lead">${mark}</span><p>${html}</p></div>`; }
  function mgSelfItem(it) {
    const why = /itself/.test(it.manual || '') ? it.manual : /^Installs itself/.test(it.reason || '') ? '' : it.reason;
    return `${mgThing(it)}${why ? ` (${esc(noDot(lowerFirst(why)))})` : ''}`;
  }
  function mgAloneItems(rows, alone) {
    const items = [];
    for (const it of rows) for (const p of (it.members || [])) {
      if (p.kept) items.push(`${esc(p.name)}${p.installed ? ' ' + esc(p.installed) : ''} (kept)`);
      else if (p.stuck && !it.as_of) items.push(`${esc(p.name)} (${esc(noDot(lowerFirst(p.stuck)))})`);
    }
    for (const it of alone) {
      if ((it.members || []).length) continue;                 // its packages are named above, or have rows of their own
      const why = mgWhy(it);
      items.push(`${mgThing(it)}${why ? ` (${esc(why)})` : ''}`);
    }
    return items;
  }
  // "What changed": what Rivet did on this machine today and at its last run (machines[].changed, newest first)
  function mgChangedPanel(m) {
    const list = Array.isArray(m.changed) ? m.changed : [], label = m.label || 'this machine';
    let prev = null;
    const rows = list.map(c => { const when = c.at && c.at !== prev ? ' ' + mgWhen(c.at) : ''; prev = c.at;
      return `<div class="mg-xr" data-kind="${esc(c.kind)}"><span class="k">${esc(MG_KIND[c.kind] || c.kind || '')}${esc(when)}</span><span class="v">${esc(c.text || '')}</span></div>`; }).join('');
    const sw = m.apply !== true ? '' : m.routine === 'on' ? `<div class="mg-xr mg-xsw"><span class="v">Rivet does the routine things on ${esc(label)} by itself.</span><button class="mg-quiet" data-action="mg-routine" data-machine="${esc(m.id)}" data-on="0">Ask me first</button></div>`
      : m.routine === 'off' ? `<div class="mg-xr mg-xsw"><span class="v">Rivet asks before every routine thing on ${esc(label)}.</span><button class="mg-quiet" data-action="mg-routine" data-machine="${esc(m.id)}" data-on="1">Do them by itself</button></div>` : '';
    return `<div class="mg-x" data-machine="${esc(m.id)}">${rows || `<div class="mg-xr"><span class="v quiet">Rivet has changed nothing on ${esc(label)} today.</span></div>`}${sw}</div>`;
  }
  // The one consent, asked once per machine that Rivet may update ("apply": true) and never answered
  function mgConsent(m) {
    const label = m.label || 'this machine', wait = state.mgRoutine === m.id ? ' disabled title="Writing down your answer"' : '';
    return `<div class="mg-ask" data-machine="${esc(m.id)}"><p class="q">Let Rivet do the routine things on ${esc(label)} by itself?<span class="why">Green updates, leftovers nothing uses, and its own fix steps after an update. It still asks before anything yellow, anything that cannot be undone, and any password.</span></p>
      <span class="act"><button class="mg-quiet" data-action="mg-routine" data-machine="${esc(m.id)}" data-on="0"${wait}>Keep asking me</button><button class="btn small primary" data-action="mg-routine" data-machine="${esc(m.id)}" data-on="1"${wait}>Yes, do it</button></span></div>`;
  }
  function mgGroup(g, rows, q) {
    const m = g.machine || {}, s = mgSplit(rows), label = m.label || g.title, ticks = mgTicks();
    const away = s.asleep && s.asleep.restarting === true, atLogin = rows.some(it => mgHost(it) && it.login === true);
    const head = away || atLogin ? [m.os, away ? 'restarting' : 'at its login screen'].filter(Boolean).join(', ')
      : m.status === 'failed' ? 'not checked' : m.status === 'unreachable' ? [m.os, 'not reachable'].filter(Boolean).join(', ') : (m.os || '');
    // `routine` is "off" too for a machine Rivet may not update (no "apply"): nothing to answer there
    const asked = m.apply === true && (m.routine === 'on' || m.routine === 'off');
    const hasChanged = !!g.machine && (asked || (Array.isArray(m.changed) && m.changed.length > 0));
    const xOpen = hasChanged && state.mgChanged.has(m.id);
    let body = '';
    // asked once, and only where there is something Rivet could do there (a box that patches itself is not asked)
    if (m.routine === 'ask' && m.apply === true && !q && (s.show.some(it => mgKind(it, true) === 'do') || rows.some(it => mgRemovables(it).length > 0))) body += mgConsent(m);
    if (m.working) { const w = m.working;
      body += `<div class="mg-work" data-machine="${esc(m.id)}"><span class="lead"><span class="spin" role="img" aria-label="Working"></span></span><p><b>${esc(noDot(w.text || 'Working'))}${w.of ? ',' : '.'}</b>${w.of ? ` ${esc(String(w.done || 0))} of ${esc(String(w.of))} done.` : ''}</p></div>`; }
    for (const it of s.show) body += mgRow(it, ticks);
    for (const it of rows) if (!it.as_of && !mgHost(it)) for (const p of mgRemovables(it)) body += mgRemoveRow(it, p, ticks);
    if (xOpen) body += mgChangedPanel(m);
    const drawn = body !== '';
    const spin = '<span class="spin" role="img" aria-label="Restarting"></span>';
    for (const it of s.lines) body += mgFoot(it.restarting === true ? spin : svgBar, `<b>${esc(it.name)}:</b> ${esc(it.hint || it.reason || 'Rivet could not check this one.')}`, it.status === 'failed' ? 'bad' : it.restarting === true ? 'away' : '');
    if (s.asleep || m.status === 'unreachable') {
      const had = s.old.map(mgThing);
      const when = s.old.length && s.old[0].as_of ? ewWhen(s.old[0].as_of) : '';
      const words = away ? noDot(s.asleep.hint || m.note || 'Restarting') + '.' : atLogin ? '' : noDot(m.note || (s.asleep || {}).hint || 'Not reachable') + '.';
      const waiting = had.length ? `<b>Waiting there${when ? ' (' + esc(when) + ')' : ''}:</b> ${had.join(', ')}.` : '';
      if (words || waiting) body += mgFoot(away ? spin : svgBar, [esc(words), waiting].filter(Boolean).join(' '), away ? 'asleep away' : 'asleep');
    }
    const alone = q ? [] : mgAloneItems(rows, s.alone);
    if (alone.length) body += mgFoot(svgBar, `<b>Left alone:</b> ${alone.join('; ')}.`, 'alone');
    const su = m.self_updating && m.self_updating.enabled === true, note = m.status === 'ok' ? noDot(m.note || '') : '';
    if (!q && (su || s.self.length) && m.status !== 'unreachable') {
      body += mgFoot(svgLoop, `<b>Looks after itself:</b> ${su && note ? esc(lowerFirst(note)) + '. ' : ''}${s.self.length ? (su && note ? 'Waiting for that: ' : '') + s.self.map(mgSelfItem).join(', ') + '.' : drawn || alone.length ? '' : 'Nothing waiting.'}`, 'self');
    } else if (!q && !body) body += mgFoot(svgBar, m.status === 'ok' ? `${note ? esc(note) + '. ' : ''}Nothing waiting.` : 'Nothing to show.', 'empty ew-mempty');
    return `<div class="ew-group machine" data-group="${esc(g.id)}"${g.machine ? ` data-status="${esc(m.status || '')}" data-routine="${esc(m.routine || '')}"` : ''}>
        <div class="ew-sub"><span class="ew-sub-t">${esc(g.title)}</span>${head ? `<span class="os" title="${esc(m.error || head)}">${esc(head)}</span>` : ''}${
          hasChanged ? `<button class="mg-quiet mg-more${xOpen ? ' open' : ''}" data-action="mg-changed" data-machine="${esc(m.id)}" aria-expanded="${xOpen}">What changed${svgChev}</button>` : ''}${ewBatchRun(g.id)}</div>
        <div class="card ew-card machine${ticks ? ' ticks' : ''}" data-label="${esc(label)}">${body}</div></div>`;
  }

  // the safe rows of a group as the section shows them (filter applied)
  function ewGroupRows(gid, q) {
    const matches = (it) => !q || `${it.name} ${it.source} ${EW_SRC[it.source] || ''} ${it.command || ''} ${it.hint || ''} ${it.what || ''} ${it.used_by || ''} ${it.machine_label || ''} ${it.reason || ''} ${(it.members || []).map(p => p.name).join(' ')}`.toLowerCase().includes(q);
    const rows = ewItems().filter(it => ewGroupOf(it) === gid && matches(it));
    return /^m:/.test(gid) ? ewMachineSort(rows) : ewSort(rows);
  }
  function ewBulkControl(g, rows) {
    if (g.id === 'ha' && state.ewHaRestart) {
      return `<span class="ew-bulk-run ew-ha-restart"><span class="spin"></span><span>${esc(state.ewHaRestart.msg || 'Restarting Home Assistant…')}</span></span>`;
    }
    const going = ewBatchRun(g.id);
    if (going) return going;
    const safe = rows.filter(ewSafe);
    if (safe.length < 2) return '';      // one safe row already has its own Update button
    return `<button class="btn small ew-bulk" data-action="ew-bulk" data-group="${esc(g.id)}"${ewBusy() ? ' disabled title="Another update is running"'
      : ` title="${g.id === 'ha' ? 'Add-ons and integrations without a major version' : 'Patch releases and image pulls only'}: ${esc(safe.map(ewName).join(', '))}"`}>Update the safe ones (${safe.length})</button>`;
  }
  function renderElsewhereSection(q, hideEmpty) {
    const e = elsewhere();
    if (!e) return '';
    const all = ewItems();
    // a machine with nothing waiting still shows: its status line is the news ("patches itself nightly")
    const groups = ewGroups().filter(g => g.id !== 'containers' || ewShowContainers()).map(g => ({ g, rows: ewGroupRows(g.id, q) })).filter(x => x.rows.length || (x.g.machine && !q));
    if (q && !groups.length) return '';
    if (hideEmpty && !all.length && !ewMachines().length) return '';
    const failed = all.filter(i => i.status === 'failed').length;
    const cant = all.filter(i => i.status === 'cant_check').length;
    const checked = (e.sources || []).reduce((n, s) => n + (s.status === 'absent' || (s.id === 'podman' && !ewShowContainers()) ? 0 : (s.checked || 0)), 0);
    const note = [`Outside dnf and Flatpak`,
      failed ? `<span class="bad">${failed} check${failed === 1 ? '' : 's'} failed</span>` : '',
      cant ? `${cant} can’t check` : '', e.checked_at ? `checked ${hhmm(e.checked_at)}` : ''].filter(Boolean).join(' · ');
    const body = groups.length ? groups.map(({ g, rows }) => { const m = g.machine, ticks = rows.some(ewTickable);
      if (/^m:/.test(g.id)) return mgGroup(g, rows, q);          // another machine: its own layout (2026-12-27 r)
      return `<div class="ew-group${m ? ' machine' : ''}" data-group="${esc(g.id)}"${m ? ` data-status="${esc(m.status || '')}"` : ''}>
        <div class="ew-sub"><span class="ew-sub-t">${esc(g.title)}<span class="n">${m ? rows.filter(i => i.status === 'ok').length : rows.length}</span></span>${m ? ewMachineNote(m) : ''}${ewBulkControl(g, rows)}</div>
        <div class="card ew-card ${m ? 'machine' : esc(g.id)}${ticks ? ' ticks' : ''}">${rows.length ? rows.map(it => renderEwRow(it, g.id, ticks)).join('')
          : `<div class="ew-empty ew-mempty">${m && m.status === 'ok' ? 'Nothing waiting.' : 'Nothing to show.'}</div>`}</div></div>`; }).join('')
      : `<div class="card ew-card"><div class="ew-empty">All ${checked} thing${checked === 1 ? '' : 's'} checked outside dnf and Flatpak ${checked === 1 ? 'is' : 'are'} current.</div></div>`;
    return `<div class="group-h ew-h"><span class="group-title">OTHER SOFTWARE<span class="n">${ewStale()}</span></span>
        <span class="ew-note">${note}</span></div>${body}`;
  }
  // "Update the safe ones (N)": one confirmation that lists exactly what it will touch
  function renderEwBulkConfirm() {
    const a = state.ewBulkAsk;
    if (!a) return '';
    const g = ewGroups().find(x => x.id === a.group) || { title: 'Other software' };
    const rows = a.ids.map(id => ewItems().find(i => i.id === id)).filter(Boolean);
    const pulls = rows.filter(i => i.source === 'podman').length;
    const ha = rows.filter(i => i.action === 'ha_install').length;
    const on = (it) => !(a.off || []).includes(it.id);
    const picked = rows.filter(on);
    const integ = picked.filter(ewIntegration);
    return `<div class="backdrop" data-action="ew-bulk-cancel"><div class="modal small ew-bulk-modal" role="dialog" aria-label="Update the safe ones" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><span class="t">Update ${picked.length} in ${esc(g.title)}?</span>
        <button class="btn icon" data-action="ew-bulk-cancel" aria-label="Close">${svgX}</button></div>
      <div class="modal-b"><p class="confirm-text">One after another, each streaming into its own row. ${pulls === rows.length ? 'Image pulls only: nothing is restarted, and each row says what to restart afterwards.'
        : ha === rows.length ? 'Add-ons and integrations only: never Home Assistant itself, its OS or device firmware, and nothing with a major version (those ask in their own row).'
        : 'Patch releases' + (pulls ? ' and image pulls' : '') + ' only: nothing with a major version or a warning.'}</p>
        <ul class="bulk-list">${rows.map(it => `<li data-id="${esc(it.id)}" class="${on(it) ? '' : 'off'}"><div class="bl-hd"><span class="cb ${on(it) ? 'on' : ''}" data-action="ew-bulk-toggle" data-id="${esc(it.id)}" role="checkbox" aria-checked="${on(it)}" tabindex="0" title="${on(it) ? 'Leave this one out' : 'Include it'}"></span><span class="name">${esc(ewName(it))}</span><span class="ver mono">${ewVersion(it)}</span>${ewBadge(it)}</div>
          <div class="cmd mono">${esc(ewDoes(it))}</div></li>`).join('')}</ul>
        <p class="confirm-text fine">Untick any you want to leave out.</p>
        ${integ.length ? `<p class="confirm-text fine ew-bulk-restart">Then Home Assistant restarts once (about a minute) to load ${esc(integ.map(ewName).join(', '))}. Nothing else is restarted.</p>` : ''}
        ${pulls && pulls < rows.length ? `<p class="confirm-text fine">A pull restarts nothing: each row says what to restart afterwards.</p>` : ''}
        ${ha ? `<p class="confirm-text fine">Home Assistant takes a backup first where the add-on supports it.</p>` : ''}
        <div class="confirm-actions"><button class="btn" data-action="ew-bulk-cancel">Not now</button>
          <button class="btn primary" data-action="ew-bulk-go"${picked.length ? '' : ' disabled title="Nothing is ticked"'}>Update ${picked.length}</button></div></div>
    </div></div>`;
  }

  // what a ticked run came to: ["2 done", "1 failed", ...]
  function ewTally(ids) {
    const runs = ids.map(id => state.ewRuns[id]).filter(r => r && r.phase === 'done'), n = (f) => runs.filter(f).length;
    const waits = (r) => !r.ok && /^(needs_you|partial|not_fixed)$/.test(r.result || ''), none = (r) => !r.ok && /^(refused|skipped)$/.test(r.result || '');
    const ok = n(r => r.ok), wait = n(waits), bad = n(r => !r.ok && !waits(r) && !none(r)), rest = ids.length - ok - bad - wait;
    return [ok ? `${ok} done` : '', bad ? `${bad} failed` : '', wait ? `${wait} waiting on you` : '', rest ? `${rest} not run` : ''].filter(Boolean);
  }
  // {"type":"other"} events from rivet-apply --other-update, streamed into the row
  function onOther(ev) {
    if (!ev) return;
    if (ev.step === 'batch') {          // the bridge's queue is empty: the bulk run is over
      state.starting = false;           // 2026-12-30 b: refused as a whole (busy), there is no run message
      const info = ev.batch || {}, n = (info.ids || []).length - (info.ran || []).length;
      if (!state.run) state.ewBatch = null;
      if (info.stopped && state.view !== 'done') toast(`Stopped. ${n} not started.`, false, 4000);
      else if (info.ticked && state.view !== 'done') {     // the result screen says it per row; the list gets one line
        const ls = (info.lanes || []).filter(l => l.ids.length);
        const places = new Set(ls.map(l => l.kind === 'local' ? 'pc' : l.id)).size;   // your own scripts run on this PC
        toast((places > 1 ? ls.map(l => `${l.kind === 'local' ? 'Your scripts' : l.label}: ${ewTally(l.ids).join(', ')}`).join(' · ') + '.'
          : `Other software: ${ewTally(info.ids || []).join(', ') || 'nothing ran'}.`) + (info.later && info.later.length ? ' ' + laterWords(info) : ''), false, places > 1 || (info.later || []).length ? 9000 : 5000);
      }
      render();
      return;
    }
    const id = ev.other_id || (ev.other && ev.other.id);
    if (!id) return;
    if (id === 'ha:_restart') { onHaRestart(ev); return; }
    const r = state.ewRuns[id] || (state.ewRuns[id] = { id, phase: 'running', lines: [], msg: '', pct: null });
    if (ev.step === 'done') {
      const o = ev.other || {};
      if (o.result === 'cancelled') { delete state.ewRuns[id]; render(); return; }     // the password box was closed: nothing ran
      if (/^(removed|turned_on)$/.test(o.result || '') && ev.status === 'ok' && !o.item) {   // Remove worked, or it updates itself from now on (2026-12-27 f): the row goes (a Remove on another machine sends its row)
        if (state.doc && state.doc.elsewhere && Array.isArray(state.doc.elsewhere.items)) {
          state.doc.elsewhere.items = state.doc.elsewhere.items.filter(i => i.id !== id);
        }
        delete state.ewRuns[id]; state.ewOpen.delete(id);
        toast(ev.summary || 'Removed.', false, 5000);
        render();
        return;
      }
      r.link = o.link || r.link || null;
      r.phase = 'done'; r.ok = ev.status === 'ok'; r.result = o.result || (r.ok ? 'updated' : 'failed');
      r.summary = ev.summary || ev.msg || ''; r.restart = o.restart || null;
      r.password = [ev.needs_password, o.needs_password, ((o.item || {}).last_run || {}).needs_password].includes(true);    // 2026-12-27 h
      // 2026-12-27 r: what the update's own fix steps put right and what is still off; `at`: the check this result belongs to
      r.fixed = [].concat(o.fixed || ev.fixed || []); r.not_fixed = [].concat(o.not_fixed || ev.not_fixed || []);
      r.at = (elsewhere() || {}).checked_at || null;
      if (o.item && state.doc && state.doc.elsewhere && Array.isArray(state.doc.elsewhere.items)) {
        state.doc.elsewhere.items = state.doc.elsewhere.items.map(i => i.id === o.item.id ? o.item : i);
      }
      const a = state.apply;
      if (o.item && a && a.thenRows && a.thenRows[id]) a.thenRows[id] = o.item;     // the result screen's copy of the row
      const b = state.ewBatch;
      if (_quiet && r.result !== 'refused' && r.result !== 'skipped') state.ewTicked.delete(id);
      if (b && b.ids.includes(id)) {
        if (b.ticked && r.result !== 'refused' && r.result !== 'skipped') state.ewTicked.delete(id);   // it ran: done with its tick
        if (!b.done.includes(id)) b.done.push(id);
      } else if (o.result === 'refused' && ev.synthetic) toast(r.summary, false, 6000);
    } else {
      r.phase = 'running';
      if (ev.msg) r.msg = ev.msg;
      if (ev.pct != null) r.pct = ev.pct;
      const line = ev.log || (ev.status === 'fail' || ev.status === 'ok' ? ev.msg : null);
      if (line) { r.lines.push(clipLine(line)); if (r.lines.length > 200) r.lines.splice(0, r.lines.length - 200); }
      renderProgress();            // 2026-12-30: several rows stream at once
      return;
    }
    render();
  }

  // rivet-apply --ha-restart (2026-11-01): after an integration install, or the row's Restart HA
  function onHaRestart(ev) {
    if (ev.step !== 'done') {
      state.ewHaRestart = { phase: 'running', msg: ev.msg || (state.ewHaRestart || {}).msg || 'Restarting Home Assistant…' };
      renderProgress();
      return;
    }
    state.ewHaRestart = null;
    const o = ev.other || {}, ok = ev.status === 'ok';
    const items = Array.isArray(o.items) ? o.items : [];
    if (state.doc && state.doc.elsewhere && Array.isArray(state.doc.elsewhere.items)) {
      state.doc.elsewhere.items = state.doc.elsewhere.items.map(i => items.find(x => x.id === i.id) || i);
    }
    for (const it of items) {
      const good = !it.restart_pending;
      state.ewRuns[it.id] = { id: it.id, phase: 'done', lines: [], ok: good, result: good ? 'installed' : 'failed',
        summary: good ? `${it.name} ${it.loaded || it.installed || ''} is loaded: Home Assistant restarted.` : ((it.last_run || {}).note || ev.summary || 'Home Assistant did not load it.') };
    }
    if (!items.length || !ok) toast(ev.summary || (ok ? 'Home Assistant restarted.' : 'Home Assistant was not restarted.'), false, 6000);
    render();
  }
  function ewStartFix(it) {
    state.ewRuns[it.id] = { id: it.id, kind: 'fix', phase: 'running', lines: [], msg: ewMachine(it) ? `Looking at ${it.machine_label || 'the other machine'}…` : 'Looking into it…', pct: null };
    send({ cmd: 'otherFix', id: it.id });
  }
  function ewStartRemove(it, pkg) {
    if (ewMachine(it)) {
      state.ewRuns[it.id] = { id: it.id, kind: 'remove', pkg, phase: 'running', lines: [], msg: `Removing ${String(pkg || '').replace(/^[a-z]+:/, '')} from ${it.machine_label || 'the other machine'}…`, pct: null };
      send({ cmd: 'otherRemove', id: it.id, package: pkg, confirmed: true });
      return;
    }
    state.ewRuns[it.id] = { id: it.id, kind: 'remove', phase: 'running', lines: [], msg: `Checking that nothing in Home Assistant uses ${it.name}…`, pct: null, link: ewRemoveLink(it) };
    send({ cmd: 'otherRemove', id: it.id });
  }
  // `confirmed`: the in-row confirmation was answered (HA core installs only with it, 2026-11-10)
  function ewStart(it, confirmed) {
    state.ewRuns[it.id] = { id: it.id, phase: 'running', lines: [], msg: it.action === 'ha_install' ? 'Asking Home Assistant…' : ewPassword(it) ? `Waiting for the password of ${it.machine_label || 'the other machine'}…` : ewMachine(it) ? `Connecting to ${it.machine_label || 'the other machine'}…` : 'Starting…', pct: null };
    send(confirmed ? { cmd: 'otherUpdate', id: it.id, confirmed: true } : { cmd: 'otherUpdate', id: it.id });
  }

  /* ---- Held back (pinned with `flatpak mask`) ---- */
  const HELD_TAG = {
    pinned: ['grey', () => 'PINNED'],
    known_bad: ['red', (it) => `KNOWN BAD, STAYING ON ${it.good_version || it.from}`],
    candidate: ['yellow', () => 'NEW BUILD: TRY IT'],
    trial: ['yellow', () => 'TRIAL NOT CONFIRMED'],
  };
  function renderHeldSection() {
    const items = heldItems();
    if (!items.length) return '';                       // collapsed when empty
    return `<div class="group-h held-h"><span class="group-title">HELD BACK · PINNED<span class="n">${items.length}</span></span>
        <span class="held-note">Not part of “Update now”. Rivet tells you when a newer build is worth trying.</span></div>
      <div class="card held-card">${items.map(renderHeldRow).join('')}</div>`;
  }
  function renderHeldRow(it) {
    const [cls, text] = HELD_TAG[it.hold_state] || HELD_TAG.pinned;
    const open = state.expanded.has(it.id);
    const hasUpdate = it.to && it.to !== it.from;
    const ver = it.hold_state === 'trial' && it.trial
      ? `${esc(it.trial.from_version || '?')} → ${esc(it.trial.to_version || it.from)} (on trial)`
      : hasUpdate ? `${esc(it.from)} → ${esc(it.to)}` : esc(it.from);
    let btns = '';
    if (it.hold_state === 'candidate') {
      btns = `<button class="btn small primary" data-action="held-try" data-ref="${esc(it.ref)}">Try ${esc(it.to)}</button>`;
    } else if (it.hold_state === 'trial') {
      btns = `<button class="btn small" data-action="held-keep" data-ref="${esc(it.ref)}">It works, keep it</button>
        <button class="btn small danger" data-action="held-rollback" data-ref="${esc(it.ref)}">Roll back</button>`;
    }
    // one line like Other software: the reason is the hint, "held since" lives in the details
    const since = `${it.held_since ? 'held since ' + esc(it.held_since) : 'pinned by hand'}${it.trial && it.trial.stale ? ' · trial started ' + esc(String(it.trial.started_at || '').slice(0, 10)) + ' and never confirmed' : ''}`;
    let html = `<div class="row held-row ${open ? 'open' : ''}" data-action="expand" data-id="${esc(it.id)}" data-hold-state="${esc(it.hold_state)}" role="button" aria-expanded="${open}">
      <span class="risk ${cls}"></span>
      <div class="body"><div class="hd"><span class="name">${esc(it.display_name || it.name)}</span><span class="ver">${ver}</span></div>
        <div class="ew-hint held-reason" title="${esc(it.hold_reason || '')}">${esc(it.hold_reason || '')}</div></div>
      <span class="badge ${cls}">${esc(text(it))}</span>
      <span class="held-btns">${btns}</span>${svgChev}</div>`;
    if (open) {
      const bad = (it.bad_versions || []).join(', ') || 'none recorded';
      html += `<div class="expand">
        <div><h4>WHY IT IS PINNED</h4><div class="why"><p>${esc(it.hold_reason || '')}</p></div>
          <div class="meta"><span class="held-since">${since}</span><span>flatpak: ${esc(it.ref)}</span><span>good: ${esc(it.good_version || it.from)}</span><span>bad: ${esc(bad)}</span></div></div>
        <div><h4>WHAT RIVET DOES</h4><div class="why"><p>${esc(it.verdict || '')}</p>
          ${hasUpdate && (it.hold_state === 'known_bad' || it.hold_state === 'pinned') ? `<p><button class="btn small ghost" data-action="held-try" data-force="1" data-ref="${esc(it.ref)}">Try ${esc(it.to)} anyway</button></p>` : ''}</div></div>
      </div>`;
    }
    return html;
  }

  function startHeld(it, force) {
    return { ref: it.ref, name: it.display_name || it.name, from: it.from, to: it.to, force: !!force,
      label: it.verify_label || null, phase: 'confirm', msg: '', pct: null, log: [], result: null, verdict: false };
  }
  function heldFromTrial(it) {
    const h = startHeld(it, false);
    if (it.trial) { h.from = it.trial.from_version || h.from; h.to = it.trial.to_version || h.to; }
    return h;
  }

  function onHeld(ev) {
    if (!ev) return;
    const info = ev.held || {};
    let h = state.held;
    if (!h) {   // e.g. the app was reopened while a watcher was still running
      h = state.held = { ref: info.ref, name: info.display_name || 'the pinned build', from: info.from_version,
        to: info.to_version, label: info.label, force: false, phase: 'watching', msg: '', pct: null, log: [], result: null, verdict: false };
    }
    if (info.to_version) h.to = info.to_version;
    if (info.from_version) h.from = info.from_version;
    if (info.label) h.label = info.label;
    if (state.view !== 'held') state.view = 'held';
    if (ev.log || ev.msg) { h.log.push(String(ev.msg || ev.log)); if (h.log.length > 200) h.log.shift(); }

    if (ev.step !== 'done') {
      if (ev.verdict === 'ok' || ev.verdict === 'fail') { h.verdict = true; h.phase = 'working'; }
      if (ev.msg) h.msg = ev.msg;
      h.pct = ev.pct != null ? ev.pct : h.pct;
      render();
      return;
    }
    const result = info.result || (ev.status === 'ok' ? 'ok' : 'failed');
    if (info.action === 'try' && result === 'awaiting_verify') {
      h.phase = 'watching'; h.msg = ''; h.pct = null;
      send({ cmd: 'verifyHeld', ref: h.ref, timeout: 240 });
    } else {
      h.phase = 'result';
      h.result = { kind: result, action: info.action, summary: ev.summary || ev.msg || '', cause: ev.cause || '', status: ev.status };
    }
    render();
  }

  function renderHeld() {
    const h = state.held;
    if (!h) return renderEmpty();
    const label = h.label || 'it';
    if (h.phase === 'trying' || h.phase === 'working') {
      const t = h.phase === 'trying' ? `Unpinning ${h.name} and updating to ${h.to}` : (h.msg || 'Finishing…');
      return `<div class="progress indet"><i></i></div><div class="applying"><div class="center">
        <div class="steps"><div class="step active"><span class="ic"></span><div><div class="t">${esc(t)}…</div>${h.phase === 'trying' && h.msg ? `<div class="d">${esc(h.msg)}</div>` : ''}</div></div></div>
        <div class="applying-note">The previous build (${esc(h.from)}) is recorded. If anything goes wrong it comes back and gets pinned again.</div>
      </div></div>`;
    }
    if (h.phase === 'watching') {
      const pct = h.pct != null ? Math.max(0, Math.min(100, h.pct)) : 0;
      return `<div class="hero held-watch"><div class="inner">
        <div class="ring watch">◉</div>
        <h1>${h.label ? `Now launch ${esc(h.label)}. I’m watching.` : `${esc(h.name)} ${esc(h.to)} is installed. Test it.`}</h1>
        <p>${esc(h.name)} ${esc(h.to)} is installed and the pin is off for now. Start the game the way you always do; Rivet never launches it for you.</p>
        <div class="watch-status"><span class="spin"></span><span id="held-status">${esc(h.msg || `Waiting for you to launch ${label}…`)}</span></div>
        <div class="watch-bar"><i style="width:${pct}%"></i></div>
        <div class="actions">
          <button class="btn primary" data-action="held-keep" data-ref="${esc(h.ref)}">It works, keep it</button>
          <button class="btn danger big" data-action="held-rollback" data-ref="${esc(h.ref)}">It’s broken, roll back</button>
        </div>
        <p class="fine">If the game crashes or quits right away, Rivet rolls back to ${esc(h.from)} and pins it again by itself. Your click always wins over the watcher.</p>
      </div></div>`;
    }
    // result
    const r = h.result || { kind: 'failed', summary: '' };
    const T = {
      kept: ['', '✓', `${h.name} ${h.to} kept`],
      rolled_back: ['warn', '↩', `Rolled back to ${h.from}`],
      inconclusive: ['warn', '?', 'Not tested yet'],
      refused: ['warn', '!', 'Not now'],
      failed: ['bad', '!', r.action === 'rollback' ? 'Rollback failed' : 'That did not work'],
    }[r.kind] || ['bad', '!', 'That did not work'];
    const again = r.kind === 'inconclusive'
      ? `<button class="btn" data-action="held-watch" data-ref="${esc(h.ref)}">Watch again</button>
         <button class="btn" data-action="held-keep" data-ref="${esc(h.ref)}">It works, keep it</button>
         <button class="btn danger big" data-action="held-rollback" data-ref="${esc(h.ref)}">Roll back</button>` : '';
    const retry = r.kind === 'failed' && r.action === 'rollback'
      ? `<button class="btn danger big" data-action="held-rollback" data-ref="${esc(h.ref)}">Try the rollback again</button>` : '';
    return `<div class="hero result held-result ${T[0]}" data-result="${esc(r.kind)}"><div class="inner">
      <div class="ring ${T[0]}">${T[1]}</div>
      <h1>${esc(T[2])}</h1>
      <p class="cause">${esc(r.summary)}</p>
      ${r.cause && r.cause !== r.summary ? `<div class="tally">${r.kind === 'rolled_back' ? 'Why: ' : ''}${esc(r.cause)}</div>` : ''}
      <div class="actions">${again}${retry}${r.kind === 'refused' && /Quit Steam/.test(r.summary) ? `<button class="btn danger big" data-action="quit-steam">Quit Steam</button>` : ''}<button class="btn ${again || retry ? '' : 'primary'}" data-action="held-done">${r.kind === 'inconclusive' ? 'Decide later' : 'Done'}</button></div>
    </div></div>`;
  }

  function renderHeldConfirm() {
    const h = state.held;
    if (!h) return '';
    const label = h.label || 'it';
    return `<div class="backdrop" data-action="held-cancel"><div class="modal small" role="dialog" aria-label="Try the new build" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><span class="t">Try ${esc(h.name)} ${esc(h.to)}?</span>
        <button class="btn icon" data-action="held-cancel" aria-label="Close">${svgX}</button></div>
      <div class="modal-b"><p class="confirm-text">Rivet removes the pin, updates ${esc(h.name)} from ${esc(h.from)} to ${esc(h.to)}, then watches while you launch ${esc(label)} yourself.
        If the game fails to start, it rolls back to ${esc(h.from)}, pins it again and marks ${esc(h.to)} as bad, automatically.</p>
        ${h.force ? `<p class="confirm-text warn">${esc(h.to)} is already marked bad. This tries it anyway.</p>` : ''}
        <div class="confirm-actions"><button class="btn" data-action="held-cancel">Not now</button>
          <button class="btn primary" data-action="held-confirm">Try ${esc(h.to)}</button></div></div>
    </div></div>`;
  }

  // critical security first, then red, yellow, green; stable otherwise
  const RANK = { red: 1, yellow: 2, green: 3 };
  function sortItems(items) {
    return items.map((it, i) => [it, i]).sort((a, b) => {
      const ca = isCritical(a[0]) ? 0 : 1, cb = isCritical(b[0]) ? 0 : 1;
      if (ca !== cb) return ca - cb;
      const ra = RANK[effRisk(a[0])] || 9, rb = RANK[effRisk(b[0])] || 9;
      if (ra !== rb) return ra - rb;
      return a[1] - b[1];
    }).map(p => p[0]);
  }

  // the badge pill of an item, or of a cluster summary ({crit, risk, badge})
  function badgeHtml(x) {
    const cls = x.crit ? 'critical' : x.risk === 'red' ? 'red' : x.risk === 'yellow' ? 'yellow' : 'green';
    const text = x.crit ? 'SECURITY' : (BADGE_TEXT[x.badge] || (x.badge ? String(x.badge).toUpperCase() : ''));
    return text ? `<span class="badge ${cls}">${esc(text)}</span>` : '';
  }
  const KERNEL_BANNER = `<div class="banner yellow"><span class="ic">⚠</span><span>Kernel + NVIDIA akmod: the NVIDIA module must rebuild before reboot. Rivet waits for it and verifies it.</span></div>`;
  function releaseBanner(it) {
    const r = it.release || {};
    const v = esc(it.to);
    if (r.downloaded) return `<div class="banner yellow"><span class="ic">⚠</span><span>Fedora ${v} is already downloaded. Running it again only checks the download, then offers the restart.</span></div>`;
    return `<div class="banner yellow"><span class="ic">⚠</span><span>Fedora ${v} runs last: Rivet applies the other updates, downloads the release while you keep working, then asks before restarting into the installer (20 to 60 minutes with no desktop).</span></div>`;
  }

  function renderRow(it) {
    const blocked = isBlocked(it);
    const on = state.selected.has(it.id);
    const open = state.expanded.has(it.id);
    const risk = effRisk(it);
    const label = riskLabel(it);
    const cve = it.advisory && /^CVE-/.test(it.advisory.id) ? ' · ' + it.advisory.id : '';
    const release = isRelease(it);
    let html = `<div class="row ${blocked ? 'blocked' : ''} ${open ? 'open' : ''} ${release ? 'release' : ''}" data-action="expand" data-id="${esc(it.id)}" role="button" aria-expanded="${open}">
      <span class="cb ${on ? 'on' : ''} ${blocked ? 'disabled' : ''}" data-action="toggle-row" data-id="${esc(it.id)}" role="checkbox" aria-checked="${on}" tabindex="0" title="${blocked ? 'Blocked while Steam runs' : release ? 'Include the release upgrade in this run (it runs last)' : 'Include in this run'}"></span>
      <span class="risk ${risk}" title="${esc(label)}"></span>
      <div class="body"><div class="hd"><span class="name">${esc(it.display_name || it.name)}</span><span class="ver">${verHtml(it)}${esc(cve)}</span>${leftTag([it])}</div>
        <div class="verdict">${esc(it.verdict || '')}</div></div>
      ${badgeHtml({ crit: isCritical(it), risk, badge: it.badge })}
      <span class="size" ${release ? 'title="The exact size is known once the download starts"' : ''}>${release ? '' : fmtBytes(it.size_bytes)}</span>${svgChev}</div>`;
    if (open) html += renderDetails(it, label, null);
    if (!blocked && it.name === 'kernel' && flags().akmod_nvidia_pending) html += KERNEL_BANNER;
    if (release && on) html += releaseBanner(it);
    return html;
  }

  // Release notes + reasoning of an item; for a cluster, those of its worst member (the
  // verdict and reasoning are per cluster in the triage, identical across members).
  // "1.2 → 1.3", or "2.1.6.0 · new build" when a Flatpak publisher shipped a new build under
  // the same version (updates are per commit there), which used to read "2.1.6.0 → 2.1.6.0".
  function verHtml(it) {
    if (!it.from || it.from !== it.to) return `${esc(it.from)} → ${esc(it.to)}`;
    const b = it.build || {};
    const tip = 'Same version, rebuilt by its publisher' + (b.from && b.to ? ` (build ${b.from} → ${b.to})` : '') + '. It is a real download; the app itself may be unchanged.';
    return `${esc(it.from)} <span class="newbuild" title="${esc(tip)}">· new build</span>`;
  }

  // who needs the package and what it is (collector: leftovers.put_needs, from the rpm database; never the model)
  function needsHtml(it, cluster) {
    const ms = (cluster ? cluster.members : [it]).filter(m => m.needs);
    if (!ms.length) return '';
    const line = (m) => `${m.needs.what ? esc(m.needs.what.replace(/\.$/, '')) + '. ' : ''}${esc(m.needs.line || '')}`;
    if (ms.length === 1) return `<h4>WHAT IT IS · WHO NEEDS IT</h4><div class="why needs"><p>${line(ms[0])}</p></div>`;
    const more = ms.length - 5;
    return `<h4>WHAT THEY ARE · WHO NEEDS THEM</h4><div class="why needs">${ms.slice(0, more > 1 ? 5 : 6).map(m => `<p><b>${esc(m.name)}</b> ${line(m)}</p>`).join('')}${more > 1 ? `<p>And ${more} more: open the list of packages and click one.</p>` : ''}</div>`;
  }

  function renderDetails(it, label, cluster) {
    const adv = it.advisory ? it.advisory.id + (it.advisory.severity ? ' · ' + it.advisory.severity : '') : '—';
    const what = cluster
      ? `${esc(it.source)}: ${cluster.members.map(m => esc(m.name || m.display_name)).join(', ')}`
      : `${esc(it.source)}: ${esc(it.ref || it.name)}`;
    return `<div class="expand">
        <div><h4>RELEASE NOTES · EXCERPT</h4><div class="notes">${esc(it.notes_excerpt || 'No notes available.')}</div>
          <div class="meta"><span>${what}</span>${!cluster && it.build && it.build.from && it.build.to ? `<span>build: ${esc(it.build.from)} → ${esc(it.build.to)}</span>` : ''}<span>advisory: ${esc(adv)}</span>
          ${it.notes_url ? `<a href="${esc(it.notes_url)}" data-action="open-url" data-url="${esc(it.notes_url)}">full changelog ↗</a>` : ''}</div></div>
        <div>${needsHtml(it, cluster)}<h4>WHY ${esc(label.toUpperCase())}</h4><div class="why"><p>${esc(it.reasoning || '')}</p></div></div>
      </div>`;
  }

  /* ---- Clusters (System section): one row per advisory / package family ---- */
  // critical first, then worst colour, then document order; same order as the items
  function sortClusters(xs) {
    return xs.map((x, i) => [x, i]).sort((a, b) => {
      const ca = a[0].info.crit ? 0 : 1, cb = b[0].info.crit ? 0 : 1;
      if (ca !== cb) return ca - cb;
      const ra = RANK[a[0].info.risk] || 9, rb = RANK[b[0].info.risk] || 9;
      if (ra !== rb) return ra - rb;
      return a[1] - b[1];
    }).map(p => p[0]);
  }

  function renderCluster(x, q) {
    const { c, info } = x;
    if (c.members.length === 1) return renderRow(c.members[0]);
    const nvidia = c.kind === 'nvidia', fp = c.kind !== 'dnf';
    // the row speaks for the thing itself, not for its translations
    const rep = c.kind === 'flatpak' ? (sortItems(c.members.filter(it => !/\.Locale$/.test(it.name || '')))[0] || info.rep) : info.rep;
    const pool = c.members.filter(selectable);
    const on = pool.length > 0 && pool.every(it => state.selected.has(it.id));
    const mixed = !on && pool.some(it => state.selected.has(it.id));
    const open = state.expanded.has(c.id);                                    // notes + reasoning
    const listOpen = state.openClusters.has(c.id) || (!!q && x.hit.length > 0);   // member list; a filter hit opens it
    const label = riskLabel(rep);
    const n = c.members.length;
    const drivers = nvidia ? [...new Set(c.members.map(it => nvidiaGl(it).version))] : [];
    const ver = nvidia ? (drivers.length === 1 ? esc(drivers[0]) : `${drivers.length} driver versions`)
      : fp || (info.sameFrom && info.sameTo) ? verHtml(rep)
      : info.sameTo ? `→ ${esc(rep.to)}` : `${n} versions`;
    const noun = nvidia ? 'runtimes' : fp ? 'parts' : 'packages';
    // Two triage answers (64-bit, 32-bit) sit behind the NVIDIA row, so it gets one line of its own.
    const verdict = nvidia
      ? `Flatpak's own copies of the NVIDIA driver, 64-bit and 32-bit${drivers.length > 1 ? `, for ${drivers.length} driver versions` : ''}. Apps and Steam use the one that matches the driver on this PC.`
      : (rep.verdict || '');
    const shown = q ? x.hit.filter(it => c.members.includes(it)) : c.members;
    const members = fp ? shown : sortItems(shown);
    let html = `<div class="row cluster ${info.blocked ? 'blocked' : ''} ${open ? 'open' : ''} ${listOpen ? 'list-open' : ''}" data-action="expand" data-id="${esc(c.id)}" data-members="${n}" role="button" aria-expanded="${open}">
      <span class="cb ${on ? 'on' : mixed ? 'mixed' : ''} ${pool.length ? '' : 'disabled'}" data-action="toggle-row" data-id="${esc(c.id)}" role="checkbox" aria-checked="${on ? 'true' : mixed ? 'mixed' : 'false'}" tabindex="0" title="${pool.length ? `Include all ${n} ${noun} in this run` : 'Blocked while Steam runs'}"></span>
      <span class="risk ${info.risk}" title="${esc(label)}"></span>
      <div class="body"><div class="hd"><span class="name">${esc(info.name)}</span><span class="pkgs" data-action="expand-cluster" data-id="${esc(c.id)}" data-open="${listOpen ? 1 : 0}" role="button" aria-expanded="${listOpen}" title="${listOpen ? 'Hide' : 'Show'} the ${noun}">· ${n} ${noun}</span><span class="ver">${ver}</span>${leftTag(c.members)}</div>
        <div class="verdict">${esc(verdict)}</div></div>
      ${badgeHtml(info)}
      <span class="size">${fmtBytes(info.size)}</span>
      <span class="chev-btn" data-action="expand-cluster" data-id="${esc(c.id)}" data-open="${listOpen ? 1 : 0}" role="button" aria-expanded="${listOpen}" title="${listOpen ? 'Hide' : 'Show'} the ${noun}">${svgChev}</span></div>`;
    if (open) html += renderDetails(rep, label, c);
    if (listOpen) html += `<div class="members">${members.map(renderMember).join('')}</div>`;
    if (!info.blocked && c.members.some(it => it.name === 'kernel') && flags().akmod_nvidia_pending) html += KERNEL_BANNER;
    return html;
  }

  // a package inside an open cluster: its own checkbox, version, badge and details
  function renderMember(it) {
    const blocked = isBlocked(it);
    const on = state.selected.has(it.id);
    const open = state.expanded.has(it.id);
    const risk = effRisk(it);
    const label = riskLabel(it);
    let html = `<div class="member ${blocked ? 'blocked' : ''} ${open ? 'open' : ''}" data-action="expand" data-id="${esc(it.id)}" role="button" aria-expanded="${open}">
      <span class="cb ${on ? 'on' : ''} ${blocked ? 'disabled' : ''}" data-action="toggle-row" data-id="${esc(it.id)}" role="checkbox" aria-checked="${on}" tabindex="0" title="${blocked ? 'Blocked while Steam runs' : 'Include in this run'}"></span>
      <span class="risk ${risk}" title="${esc(label)}"></span>
      <span class="name">${esc(memberName(it))}</span><span class="ver">${verHtml(it)}</span>${leftTag([it])}
      <span class="spacer"></span>
      ${badgeHtml({ crit: isCritical(it), risk, badge: it.badge })}
      <span class="size">${fmtBytes(it.size_bytes)}</span>${svgChev}</div>`;
    if (open) html += renderDetails(it, label, null);
    return html;
  }

  // The routine clusters of a group behind one collapsed row at the end of its card.
  function renderRoutine(g, routine, q) {
    const members = routine.reduce((a, x) => a.concat(x.c.members), []);
    const pool = members.filter(selectable);
    const on = pool.length > 0 && pool.every(it => state.selected.has(it.id));
    const mixed = !on && pool.some(it => state.selected.has(it.id));
    const open = state.routineOpen || !!q;                                    // a filter hit opens it
    const size = members.reduce((s, it) => s + (it.size_bytes || 0), 0);
    const id = 'routine:' + g.id;
    const n = members.length;
    let html = `<div class="row routine ${open ? 'open' : ''}" data-action="toggle-routine" data-group="${esc(g.id)}" data-open="${open ? 1 : 0}" data-members="${n}" role="button" aria-expanded="${open}">
      <span class="cb ${on ? 'on' : mixed ? 'mixed' : ''} ${pool.length ? '' : 'disabled'}" data-action="toggle-row" data-id="${esc(id)}" role="checkbox" aria-checked="${on ? 'true' : mixed ? 'mixed' : 'false'}" tabindex="0" title="Include all ${n} routine packages in this run"></span>
      <span class="risk green" title="Safe"></span>
      <div class="body"><div class="hd"><span class="name">Routine updates</span><span class="pkgs">· ${n} package${n === 1 ? '' : 's'} in ${routine.length} update${routine.length === 1 ? '' : 's'}</span></div>
        <div class="verdict">Bug fixes and small version bumps, all rated safe: nothing here needs a reboot or carries a security advisory.</div></div>
      <span class="size">${fmtBytes(size)}</span>${svgChev}</div>`;
    if (open) html += `<div class="routine-body">${routine.map(x => renderCluster(x, q)).join('')}</div>`;
    return html;
  }

  /* ---- Applying ---- */
  function renderApplying() {
    const a = state.apply || (state.apply = newApply([...state.selected]));
    const nDone = a.steps.filter(s => s.state === 'done' || s.state === 'skip').length;
    const cur = a.steps.find(s => s.state === 'active');
    const overall = a.steps.length ? (nDone + (cur && cur.pct != null ? cur.pct / 100 : 0)) / a.steps.length : 0;
    const rows = a.steps.map(s => {
      const st = s.state;
      const pct = st === 'active' && s.pct != null ? `<span class="pct">${Math.round(s.pct)}%</span>` : '';
      const ic = st === 'done' ? (s.warned ? '!' : '✓') : st === 'fail' ? '!' : st === 'skip' ? '–' : '';
      return `<div class="step ${st} ${s.warn ? 'warn' : ''} ${s.warned ? 'warned' : ''}"><span class="ic">${ic}</span>
        <div><div class="t">${esc(s.label)}${st === 'active' ? '…' : ''}</div>${s.detail ? `<div class="d">${esc(s.detail)}</div>` : ''}</div>${pct}</div>`;
    }).join('');
    const tools = a.steps.map(s => ({ download: 'dnf5', install: 'dnf5', akmod: 'akmods', flatpak: 'flatpak', fwupd: 'fwupd', verify: 'modinfo', leftovers: 'dnf5', release: 'dnf5 system-upgrade' })[s.id] || s.id)
      .filter((v, i, arr) => arr.indexOf(v) === i).join(' · ');
    const note = a.byId.akmod
      ? '⚠ Rivet will not offer a restart until the NVIDIA module for the new kernel has been built and verified.'
      : a.byId.release
      ? 'The new Fedora is only downloaded here. Nothing restarts until you say so.'
      : 'You can keep using the computer while this runs.';
    return `<div class="progress"><i style="width:${Math.round(overall * 100)}%"></i></div>
      <div class="applying"><div class="center">
        <div class="steps">${rows}</div>
        <div class="applying-note">${note}</div>
        ${renderThen(a)}
      </div></div>
      <div class="drawer ${a.drawer ? '' : 'closed'}">
        <div class="drawer-h" data-action="toggle-drawer"><span class="tri">▼</span><span class="t">Details</span><span class="s">${esc(tools)}</span><kbd>Esc closes</kbd></div>
        <div class="log">${a.log.map((l, i) => `<div class="${l.cls} ${i === a.log.length - 1 && cur ? 'cur' : ''}">${esc(l.line)}</div>`).join('') || '<div class="dim">Waiting for the transaction…</div>'}</div>
      </div>`;
  }

  /* ---- Done ---- */
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`;

  // "226 of 226 packages installed · 3 Flatpaks updated · firmware staged"
  function tally(r) {
    const R = r.results || {};
    const parts = [];
    if (R.dnf && R.dnf.planned) parts.push(`${R.dnf.installed} of ${plural(R.dnf.planned, 'package')} installed`);
    if (R.flatpak) {
      const f = R.flatpak, bits = [];
      if (f.ok || (!f.failed && !f.skipped)) bits.push(`${plural(f.ok, 'Flatpak')} updated`);
      if (f.failed) bits.push(`${plural(f.failed, 'Flatpak')} failed`);
      if (f.skipped) bits.push(`${f.skipped} skipped (Steam running)`);
      parts.push(bits.join(', '));
    }
    if (R.leftovers && R.leftovers.done && (R.dnf || R.flatpak || R.fwupd)) parts.push(`${plural(R.leftovers.done, 'leftover')} ${R.leftovers.kind === 'undo' ? 'put back' : 'removed'}`);
    if (R.fwupd) {
      if (R.fwupd.ok) parts.push(R.fwupd.ok === 1 ? 'firmware staged' : `${R.fwupd.ok} firmware updates staged`);
      if (R.fwupd.failed) parts.push(`${plural(R.fwupd.failed, 'firmware update')} failed`);
    }
    return parts.join(' · ');
  }

  function tildePath(p) { return String(p || '').replace(/^\/home\/[^/]+\//, '~/').replace(/^\/var\/home\/[^/]+\//, '~/'); }

  function renderDone() {
    const a = state.apply || newApply([]);
    const r = a.result || {};
    const failed = a.failed;
    const warned = !!a.warned;
    const reboot = !!r.reboot_required;
    const kmodBad = r.kmod_verified === false;
    const n = a.planned.filter(id => id !== LEFT_REMOVE && id !== LEFT_UNDO).length;
    const R = r.results || {}, lo = R.leftovers || null, onlyLeft = !n && a.planned.length > 0;      // a run of the leftovers alone
    const someLanded = !!((R.dnf && R.dnf.installed) || (R.flatpak && R.flatpak.ok) || (R.fwupd && R.fwupd.ok));
    // the newer Fedora is downloaded and waits for the restart (rivet-apply done.release)
    const rel = r.release && r.release.downloaded ? r.release : null;

    // 1. one plain sentence: what happened
    let cause;
    if (failed) cause = r.cause || r.summary || 'Something went wrong; the details below have the tool output.';
    else if (warned) cause = r.cause || (r.warnings || [])[0] || r.summary || '';
    else if (onlyLeft) cause = (lo && lo.msg) || r.summary || '';
    else if (rel) cause = `${plural(n - 1, 'update')} applied. Fedora ${esc(rel.version)} downloaded.`;
    else cause = `${plural(n, 'update')} applied.` + (lo && lo.status === 'ok' ? ' ' + lo.msg : '');

    // 2. what succeeded vs failed
    const counts = onlyLeft ? '' : tally(r);
    const alone = lo && !onlyLeft && lo.status === 'skip' ? lo.msg : '';      // ticked, and it had no turn: said, never silent
    const miss = (R.dnf && R.dnf.missing) || [];
    const missing = miss.length
      ? `Not installed: ${miss.slice(0, 8).join(', ')}${miss.length > 8 ? ` and ${miss.length - 8} more` : ''}` : '';

    // 3. reboot: needed? safe?
    let rb, rbCls = '';
    if (rel && !kmodBad) {
      rb = `Fedora ${rel.version} is downloaded${rel.size ? ` (${rel.size})` : ''}. Restart to install it: the screen shows text progress for 20 to 60 minutes, then the computer comes back on Fedora ${rel.version}.`
        + (rel.nvidia ? ' The NVIDIA module rebuilds on that first start, which adds a few minutes.' : '');
      rbCls = failed ? '' : 'good';
    } else if (kmodBad) {
      rb = 'Do NOT restart yet: the NVIDIA kernel module could not be verified for the new kernel, and you would boot without a display driver.'; rbCls = 'bad';
    } else if (reboot && failed && someLanded) {
      rb = 'The parts that did install need a restart to take effect.'
        + (r.kmod_verified === true ? ' The NVIDIA module is verified for the new kernel, so restarting is safe.' : '');
    } else if (reboot && r.kmod_verified === true) {
      rb = 'A restart is needed to finish. The NVIDIA module was rebuilt and verified for the new kernel — it is safe to restart.'; rbCls = 'good';
    } else if (reboot && failed && !someLanded) {
      rb = 'Nothing changed, so there is nothing to restart for.';
    } else if (reboot) {
      rb = 'A restart is needed to finish. No NVIDIA module rebuild was involved, so restarting is safe.';
    } else {
      rb = r.synthetic ? '' : 'No restart needed.';
    }

    // 4. details: the tail of the log + where the whole thing lives
    const tail = a.log.slice(-30);
    const logPath = tildePath(r.log_path || '~/.local/state/rivet/logs/apply.log');
    const details = `<div class="details ${a.details ? 'open' : ''}">
        <div class="details-h" data-action="toggle-details"><span class="tri">▶</span>${a.details ? 'Hide details' : 'Show details'}</div>
        ${a.details ? `<div class="details-b">
          ${r.error ? `<div class="firsterr"><b>First error</b> ${esc(r.error)}</div>`
            : r.last_msg ? `<div class="firsterr"><b>Last message (${esc(r.last_step || 'unknown step')})</b> ${esc(r.last_msg)}</div>` : ''}
          <div class="log">${tail.map(l => `<div class="${l.cls}">${esc(l.line)}</div>`).join('') || '<div class="dim">No tool output was captured.</div>'}</div>
          <div class="logpath">Last ${tail.length} lines · full log: <code>${esc(logPath)}</code></div>
        </div>` : ''}
      </div>`;

    // "Fix it" = ask Claude (read-only) what happened and what to do; it proposes a fix
    // that runs only on a second click. Check again merely re-runs the collector.
    // 2026-11-10: while the ticked Other-software rows run, nothing here may restart or leave the screen
    // 2026-12-30: and not while another machine or Home Assistant still works
    const hold = runOn();
    const waits = hold ? runWaits() : '', held = hold ? ` disabled title="Wait: Other software is still updating. ${esc(waits)}"` : '';
    // a removal Rivet refused or dnf stopped is not for Claude to push through
    const noFix = onlyLeft || (!failed && !kmodBad && !!lo && /^(warn|fail)$/.test(lo.status) && (r.warnings || []).length < 2);
    const fixBtn = (cls) => noFix ? '' : noClaude() ? noClaudeNote() : `<button class="btn ${cls}" data-action="fix-it"${held || ' title="Ask Claude to look into it and propose a fix"'}>Fix it</button>`;
    const restartBtns = `<button class="btn primary" data-action="restart-now" ${rel ? `data-release="${esc(rel.version)}"` : ''} ${kmodBad ? 'disabled title="Blocked: the NVIDIA module was not verified"' : hold ? held : rel ? `title="Restart into the Fedora ${esc(rel.version)} installer"` : ''}>Restart now</button><button class="btn" data-action="restart-later"${held}>Later</button>`;
    const actions = failed && rel
      ? `${restartBtns}<button class="btn" data-action="back-to-list"${held}>Back to updates</button>${fixBtn('')}`
      : failed
      ? `<button class="btn" data-action="back-to-list"${held}>Back to updates</button><button class="btn${onlyLeft ? ' primary' : ''}" data-action="check-now"${held}>Check again</button>${fixBtn('primary')}`
      : kmodBad ? `${restartBtns}${fixBtn('primary')}`
      : reboot ? restartBtns + (warned ? fixBtn('') : '')
      : `<button class="btn primary" data-action="restart-later"${held}>Done</button>${warned ? fixBtn('') : ''}`;
    const rows = a.then || [], left = rows.some(id => (a.held || []).includes(id) || !(state.ewRuns[id] || {}).ok);    // a ticked row failed or did not run: not "All done"
    // 2026-12-30: under 50 rows nobody finds Restart now; a long list comes after the buttons
    const buttons = `${waits ? `<p class="then-note" role="status">${esc(waits)}</p>` : ''}<div class="actions">${actions}</div>`, long = rows.length > 6;
    const tone = failed || kmodBad ? 'bad' : warned ? 'warn' : '';
    const undo = a.planned.includes(LEFT_UNDO);
    const title = onlyLeft && !hold && !rows.length ? (failed ? (undo ? 'Nothing was put back' : 'Nothing was removed') : lo && lo.status === 'skip' ? 'Nothing to remove' : warned ? 'Done, with a warning' : 'All done')
      : failed ? (someLanded ? 'Some updates failed' : 'Update failed')
      : kmodBad ? 'Applied — do not reboot yet'
      : warned ? 'Updated, with a warning' : rel ? `Ready for Fedora ${esc(rel.version)}` : hold || left ? 'System updates are done' : 'All done';
    return `<div class="hero result ${tone}"><div class="inner">
      <div class="ring ${tone}">${failed ? '!' : kmodBad ? '⚠' : warned ? '!' : '✓'}</div>
      <h1>${title}</h1>
      <p class="cause">${esc(cause)}</p>
      ${counts ? `<div class="tally">${esc(counts)}</div>` : ''}
      ${missing ? `<div class="missing">${esc(missing)}</div>` : ''}
      ${alone ? `<div class="missing left-alone">${esc(alone)}</div>` : ''}
      ${rb ? `<div class="rebootline ${rbCls}">${esc(rb)}</div>` : ''}
      ${long ? buttons : ''}
      ${renderThen(a)}
      ${long ? '' : buttons}
      ${failed || warned || a.details ? details : ''}
    </div></div>`;
  }

  // The Other-software rows ticked for Update now, under the system update's steps and on its result screen:
  // the same rows as in the list, a card per place that works by itself (2026-12-30), each with its own
  // "Updating 1 of 3", then what each came to. Rows of this PC that did not run because the system update
  // failed are one line.
  function renderThen(a) {
    const run = state.run && state.run.id === a.runId ? state.run : null, ids = a.then || [];
    if (!ids.length || !a.thenState || !(run || a.lanes)) return '';
    const lanes = a.lanes = run ? run.lanes : a.lanes, b = state.ewBatch, held = a.held || [];
    const more = run ? (a.later = laterWords(run)) : a.later || '';
    const heldLine = (more ? `<div class="then-held then-later">${esc(more)}</div>` : '') + (held.length ? `<div class="then-held">${esc(`The ${plural(held.length, 'ticked Other software update')} ${held.length === ids.length ? '' : 'of this PC '}did not run because the system update failed. ${held.length === 1 ? 'It is' : 'They are'} still ticked.`)}</div>` : '');
    const cards = lanes.map(l => ({ l, rows: l.ids.filter(id => !held.includes(id)).map(id => (a.thenRows || {})[id] || ewItemById(id)).filter(Boolean) })).filter(c => c.rows.length);
    if (!cards.length) return heldLine;
    // a long list, when all is over: what failed first, or nobody finds it
    const bad = (it) => { const r = state.ewRuns[it.id]; return r && r.phase === 'done' && !r.ok ? 0 : 1; };
    if (a.thenState !== 'running') cards.forEach(c => { if (c.rows.length > 6) c.rows.sort((x, y) => bad(x) - bad(y)); });
    const many = cards.length > 1, n = cards.reduce((x, c) => x + c.rows.length, 0), going = a.thenState === 'running';
    const restarts = (l) => l.kind === 'ha' && state.ewHaRestart ? `<span class="ew-bulk-run"><span class="spin"></span><span>${esc(state.ewHaRestart.msg || 'Restarting Home Assistant…')}</span></span>` : '';
    const state1 = (l) => going && b ? restarts(l) || (ewLaneBusy(l) ? ewLaneRun(l, !many) : l.over ? sum(l.ids) : '') : sum(l.ids);
    const sum = (xs) => `<span class="then-sum">${esc(ewTally(xs.filter(id => !held.includes(id))).join(' · '))}</span>`;
    const title = (l) => l.kind === 'local' ? 'Your own scripts' : l.label;
    const head = !many ? state1(cards[0].l) : going ? `<span class="ew-bulk-run">${b && b.stopping ? 'Stopping' : ewStopButton()}</span>` : sum(ids);
    return `<div class="ew-then">
      <div class="ew-sub"><span class="ew-sub-t">Other software<span class="n">${n}</span></span>${head}</div>
      ${cards.map(({ l, rows }) => { const m = l.kind === 'machine';
        return `<div class="ew-group${m ? ' machine' : ''}" data-place="${esc(l.id)}">${many || m ? `<div class="ew-sub"><span class="ew-sub-t">${esc(title(l))}</span>${many ? state1(l) : ''}</div>` : ''}
        <div class="card ew-card ${m ? 'machine' : 'pc'}">${rows.map(it => m ? mgRow(it, false) : renderEwRow(it, 'pc', false)).join('')}</div></div>`; }).join('')}
    </div>${heldLine}`;
  }

  /* ---- Fix it (rivet-doctor) ---- */
  function newDoctor(mode) {
    return { mode, phase: mode === 'run' ? 'fixing' : 'working', log: [], msg: 'Starting…', pct: null, step: null,
      diagnosis: null, fixPath: null, error: null, result: null, recheck: null, details: false };
  }

  function onDoctor(mode, ev) {
    if (!ev) return;
    let d = state.doctor;
    if (!d) d = state.doctor = newDoctor(mode || 'diagnose');
    if (state.view !== 'doctor') state.view = 'doctor';
    const line = ev.log || ev.msg;
    if (line) pushLog(d, line, ev.status === 'fail' ? 'warn' : ev.status === 'ok' ? 'ok' : /^\$ /.test(String(ev.log || '')) ? 'cmd' : /^\(not allowed/.test(String(ev.log || '')) ? 'dim' : '');
    if (mode === 'recheck') {
      // the bridge re-ran `rivet-apply --verify-kmod` after a "nothing to run, safe to restart"
      // diagnosis of a run whose verify had failed (2026-10-12: it had raced depmod)
      if (ev.step !== 'done') { d.recheck = d.recheck || { pending: true }; render(); return; }
      d.recheck = { pending: false, ok: ev.kmod_verified === true, reboot: !!ev.reboot_required,
        summary: ev.summary || ev.cause || ev.msg || '', kver: ev.kver || '' };
      render();
      return;
    }
    if (ev.step !== 'done') {
      if (ev.msg) d.msg = ev.msg;
      if (ev.pct != null) d.pct = ev.pct;
      if (ev.step) d.step = ev.step;
      render();
      return;
    }
    if ((mode || d.mode) === 'diagnose') {
      d.phase = 'result';
      if (ev.status === 'ok' && ev.diagnosis) { d.diagnosis = ev.diagnosis; d.fixPath = ev.fix_path || null; d.error = null; }
      else { d.diagnosis = null; d.error = ev.cause || ev.summary || ev.msg || 'No diagnosis came back.'; }
    } else {
      d.phase = 'fixed';
      d.result = { ok: ev.status === 'ok' || ev.status === 'warn', warn: ev.status === 'warn', summary: ev.summary || ev.msg || '', cause: ev.cause || '', results: ev.results || {} };
    }
    d.logPath = ev.log_path || d.logPath;
    render();
  }

  function doctorDetails(d, extra) {
    const tail = d.log.slice(-40);
    const logPath = tildePath(d.logPath || '~/.local/state/rivet/logs/doctor.log');
    return `<div class="details ${d.details ? 'open' : ''}">
        <div class="details-h" data-action="toggle-doctor-details"><span class="tri">▶</span>${d.details ? 'Hide details' : 'Show details'}</div>
        ${d.details ? `<div class="details-b">${extra || ''}
          <div class="log">${tail.map(l => `<div class="${l.cls}">${esc(l.line)}</div>`).join('') || '<div class="dim">Nothing was logged.</div>'}</div>
          <div class="logpath">Last ${tail.length} lines · full log: <code>${esc(logPath)}</code></div>
        </div>` : ''}
      </div>`;
  }

  function renderDoctor() {
    const d = state.doctor;
    if (!d) return renderEmpty();
    if (d.phase === 'working' || d.phase === 'fixing') {
      const fixing = d.phase === 'fixing';
      const title = fixing ? (d.step === 'verify' ? 'Checking that it worked' : 'Running the fix')
        : (d.pct != null && d.pct >= 30 ? 'Looking into it' : 'Collecting evidence');
      const note = fixing ? 'Each step streams below. If a step fails, Rivet stops there and tells you which one.'
        : 'Step 1 of 2, looking only: nothing is changed yet. Claude Code has read-only tools on this pass (logs, packages, the journal). Next you get its diagnosis and, if there is one, a fix to approve; nothing runs until you press Run the fix.';
      const bar = d.pct != null ? `<div class="progress"><i style="width:${Math.max(2, Math.min(100, d.pct))}%"></i></div>` : `<div class="progress indet"><i></i></div>`;
      return `${bar}<div class="applying"><div class="center">
        <div class="steps"><div class="step active"><span class="ic"></span><div><div class="t">${esc(title)}…</div><div class="d">${esc(d.msg === title + '…' ? '' : d.msg || '')}</div></div></div></div>
        <div class="applying-note">${esc(note)}</div>
      </div></div>
      <div class="drawer"><div class="drawer-h"><span class="tri">▼</span><span class="t">Details</span><span class="s">${fixing ? 'bash · pkexec' : 'claude · rpm · dnf5 · journalctl'}</span></div>
        <div class="log">${d.log.map((l, i) => `<div class="${l.cls} ${i === d.log.length - 1 ? 'cur' : ''}">${esc(l.line)}</div>`).join('') || '<div class="dim">Starting…</div>'}</div></div>`;
    }
    if (d.phase === 'result') {
      const g = d.diagnosis;
      if (!g) {
        return `<div class="hero result bad doctor-result" data-result="nodiag"><div class="inner">
          <div class="ring bad">!</div><h1>Could not get a diagnosis</h1>
          <p class="cause">${esc(d.error || '')}</p>
          <div class="actions"><button class="btn" data-action="back-to-list">Back to updates</button><button class="btn" data-action="check-now">Check again</button><button class="btn primary" data-action="fix-it">Try again</button></div>
          ${doctorDetails(d)}
        </div></div>`;
      }
      const tone = g.severity === 'broken' ? 'bad' : g.severity === 'attention' ? 'warn' : '';
      const rb = g.reboot || {};
      const rbLine = rb.safe === 'yes' ? ['good', 'Safe to restart. ' + (rb.why || '')]
        : rb.safe === 'no' ? ['bad', 'Do NOT restart yet. ' + (rb.why || '')]
        : ['', 'Restart: not sure. ' + (rb.why || '')];
      const rc = d.recheck;
      const recheckLine = !rc ? '' : rc.pending ? '<div class="rebootline">Checking the NVIDIA module again…</div>'
        : rc.ok ? `<div class="rebootline good">Checked again just now: ${esc(rc.summary)}</div>`
        : `<div class="rebootline bad">Checked again just now, still not verified. ${esc(rc.summary)}</div>`;
      const canRestart = !!(rc && rc.ok && rc.reboot);
      const fx = g.fix || {};
      const fixCard = fx.available
        ? `<div class="fixcard" data-fix="available">
            <div class="fx-h"><span>${esc(fx.title || 'Proposed fix')}</span><span class="chip risk-${esc(fx.risk || 'medium')}"><span class="dot"></span>${esc((fx.risk || 'medium').toUpperCase())} RISK</span>${fx.needs_root ? '<span class="chip"><span class="dot"></span>NEEDS ROOT</span>' : ''}</div>
            <div class="fx-x">${esc(fx.explanation || '')}</div>
            <pre class="cmds">${(fx.commands || []).map(c => esc(c)).join('\n')}</pre>
            ${fx.reversible ? `<div class="fx-r">Undo: ${esc(fx.reversible)}</div>` : ''}
          </div>`
        : `<div class="fixcard" data-fix="none"><div class="fx-h"><span>Nothing to run</span></div><div class="fx-x">${esc(fx.explanation || 'No command would help here.')}</div></div>`;
      const evidence = (g.evidence || []).length ? `<ul class="evidence">${g.evidence.map(e => `<li>${esc(e)}</li>`).join('')}</ul>` : '';
      const meta = g._meta || {};
      const metaLine = meta.model ? `Claude (${esc(meta.model)}) · ${meta.checks || 0} checks · ${Math.round((meta.duration_ms || 0) / 1000)}s · confidence ${esc(g.confidence || '?')}` : '';
      return `<div class="hero result ${tone} doctor-result" data-result="diagnosis"><div class="inner">
        <div class="ring ${tone}">${tone === 'bad' ? '!' : tone === 'warn' ? '!' : '✓'}</div>
        <h1>${esc(g.headline || 'Diagnosis')}</h1>
        <p class="cause">${esc(g.what_happened || '')}</p>
        <div class="rebootline ${rbLine[0]}">${esc(rbLine[1])}</div>
        ${recheckLine}
        <div class="actions"><button class="btn" data-action="back-to-list">Back to updates</button><button class="btn ${fx.available || canRestart ? '' : 'primary'}" data-action="check-now">Check again</button>${fx.available ? '<button class="btn primary" data-action="run-fix">Run the fix</button>' : ''}${canRestart ? '<button class="btn primary" data-action="restart-now">Restart now</button>' : ''}</div>
        ${fixCard}
        ${metaLine ? `<div class="metaline">${metaLine}</div>` : ''}
        ${doctorDetails(d, evidence)}
      </div></div>`;
    }
    // fixed
    const r = d.result || { ok: false, summary: '' };
    const g = d.diagnosis || {};
    const ok = !!r.ok;
    const after = ok && /kernel|akmod|nvidia|driver/i.test(JSON.stringify((g.fix || {}).commands || []))
      ? 'A restart is likely needed for a kernel or driver change. Check again first: Rivet offers the restart only after verifying the NVIDIA module.' : '';
    const warn = ok && !!r.warn;
    return `<div class="hero result ${ok ? (warn ? 'warn' : '') : 'bad'} doctor-result" data-result="${ok ? (warn ? 'fixed-note' : 'fixed') : 'fixfail'}"><div class="inner">
      <div class="ring ${ok ? (warn ? 'warn' : '') : 'bad'}">${ok ? '✓' : '!'}</div>
      <h1>${ok ? (warn ? 'Fixed, with a note' : 'Fixed') : 'The fix did not work'}</h1>
      <p class="cause">${esc(r.summary || r.cause || '')}</p>
      ${ok && (g.after_fix || {}).expect ? `<div class="tally">${esc(g.after_fix.expect)}</div>` : ''}
      ${after ? `<div class="rebootline">${esc(after)}</div>` : ''}
      <div class="actions"><button class="btn" data-action="back-to-list">Back to updates</button>${ok ? '' : '<button class="btn" data-action="fix-it">Try again</button>'}<button class="btn primary" data-action="check-now">Check again</button></div>
      ${doctorDetails(d)}
    </div></div>`;
  }

  /* ---- Empty / loading / error ---- */
  // Nothing pending in dnf / Flatpak / fwupd. With rows in Held back or Other software, the
  // screen is a one-sentence status strip (where the updates screen has its summary bar) over
  // those sections; the celebratory hero is only for "nothing anywhere", and trimmed.
  // The header keeps the one Check now. CONTRACT.md "Front page" (2026-10-31 c).
  function kernelLine() {
    const h = host();
    return [h.kernel_running ? `Kernel ${esc(h.kernel_running)}` : '', h.secure_boot ? 'Secure Boot on' : h.secure_boot === false ? 'Secure Boot off' : ''].filter(Boolean).join(' · ');
  }
  function renderStatusStrip() {
    const held = heldItems(), ew = ewItems(), e = elsewhere();
    const stale = ewStale(), failed = ew.filter(i => i.status === 'failed').length, cant = ew.filter(i => i.status === 'cant_check').length;
    const toTry = held.filter(i => i.hold_state === 'candidate' || i.hold_state === 'trial').length;
    const clean = !(state.doc && state.doc.summary && state.doc.summary.total);
    const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
    // 2026-11-01: a Flatpak remote that could not be read is never "up to date"
    const fre = Array.isArray(flags().flatpak_remote_errors) ? flags().flatpak_remote_errors : [];
    const segs = [`<span class="st-seg st-main">${fre.length ? 'Fedora' : 'Fedora and Flatpak'}: ${clean ? 'up to date' : 'updates waiting'}</span>`];
    if (fre.length) segs.push(`<span class="st-seg bad fp-remote" title="${esc(fre.map(e => (e.remote || e.scope) + ': ' + e.error).join('\n'))}">Flatpak: ${esc(fre.length === 1 ? (fre[0].remote || fre[0].scope) + ' could not be checked' : fre.length + ' remotes could not be checked')}</span>`);
    if (held.length) segs.push(`<button class="st-seg st-link" data-action="scroll-held" title="Scroll to Held back">${held.length} held back${toTry ? `, ${toTry} to try` : ''}</button>`);
    if (stale) segs.push(`<button class="st-seg st-link" data-action="scroll-elsewhere" title="Scroll to Other software">${plural(stale, 'other update', 'other updates')}</button>`);
    if (failed) segs.push(`<button class="st-seg st-link bad" data-action="scroll-elsewhere" title="Scroll to Other software">${plural(failed, 'check', 'checks')} failed</button>`);
    if (!stale && !failed && cant) segs.push(`<button class="st-seg st-link" data-action="scroll-elsewhere">${cant} can’t check</button>`);
    if (e && !ew.length) segs.push(`<span class="st-seg">other software current</span>`);
    const sub = kernelLine();
    return `<div class="status-strip" data-clean="${clean ? 1 : 0}">
      <span class="glyph ${clean && !fre.length ? 'ok' : 'warn'}" aria-hidden="true">${clean && !fre.length ? '✓' : '!'}</span>
      <div class="st-body"><div class="st-line">${segs.join('<span class="st-sep" aria-hidden="true"> · </span>')}</div>
        ${sub ? `<div class="st-sub">${sub}</div>` : ''}</div>
    </div>`;
  }
  function renderEmpty() {
    if (heldItems().length || ewItems().length || leftShown() || (flags().flatpak_remote_errors || []).length) {
      return `${renderStatusStrip()}<div class="list" id="list">${renderLeftovers('')}${renderElsewhereSection('', true)}${renderHeldSection()}</div>`;
    }
    const sub = kernelLine();
    return `<div class="hero trimmed"><div class="inner">
      <div class="ring">✓</div>
      <h1>You’re up to date</h1>
      <p>Nothing to update in Fedora, Flatpak, firmware${elsewhere() ? ' or other software' : ''}.</p>
      ${sub ? `<p class="fine">${sub}</p>` : ''}
    </div></div>`;
  }

  function renderError() {
    if (state.staleCheck) {
      const started = state.doc && state.doc.generated_at;
      const cut = interrupted(state.doc);
      return `<div class="hero" data-stale="1" data-interrupted="${cut ? 1 : 0}"><div class="inner">
        <div class="ring warn">?</div>
        <h1>The last check did not finish${cut ? '. Check again.' : ''}</h1>
        <p>${cut ? `The checker was interrupted${started ? ' at ' + hhmm(started) : ''} (stopped or timed out) before it could report, so there is nothing current to show.`
          : `A check started${started ? ' at ' + hhmm(started) : ''} and never reported back, so there is nothing current to show. The checker may have been interrupted (a reboot, a crash, a kill).`}</p>
        <div class="actions"><button class="btn primary" data-action="check-now" data-force="1">Check for updates</button></div>
      </div></div>`;
    }
    return `<div class="hero"><div class="inner">
      <div class="ring bad">!</div>
      <h1>Could not check for updates</h1>
      <p>${esc(state.error || (state.doc && state.doc.error) || 'The collector did not finish.')}</p>
      <div class="actions"><button class="btn primary" data-action="check-now">Try again</button></div>
    </div></div>`;
  }

  function renderLoading() {
    const n = (state.doc && state.doc.summary && state.doc.summary.total) || 0;
    const widths = [[140, 220], [190, 150], [120, 250], [170, 130], [150, 200], [110, 180]];
    const slow = showCheckButton();
    return `<div class="progress indet"><i></i></div>
      <div class="loading"><div class="center">
        <h2>${slow ? 'Still checking…' : 'Checking repositories and reading release notes…'}</h2>
        <div class="sub">dnf5 · flatpak · fwupd${n ? ` · ${n} changelogs from the last run` : ''}</div>
        ${slow ? `<div class="slow-check"><span>This is taking longer than usual (${Math.round(checkWaited() / 1000)} s). If the checker got stuck you can start it again.</span>
          <button class="btn" data-action="check-now" data-force="1">Check for updates</button></div>` : ''}
        <div class="card">${widths.map(([a, b]) => `<div class="skel-row"><span class="skel box"></span><div style="flex:1"><div class="skel l1" style="max-width:${a}px"></div><div class="skel l2" style="max-width:${b}px"></div></div><span class="skel end"></span></div>`).join('')}</div>
      </div></div>`;
  }

  /* ---- Settings modal ---- */
  const INTERVALS = [[15, 'Every 15 minutes'], [30, 'Every 30 minutes'], [60, 'Every hour'], [180, 'Every 3 hours'], [720, 'Twice a day'], [1440, 'Daily'], [0, 'Only when I ask']];
  function renderLookTile(l, dark) {
    const [chrome, ground, card, accent, text] = l.sw[dark ? 'dark' : 'light'];
    const on = currentLook().id === l.id;
    return `<button class="look-tile${on ? ' on' : ''}" data-action="set-look" data-value="${l.id}" aria-pressed="${on}" title="${esc(l.blurb)}">
      <span class="lt-prev" aria-hidden="true" style="background:${ground}">
        <span class="lt-chrome" style="background:${chrome}"><i style="background:${accent}"></i><i class="w" style="background:${chrome === ground ? text : ground};opacity:.55"></i></span>
        <span class="lt-card" style="background:${card};border-color:${text}22"><i style="background:${text}"></i><i class="s" style="background:${text}"></i><b style="background:${accent}"></b></span>
        <span class="lt-card" style="background:${card};border-color:${text}22"><i style="background:${text}"></i><i class="s" style="background:${text}"></i></span>
      </span>
      <span class="lt-name" style="font-family:${l.font}">${esc(l.name)}${on ? '<span class="lt-on">In use</span>' : ''}</span>
      <span class="lt-blurb">${esc(l.blurb)}</span>
    </button>`;
  }
  function renderSettings() {
    const s = state.settings;
    const theme = s.theme || 'system';
    const dark = resolvedTheme() === 'dark';
    const size = s.type_size === 'comfortable' ? 'comfortable' : 'compact';
    return `<div class="backdrop" data-action="close-modal"><div class="modal" role="dialog" aria-label="Preferences" data-stop>
      <div class="modal-h"><img class="app-icon sm" src="rivet-icon.png" alt="" aria-hidden="true"><div><div class="t">Preferences</div>${versionPrefs()}</div>
        <button class="btn icon" data-action="close-modal" aria-label="Close">${svgX}</button></div>
      <div class="modal-b">
        <div class="set-h">APPEARANCE</div>
        <div class="set-card"><div class="set-row plain"><div><div class="l">Theme</div><div class="s">System follows the GNOME dark/light setting</div></div>
          <div class="right"><span class="seg">
            ${[['system', 'System'], ['dark', 'Dark'], ['light', 'Light']].map(([v, t]) => `<button class="${theme === v ? 'on' : ''}" data-action="set-theme" data-value="${v}">${t}</button>`).join('')}
          </span></div></div>
          <div class="set-row plain"><div><div class="l">Type size</div><div class="s">Comfortable makes everything about 12% bigger</div></div>
          <div class="right"><span class="seg">
            ${[['compact', 'Compact'], ['comfortable', 'Comfortable']].map(([v, t]) => `<button class="${size === v ? 'on' : ''}" data-action="set-size" data-value="${v}">${t}</button>`).join('')}
          </span></div></div></div>

        <div class="set-h" id="set-look">LOOK</div>
        <div class="set-desc">Each look has a light and a dark version. <kbd>g</kbd> <kbd>y</kbd> steps through them from anywhere.</div>
        <div class="look-grid">${LOOKS.map(l => renderLookTile(l, dark)).join('')}</div>

        <div class="set-h">CHECKING FOR UPDATES</div>
        <div class="set-card"><div class="set-row plain"><div><div class="l">Check interval</div><div class="s">Applied to the rivet-collect timer</div></div>
          <div class="right"><select class="select" data-action="set-interval">${INTERVALS.map(([v, t]) => `<option value="${v}" ${Number(s.check_interval_min) === v ? 'selected' : ''}>${t}</option>`).join('')}</select></div></div></div>

        <div class="set-h">NOTIFICATIONS</div>
        <div class="set-card"><div class="set-row" data-action="set-toggle" data-key="notify"><div><div class="l">Notify when the pending set changes</div><div class="s">One desktop notification per change, not per check</div></div>
          <div class="right"><span class="toggle ${s.notify ? 'on' : ''}"></span></div></div></div>

        <div class="set-h">OTHER SOFTWARE</div>
        <div class="set-card"><div class="set-row" data-action="set-toggle" data-key="show_containers"><div><div class="l">Show containers</div><div class="s">Off for now: podman images are neither checked nor listed</div></div>
          <div class="right"><span class="toggle ${s.show_containers ? 'on' : ''}"></span></div></div></div>

        <div class="set-h">CLAUDE CODE</div>
        <div class="set-card"><div class="set-row" data-action="set-toggle" data-key="ai_triage"><div><div class="l">Explain and rate updates with Claude Code</div><div class="s">Sends package names and release notes to Anthropic through your own Claude Code login. Off by default.</div></div>
          <div class="right"><span class="toggle ${s.ai_triage ? 'on' : ''}"></span></div></div></div>

        <div class="set-h">WHAT COUNTS AS RED</div>
        <div class="set-desc">Red items are left out of “Safe only” and always flagged in the top bar.</div>
        <div class="set-card"><div class="set-row" data-action="set-toggle" data-key="red_includes_reboot"><div><div class="l">Anything that needs a reboot</div><div class="s">Off by default: kernel and firmware updates stay amber</div></div>
          <div class="right"><span class="toggle ${s.red_includes_reboot ? 'on' : ''}"></span></div></div></div>
      </div></div></div>`;
  }
  function renderToast() { return `<div class="toast">${state.toast.spin ? '<span class="spin"></span>' : ''}${esc(state.toast.msg)}</div>`; }

  /* ------------------------------------------------------------------ */
  /* Actions                                                             */
  /* ------------------------------------------------------------------ */
  const actions = {
    'toggle-theme': () => setTheme(resolvedTheme() === 'dark' ? 'light' : 'dark'),
    'set-theme': (t) => setTheme(t.dataset.value),
    'set-look': (t) => setLook(t.dataset.value),
    'set-size': (t) => setTypeSize(t.dataset.value),
    'next-look': () => { state.menuOpen = false; nextLook(); },
    'toggle-menu': () => { state.menuOpen = !state.menuOpen; },
    'open-settings': () => { state.modal = 'settings'; state.menuOpen = false; },
    'close-modal': () => { state.modal = null; },
    'check-now': (t) => {
      state.menuOpen = false;
      const force = !!(t && t.dataset && t.dataset.force === '1');   // the crash screen's way out
      if (checkBusy() && !force) return;             // never yank the floor from under an update or a fix
      requestCheck(state.view === 'updates' || state.view === 'empty');
    },
    // never a dead button (2026-12-27 r): while something runs the restart is queued, not refused
    'restart-app': () => {
      if (state.restarting) return;
      if (restartWait()) { send({ cmd: 'restartApp', when_done: true }); return; }
      state.restarting = true; send({ cmd: 'restartApp', when_done: true });
    },
    'restart-cancel': () => { send({ cmd: 'restartCancel' }); },
    'quit-steam': () => { toast('Asking Steam to quit…', true, 4000); send({ cmd: 'quitSteam' }); },
    // 2026-12-30: with that selection on screen already, a click changed nothing and said nothing
    'select-safe': () => { state.menuOpen = false; if (state.view === 'updates') selected(selectSafe, 'The safe ones are already selected.'); },
    'select-security': () => { state.menuOpen = false; if (state.view === 'updates' && securityCount()) selected(selectSecurity, 'The security updates are already selected, and nothing else.'); },
    'select-all-global': () => {
      const pool = allItems().filter(sweepable);
      const on = pool.length && pool.every(it => state.selected.has(it.id));
      state.selected = new Set(on ? [] : pool.map(it => it.id));
    },
    'select-group': (t) => {
      const g = groups().find(x => x.id === t.dataset.group);
      if (!g) return;
      const pool = (g.items || []).filter(sweepable);
      const on = pool.length && pool.every(it => state.selected.has(it.id));
      pool.forEach(it => on ? state.selected.delete(it.id) : state.selected.add(it.id));
    },
    // one item, every member of a cluster, or every routine package: tri-state, so a
    // mixed cluster goes to "all on" first, and "all on" goes to "all off"
    'toggle-row': (t) => {
      const pool = targets(t.dataset.id).filter(selectable);
      if (!pool.length) return;
      const on = pool.every(it => state.selected.has(it.id));
      pool.forEach(it => on ? state.selected.delete(it.id) : state.selected.add(it.id));
    },
    'expand': (t) => { const id = t.dataset.id; state.expanded.has(id) ? state.expanded.delete(id) : state.expanded.add(id); },
    'expand-cluster': (t) => { const id = t.dataset.id; t.dataset.open === '1' ? state.openClusters.delete(id) : state.openClusters.add(id); },
    'toggle-routine': (t) => { state.routineOpen = t.dataset.open !== '1'; writeLS('rivet.routineOpen', state.routineOpen ? '1' : '0'); },
    'update-now': (t) => {
      const ids = [...state.selected].concat(leftOn() ? [LEFT_REMOVE] : []);
      const other = ewTickedIds();               // 2026-11-10: ticked Other software, after the system run
      if (!ids.length && !other.length) return;
      // One run at a time: a second click (double-click, or a click that lands before the
      // first progress event) is ignored until a terminal event arrives.
      if (state.view === 'applying' || (state.apply && !state.apply.result) || state.starting || runAsks()) return;
      if (runOn() || (other.length && ewBusy())) { toast('Other software is still updating. Try again when it finishes.', false, 5000); return; }
      if (t && t.disabled !== undefined) t.disabled = true;
      // One message, and the run is the bridge's (2026-12-30): it asks for the passwords, starts everything and
      // answers with {"type":"run"}. The system update's screen is up at once unless a password comes first.
      state.starting = true;
      if (!ids.length) { send({ cmd: 'otherUpdateMany', ids: other, ticked: true }); actions['scroll-elsewhere'](); return; }
      if (!other.some(id => ewPassword(ewItemById(id)))) { state.apply = newApply(ids); state.apply.then = other; state.view = 'applying'; }
      send({ cmd: 'apply', items: ids, then: other });
    },
    'left-tick': () => { if (leftCount()) state.leftTick = !state.leftTick; },
    'left-expand': () => { state.leftOpen = !state.leftOpen; },
    'left-keep': (t) => {
      if (!t.dataset.id || state.leftKeeping || leftWait()) return;
      state.leftKeeping = t.dataset.id;
      send({ cmd: 'leftoverKeep', id: t.dataset.id, on: t.dataset.on === '1' });
    },
    'left-program': (t) => {
      if (!t.dataset.id || state.leftKeeping || leftWait()) return;
      state.leftKeeping = 'p:' + t.dataset.id;
      send({ cmd: 'leftoverProgram', id: t.dataset.id, on: t.dataset.on === '1' });
    },
    // the click is the consent, as a tick is; the selection stays as it was
    'left-undo': () => {
      if (!(leftovers() || {}).undo || leftWait() || state.view === 'applying') return;
      state.starting = true;
      state.apply = newApply([LEFT_UNDO]); state.apply.then = []; state.view = 'applying';
      send({ cmd: 'apply', items: [LEFT_UNDO], then: [] });
    },
    'scroll-left': () => { setTimeout(() => { const n = document.querySelector('.left-h'), l = document.getElementById('list'); if (n && l) l.scrollTop += n.getBoundingClientRect().top - l.getBoundingClientRect().top - 14; }, 0); },
    'ew-tick': (t) => {
      const it = ewItemById(t.dataset.id);
      if (!it || !ewTickable(it)) return;
      if (!state.ewTicked.delete(it.id)) state.ewTicked.add(it.id);      // the tick is the consent: it never asks
    },
    'toggle-drawer': () => { if (state.apply) state.apply.drawer = !state.apply.drawer; },
    'toggle-details': () => { if (state.apply) state.apply.details = !state.apply.details; },
    'restart-now': (t) => {
      if (checkBusy()) return;                   // the ticked Other rows still run (the button is disabled too)
      const v = t && t.dataset && t.dataset.release;
      toast(v ? `Restarting into the Fedora ${v} installer…` : 'Restarting…', true);
      send(v ? { cmd: 'restart', release: Number(v) } : { cmd: 'restart' });
    },
    'restart-later': () => { if (!checkBusy()) requestCheck(false); },
    'back-to-list': () => {
      if (state.view === 'done' && runOn()) return;
      runSeen();
      // the bridge holds state pushes back while the doctor view is up; tell it we left
      if (state.view === 'doctor' || state.doctor) send({ cmd: 'leaveDoctor' });
      state.apply = null; state.doctor = null; state.view = state.doc && state.doc.summary && state.doc.summary.total ? 'updates' : 'empty';
    },
    // fix it: diagnose (Claude, read-only) -> result -> run the fix -> fixed | failed
    'fix-it': () => {
      if (doctorBusy()) return;                      // the app ignores a second rivet-doctor anyway; keep the log
      const r = state.apply && state.apply.result;
      state.doctor = newDoctor('diagnose'); state.view = 'doctor';
      send({ cmd: 'fixIt', log: (r && r.log_path) || null });
    },
    'run-fix': () => {
      const d = state.doctor;
      if (!d || !d.fixPath || d.phase !== 'result') return;
      d.mode = 'run'; d.phase = 'fixing'; d.log = []; d.msg = 'Starting…'; d.pct = null; d.step = 'fix'; d.details = false;
      send({ cmd: 'runFix', fix: d.fixPath });
    },
    'toggle-doctor-details': () => { if (state.doctor) state.doctor.details = !state.doctor.details; },
    'clear-search': () => { state.query = ''; el.search.value = ''; },
    'open-url': (t) => send({ cmd: 'openUrl', url: t.dataset.url }),
    // held back: try -> confirm -> (try) -> watching -> kept | rolled back
    'held-try': (t) => {
      const it = heldByRef(t.dataset.ref);
      if (!it) return;
      state.held = startHeld(it, t.dataset.force === '1');
      state.modal = 'held-confirm';
    },
    'held-cancel': () => { state.modal = null; state.held = null; },
    'held-confirm': () => {
      const h = state.held;
      if (!h) return;
      state.modal = null; h.phase = 'trying'; state.view = 'held';
      send({ cmd: 'tryHeld', ref: h.ref, force: h.force });
    },
    'held-watch': (t) => {
      const h = state.held || (state.held = heldFromTrial(heldByRef(t.dataset.ref) || { ref: t.dataset.ref }));
      h.phase = 'watching'; h.msg = ''; h.pct = null; h.result = null; h.verdict = false; state.view = 'held';
      send({ cmd: 'verifyHeld', ref: h.ref, timeout: 240 });
    },
    'held-keep': (t) => heldManual('keepHeld', t.dataset.ref, 'Keeping it and removing the pin'),
    'held-rollback': (t) => heldManual('rollbackHeld', t.dataset.ref, 'Rolling back and pinning again'),
    'ew-expand': (t) => { const id = t.dataset.id; state.ewOpen.has(id) ? state.ewOpen.delete(id) : state.ewOpen.add(id); },
    'ew-update': (t) => {
      const it = ewItems().find(i => i.id === t.dataset.id);
      if (!it || ewBusy() || ewHeld(it)) return;
      if (it.confirm || ewCore(it)) { state.ewConfirm = it.id; return; }
      ewStart(it);
    },
    'ew-go': (t) => { const it = ewItems().find(i => i.id === t.dataset.id); state.ewConfirm = null; if (it && !ewBusy() && !ewHeld(it)) ewStart(it, true); },
    // "Update the safe ones (N)": confirm (the exact list) -> otherUpdateMany -> rows stream one by one
    'ew-bulk': (t) => {
      if (ewBusy()) return;
      const ids = ewGroupRows(t.dataset.group, state.view === 'updates' ? state.query.trim().toLowerCase() : '').filter(ewSafe).map(i => i.id);
      if (!ids.length) return;
      state.ewBulkAsk = { group: t.dataset.group, ids }; state.modal = 'ew-bulk'; state.ewConfirm = null;
    },
    'ew-bulk-cancel': () => { state.modal = null; state.ewBulkAsk = null; },
    'ew-bulk-go': () => {
      const a = state.ewBulkAsk;
      if (!a) return;
      const ids = a.ids.filter(id => !(a.off || []).includes(id));
      if (!ids.length) return;
      state.modal = null; state.ewBulkAsk = null;
      if (ewBusy()) return;
      ids.forEach(id => { delete state.ewRuns[id]; });
      send({ cmd: 'otherUpdateMany', ids });
    },
    'ew-bulk-stop': () => { if (state.ewBatch && !state.ewBatch.stopping) { state.ewBatch.stopping = true; send({ cmd: 'otherStop' }); } },
    'ew-cancel': () => { state.ewConfirm = null; state.ewRestartAsk = null; },
    'ew-bulk-toggle': (t) => {
      const a = state.ewBulkAsk;
      if (!a) return;
      a.off = a.off || [];
      const i = a.off.indexOf(t.dataset.id);
      if (i >= 0) a.off.splice(i, 1); else a.off.push(t.dataset.id);
    },
    // Fix it on a failed row: otherFix -> claude -p with a tiny tool budget -> the result line
    'health-fix': (t) => {
      const id = t.dataset.id;
      if (!id || checkBusy() || (state.healthRun && state.healthRun.phase === 'running')) return;
      const c = ((state.health || {}).checks || []).find(x => x.id === id);
      state.healthRun = { id, phase: 'running', msg: c ? c.fix_label + '…' : 'Working…' };
      send({ cmd: 'healthFix', id });
    },
    'ew-password': (t) => {
      const it = ewItemById(t.dataset.id), r = it && state.ewRuns[it.id];
      if (!r || ewBusy()) return;
      state.ewRuns[it.id] = { id: it.id, kind: r.kind, pkg: r.pkg, phase: 'running', lines: [], msg: `Waiting for the password of ${it.machine_label || 'the other machine'}…`, pct: null };
      send({ cmd: 'otherPassword', id: it.id });
    },
    'ew-fix': (t) => {
      const it = ewItems().find(i => i.id === t.dataset.id);
      if (!it || ewBusy()) return;
      state.ewConfirm = null; state.ewRestartAsk = null;
      ewStartFix(it);
    },
    'ew-restart-ask': (t) => { if (!ewBusy()) { state.ewRestartAsk = t.dataset.id; state.ewConfirm = null; } },
    'ew-restart-go': (t) => {
      const it = ewItems().find(i => i.id === t.dataset.id);
      state.ewRestartAsk = null;
      if (!it || ewBusy()) return;
      state.ewHaRestart = { phase: 'running', msg: 'Restarting Home Assistant…' };
      send({ cmd: 'haRestart' });
    },
    // Remove (an unused HA add-on): confirm -> otherRemove -> the row streams, then goes
    'ew-remove': (t) => {
      const it = ewItems().find(i => i.id === t.dataset.id);
      const pkg = it && ewMachine(it) ? ewRemovables(it).find(p => ewPkgKey(p) === t.dataset.pkg) : null;
      if (!it || !(pkg || ewRemovable(it)) || ewBusy()) return;
      state.ewRemovePkg = pkg ? ewPkgKey(pkg) : null;
      state.ewRemoveAsk = it.id; state.modal = 'ew-remove'; state.ewConfirm = null;
    },
    'ew-remove-cancel': () => { state.modal = null; state.ewRemoveAsk = null; state.ewRemovePkg = null; },
    'ew-remove-go': (t) => {
      const it = ewItems().find(i => i.id === t.dataset.id);
      const pkg = state.ewRemovePkg;
      state.modal = null; state.ewRemoveAsk = null; state.ewRemovePkg = null;
      if (it && !ewBusy() && (ewMachine(it) ? ewRemovables(it).some(p => ewPkgKey(p) === pkg) : ewRemovable(it))) ewStartRemove(it, pkg);
    },
    'local-continue': () => localAnswer(true),
    'local-not-now': () => localAnswer(false),
    'ew-dismiss': (t) => { delete state.ewRuns[t.dataset.id]; },
    // ---- Other machines, redesigned (2026-12-27 r) ----
    'mg-changed': (t) => { const id = t.dataset.machine; state.mgChanged.has(id) ? state.mgChanged.delete(id) : state.mgChanged.add(id); },
    // the routine question (and its way back in "What changed"): the bridge writes the answer into
    // machines.json and pushes a fresh state, which is what redraws the group
    'mg-routine': (t) => {
      const id = t.dataset.machine;
      if (!id || state.mgRoutine) return;
      state.mgRoutine = id;
      send({ cmd: 'machineRoutine', id, on: t.dataset.on === '1' });
    },
    // "Keep it": remembered for this package on this machine; the fresh state names it under "Left alone"
    'mg-keep': (t) => {
      const id = t.dataset.machine, pkg = t.dataset.pkg;
      if (!id || !pkg || state.mgKeeping || ewBusy()) return;
      state.mgKeeping = id + '|' + pkg;
      send({ cmd: 'machineKeep', id, package: pkg });
    },
    'ew-copy': (t) => {
      const text = String(t.dataset.text || '').slice(0, 500);
      if (!text) return;
      send({ cmd: 'copyText', text });
      toast('Copied: ' + text, false, 2600);
    },
    'scroll-elsewhere': () => { setTimeout(() => { const n = document.querySelector('.ew-h'), l = document.getElementById('list') || document.querySelector('.empty-held'); if (n && l) l.scrollTop += n.getBoundingClientRect().top - l.getBoundingClientRect().top - 14; }, 0); },
    'scroll-held': () => { setTimeout(() => { const n = document.querySelector('.held-h'); if (n) n.scrollIntoView({ block: 'start' }); }, 0); },
    'held-done': () => { requestCheck(false); },
    'set-toggle': (t) => {
      const k = t.dataset.key;
      state.settings[k] = !state.settings[k];
      send({ cmd: 'setSetting', key: k, value: state.settings[k] });
    },
    // mock-only
    'sim-updates': () => { state.menuOpen = false; if (MOCK) mockShow(true); },
    'sim-empty': () => { state.menuOpen = false; if (MOCK) mockShow(false); },
    'toggle-steam': () => { state.menuOpen = false; if (MOCK) mockSteam(!flags().steam_running); },
  };

  function doctorBusy() { return !!(state.doctor && /working|fixing/.test(state.doctor.phase)); }
  function heldBusy() { return !!(state.held && state.held.phase !== 'result' && state.held.phase !== 'confirm'); }
  // "Check for updates" would null the apply/doctor record, and the next progress event
  // would rebuild a blank step list: refuse while anything is mid-flight.
  function checkBusy() {
    return state.view === 'applying' || (state.view === 'held' && heldBusy()) || (state.view === 'doctor' && doctorBusy())
      || (state.view === 'done' && runOn());   // another machine or Home Assistant still works
  }
  // Every path that asks the app for a fresh check goes through here, so the UI knows
  // the check is its own (see checkingIsStale). keepList: the list on screen is still
  // current (a re-check from the list), so it stays up with a progress bar; after an
  // apply or a trial it is not, and the skeleton shows until the collector reports.
  function requestCheck(keepList) {
    runSeen();
    state.apply = null; state.doctor = null; state.held = null;
    state.checkStartedAt = Date.now(); state.checkingSince = Date.now();
    state.checkingKey = String((state.doc && state.doc.generated_at) || '');   // the app's stub reuses this stamp
    state.staleCheck = false; state.checking = false;
    state.listStale = !keepList;
    if (keepList && allItems().length) { state.view = 'updates'; state.checking = true; }
    else state.view = 'loading';
    send({ cmd: 'refresh' });
  }

  function heldManual(cmd, ref, msg) {
    let h = state.held;
    if (h && h.verdict) return;            // the watcher already decided and is acting on it
    if (!h || h.ref !== ref) h = state.held = heldFromTrial(heldByRef(ref) || { ref });
    h.phase = 'working'; h.msg = msg; h.result = null; state.view = 'held';
    send({ cmd, ref });
  }

  document.addEventListener('click', (e) => {
    const t = e.target.closest('[data-action]');
    if (!t) { if (state.menuOpen && !e.target.closest('#menu')) { state.menuOpen = false; render(); } return; }
    if (t.tagName === 'SELECT') return;
    if (/^(close-modal|held-cancel|ew-bulk-cancel|ew-remove-cancel)$/.test(t.dataset.action) && t.classList.contains('backdrop') && e.target !== t) return;
    e.preventDefault(); e.stopPropagation();
    const fn = actions[t.dataset.action];
    if (!fn) return;
    try { fn(t, e); } catch (err) { console.error('[rivet] action "' + t.dataset.action + '" failed: ' + ((err && err.stack) || err)); }
    render();
  });
  document.addEventListener('change', (e) => {
    const t = e.target.closest('[data-action="set-interval"]');
    if (t) {
      const v = parseInt(t.value, 10);
      state.settings.check_interval_min = v;
      send({ cmd: 'setSetting', key: 'check_interval_min', value: v });
    }
  });
  el.search.addEventListener('input', () => { state.query = el.search.value; render(); });

  let gChord = 0;
  document.addEventListener('keydown', (e) => {
    const inField = /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
    if (e.key === 'Escape') {
      if (inField && document.activeElement === el.search) {
        if (el.search.value) { state.query = ''; el.search.value = ''; } else el.search.blur();
        render(); return;
      }
      if (state.localAsk) { localAnswer(false); return; }        // Esc = Not now: the bridge waits for an answer
      if (state.menuOpen) state.menuOpen = false;
      else if (state.modal) { if (state.modal === 'held-confirm') state.held = null; state.ewBulkAsk = null; state.ewRemoveAsk = null; state.modal = null; }
      else if (state.view === 'applying' && state.apply && state.apply.drawer) state.apply.drawer = false;
      render(); return;
    }
    if (inField) { if (e.key === 'Enter' && document.activeElement === el.search) el.search.blur(); return; }
    // two-key chords: g y = next look, g L = Preferences at the Look grid
    if (gChord && Date.now() - gChord < 1200 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      gChord = 0;
      if (e.key === 'y') { e.preventDefault(); nextLook(); render(); return; }
      if (e.key === 'L' || e.key === 'l') {
        e.preventDefault(); state.modal = 'settings'; state.menuOpen = false; render();
        const n = document.getElementById('set-look'); if (n) n.scrollIntoView({ block: 'start' });
        return;
      }
    }
    gChord = 0;
    if (e.key === 'g' && !e.ctrlKey && !e.metaKey && !e.altKey) { gChord = Date.now(); return; }
    if (e.key === '/') { e.preventDefault(); if (state.view === 'updates') { el.search.focus(); el.search.select(); } }
    else if (e.key === ',') { state.modal = 'settings'; render(); }
    else if ((e.key === 'r' || e.key === 'R') && !e.ctrlKey && !e.metaKey && !checkBusy()) { actions['check-now'](); render(); }
    else if ((e.key === 'Enter' || e.key === ' ') && e.target.classList && e.target.classList.contains('cb')) { e.preventDefault(); e.target.click(); }
  });

  /* ------------------------------------------------------------------ */
  /* Mock host (?mock=1): sample-state.json + a fake progress stream      */
  /* ------------------------------------------------------------------ */
  let mockDoc = null, mockTimers = [];
  const mockSettings = Object.assign({}, DEFAULT_SETTINGS);

  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function clearMockTimers() { mockTimers.forEach(clearTimeout); mockTimers = []; }
  function later(ms, fn) { mockTimers.push(setTimeout(fn, ms)); }

  function loadSample() {
    return fetch('sample-state.json', { cache: 'no-store' }).then(r => {
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return r.json();
    });
  }

  function mockShow(withUpdates) {
    if (!mockDoc) return;
    const d = clone(mockDoc);
    if (!withUpdates) {
      d.groups = d.groups.filter(g => g.id === 'held');
      d.summary = { total: 0, total_bytes: 0 };
      d.flags = { steam_running: d.flags.steam_running, kernel_pending: false, akmod_nvidia_pending: false, reboot_required: false, blocked_count: 0, security_count: 0 };
      d.host = Object.assign({}, d.host, { kernel_running: '7.2.5-200.fc44.x86_64' });
    }
    d.status = 'ok';
    state.apply = null;
    state.selected = new Set(); state._seen = new Map();
    receive({ type: 'state', state: d });
  }

  function mockSteam(running) {
    if (!mockDoc) return;
    mockDoc.flags.steam_running = running;
    let blocked = 0;
    for (const g of mockDoc.groups) for (const it of g.items) {
      if (it.source !== 'flatpak') continue;
      if (running) {
        it.blocked_by = 'steam_running'; it.badge = 'blocked'; it.risk = 'red'; it.selected_default = false;
      } else {
        it.blocked_by = null; it.badge = null; it.risk = 'yellow'; it.selected_default = true;
        it.verdict = it.verdict.replace(/Steam is using it now.*$/, 'Steam is closed, so it is safe to swap now.')
          .replace(/Same Steam conflict.*$/, 'Safe now that Steam is closed.')
          .replace(/Same Steam conflict\.$/, 'Safe now that Steam is closed.');
      }
      if (it.blocked_by) blocked++;
    }
    mockDoc.flags.blocked_count = blocked;
    receive({ type: 'state', state: clone(mockDoc) });
  }

  function mockProgress(ids, then) {
    clearMockTimers();
    const items = ids.map(byId).filter(Boolean);
    const steps = planSteps(ids);
    const ev = (o) => receive({ type: 'progress', event: Object.assign({ ts: new Date().toISOString(), pct: null, log: null, msg: null }, o) });
    let t = 0;
    const at = (ms, o) => { t += ms; later(t, () => ev(o)); };
    const total = items.reduce((s, i) => s + (i.size_bytes || 0), 0);

    at(200, { step: 'download', status: 'start', pct: 0, msg: `0 B of ${fmtBytes(total)}`, log: `Resolving ${ids.length} updates (dnf5, flatpak, fwupd)…` });
    items.forEach((it, i) => {
      const p = Math.round((i + 1) / items.length * 100);
      at(220, { step: 'download', status: 'progress', pct: p, msg: `${fmtBytes(total * p / 100)} of ${fmtBytes(total)}`, log: `Downloading ${it.ref} … done (${fmtBytes(it.size_bytes)})` });
    });
    at(300, { step: 'download', status: 'ok', pct: 100, msg: `${fmtBytes(total)} · done`, log: 'Verifying GPG signatures … ok' });

    if (steps.includes('install')) {
      const rpms = items.filter(i => i.source === 'dnf');
      at(300, { step: 'install', status: 'start', pct: 0, msg: 'Running transaction check', log: 'Running transaction check … ok' });
      rpms.forEach((it, i) => {
        at(260, { step: 'install', status: 'progress', pct: Math.round((i + 1) / rpms.length * 100), msg: `${i + 1} of ${rpms.length} packages`, log: `Installing : ${it.ref} [${i + 1}/${rpms.length}]` });
      });
      at(250, { step: 'install', status: 'ok', pct: 100, msg: `${rpms.length} packages · done`, log: 'Transaction complete' });
    }
    if (steps.includes('akmod')) {
      at(250, { step: 'akmod', status: 'start', pct: 0, msg: 'please wait, do not reboot yet', log: 'akmods: building NVIDIA 615.71.09 for kernel 7.2.5-200.fc44' });
      ['CC [M] nvidia/nv-frontend.o', 'CC [M] nvidia/nv-instance.o', 'CC [M] nvidia-drm/nvidia-drm-gem.o', 'CC [M] nvidia-modeset/nvidia-modeset-linux.o', 'LD [M] nvidia.ko nvidia-drm.ko nvidia-modeset.ko nvidia-uvm.ko', 'signing modules with the Machine Owner Key'].forEach((line, i, a) => {
        at(320, { step: 'akmod', status: 'progress', pct: Math.round((i + 1) / a.length * 100), msg: 'building', log: 'nvidia-kmod: ' + line });
      });
      at(300, { step: 'akmod', status: 'ok', pct: 100, msg: 'kmod-nvidia for 7.2.5 built and signed', log: 'akmods: kmod-nvidia-7.2.5-200.fc44.x86_64-615.71.09 installed' });
    }
    if (steps.includes('flatpak')) {
      const fps = items.filter(i => i.source === 'flatpak');
      at(250, { step: 'flatpak', status: 'start', pct: 0, msg: `${fps.length} refs`, log: 'flatpak: starting update' });
      fps.forEach((it, i) => at(300, { step: 'flatpak', status: 'progress', pct: Math.round((i + 1) / fps.length * 100), msg: it.display_name, log: `flatpak: deploying ${it.ref} … done` }));
      at(250, { step: 'flatpak', status: 'ok', pct: 100, msg: 'all refs deployed', log: 'flatpak: done' });
    }
    if (steps.includes('fwupd')) {
      at(250, { step: 'fwupd', status: 'start', pct: 0, msg: 'staging capsule', log: 'fwupd: writing dbx capsule' });
      at(500, { step: 'fwupd', status: 'ok', pct: 100, msg: 'scheduled for next boot', log: 'fwupd: dbx-20260707 scheduled for next boot' });
    }
    at(250, { step: 'verify', status: 'start', pct: 10, msg: 'boot entries, module signatures, deployments', log: 'Checking /boot/loader/entries … 7.2.5 present, default' });
    if (steps.includes('akmod')) at(350, { step: 'verify', status: 'progress', pct: 60, msg: 'modinfo nvidia', log: 'modinfo -k 7.2.5-200.fc44.x86_64 nvidia: 615.71.09, signed' });
    at(350, { step: 'verify', status: 'ok', pct: 100, msg: 'everything checks out', log: 'Verification complete' });
    at(300, {
      step: 'done', status: 'ok',
      reboot_required: items.some(i => i.requires_reboot),
      kmod_verified: steps.includes('akmod') ? true : null,
      summary: `Applied ${ids.length} updates (${fmtBytes(total)}).`,
    });
    if (then) later(t + 20, then);
  }

  // Held-back trial without a backend. ?heldfail=1 makes the watcher see the game die.
  function mockHeld(action, ref) {
    const it = (mockDoc && ((mockDoc.groups.find(g => g.id === 'held') || {}).items || []).find(i => i.ref === ref)) || {};
    const name = it.display_name || 'gamescope', from = (it.trial && it.trial.from_version) || it.from || '3.16.28';
    const to = (it.trial && it.trial.to_version) || it.to || '3.16.30', label = it.verify_label || 'the game';
    const held = { ref, display_name: name, label, from_version: from, to_version: to };
    const ev = (o) => receive({ type: 'held', event: Object.assign({ ts: new Date().toISOString(), pct: null, log: null, msg: null, held }, o) });
    const done = (result, summary, status) => {
      const g = mockDoc && mockDoc.groups.find(x => x.id === 'held');
      if (g && result === 'kept') g.items = g.items.filter(i => i.ref !== ref);
      if (g && result === 'rolled_back') g.items.forEach(i => { if (i.ref === ref) { i.hold_state = 'known_bad'; i.bad_versions = (i.bad_versions || []).concat([to]); delete i.trial; } });
      ev({ step: 'done', status: status || 'ok', summary, msg: summary, held: Object.assign({}, held, { action, result }) });
    };
    let t = 0; const at = (ms, fn) => { t += ms; later(t, fn); };
    const fail = params.get('heldfail') === '1';
    if (action === 'try') {
      at(300, () => ev({ step: 'trial', status: 'start', pct: 0, msg: `Checking ${name}…` }));
      at(700, () => ev({ step: 'trial', status: 'progress', pct: 10, msg: `Removing the pin on ${name}…` }));
      at(900, () => ev({ step: 'trial', status: 'progress', pct: 30, msg: `Updating ${name} to ${to}…` }));
      at(1200, () => done('awaiting_verify', `${name} ${to} is installed. Now launch ${label}. I'm watching.`));
    } else if (action === 'verify') {
      at(200, () => ev({ step: 'watch', status: 'start', pct: 0, msg: `Waiting for you to launch ${label}…` }));
      at(3000, () => ev({ step: 'watch', status: 'progress', pct: 1, msg: `${label} is running…` }));
      if (fail) {
        at(1500, () => ev({ step: 'watch', status: 'fail', verdict: 'fail', msg: `${name} ${to} failed: the journal says: Failed to get Xwayland server id. Rolling back…` }));
        at(1500, () => done('rolled_back', `Rolled back to ${from} and pinned again. ${to} is marked bad.`));
      } else {
        [10, 25, 40, 55, 70].forEach(sec => at(1100, () => ev({ step: 'watch', status: 'progress', pct: Math.round(sec / 75 * 100), msg: `${label} is running, ${sec} s…` })));
        at(1100, () => ev({ step: 'watch', status: 'ok', verdict: 'ok', pct: 100, msg: `${label} stayed up for 75 s. Keeping ${name} ${to}.` }));
        at(900, () => done('kept', `${name} ${to} kept. Pin removed.`));
      }
    } else if (action === 'keep') {
      at(700, () => done('kept', `${name} ${to} kept. Pin removed.`));
    } else {
      at(900, () => done('rolled_back', `Rolled back to ${from} and pinned again. ${to} is marked bad.`));
    }
  }

  // "Fix it" without a backend: the 2026-09-22 story (kernel never installed).
  function mockDoctor(mode) {
    const ev = (o) => receive({ type: 'doctor', mode, event: Object.assign({ ts: new Date().toISOString(), pct: null, log: null, msg: null }, o) });
    let t = 0; const at = (ms, o) => { t += ms; later(t, () => ev(o)); };
    if (mode === 'diagnose') {
      at(100, { step: 'doctor', status: 'start', pct: 0, msg: 'Looking into what happened…' });
      at(400, { step: 'doctor', status: 'progress', pct: 12, msg: 'Collecting evidence: last rivet-apply run…' });
      at(500, { step: 'doctor', status: 'progress', pct: 30, msg: 'Looking into it…', log: '$ claude -p --model opus (read-only tools)' });
      at(900, { step: 'doctor', status: 'progress', pct: 36, msg: 'Checking: Which kernels does rpm know about?', log: '$ rpm -q kernel-core' });
      at(300, { step: 'doctor', status: 'progress', log: '  kernel-core-7.2.5-200.fc44.x86_64' });
      at(700, { step: 'doctor', status: 'progress', pct: 45, msg: 'Checking: NVIDIA modules per kernel', log: '$ ls /lib/modules/*/extra/nvidia/' });
      at(600, { step: 'doctor', status: 'progress', log: '(not allowed, read-only mode: sudo dnf5 makecache)' });
      at(800, { step: 'doctor', status: 'progress', pct: 70, msg: 'Checking: what dnf offers now', log: "$ dnf5 -q check-upgrade 'kernel*'" });
      at(900, { step: 'doctor', status: 'ok', pct: 100, msg: 'The new kernel was never installed, so nothing is broken', log: '4 checks, 9 turns, 41s' });
      at(100, { step: 'done', status: 'ok', pct: 100, summary: 'The new kernel was never installed, so nothing is broken', fix_path: '/mock/doctor/last.json', log_path: '~/.local/state/rivet/logs/doctor.log',
        diagnosis: {
          headline: 'The new kernel was never installed, so nothing is broken',
          what_happened: "Rivet asked dnf to install kernel 7.2.6, but dnf's own package index was three hours older than the checker's and did not know that version yet, so it installed nothing. Rivet then waited ten minutes for an NVIDIA module build for a kernel that is not on the disk. The running kernel 7.2.5 still has its NVIDIA module.",
          severity: 'attention', confidence: 'high',
          reboot: { safe: 'yes', why: 'Nothing changed: 7.2.5 boots with its verified NVIDIA module.' },
          fix: { available: true, title: 'Refresh dnf and install the kernel', explanation: 'Refresh the package index, install the 12 packages Rivet meant to install, then build the NVIDIA module for the new kernel.',
            commands: ['sudo dnf5 -y --refresh upgrade kernel kernel-core kernel-modules kernel-modules-core kernel-modules-extra kernel-devel kernel-devel-matched kernel-tools kernel-tools-libs python3-perf selinux-policy selinux-policy-targeted', 'sudo akmods --kernels 7.2.6-200.fc44.x86_64'],
            needs_root: true, risk: 'low', reversible: 'The old kernel stays installed and selectable at boot.' },
          after_fix: { verify_commands: ['rpm -q kernel-core-7.2.6-200.fc44.x86_64', 'modinfo -k 7.2.6-200.fc44.x86_64 nvidia'], expect: 'kernel-core 7.2.6 is installed and its NVIDIA module loads.' },
          evidence: ["apply.log: '0 package(s) in the transaction. Nothing left to do.' right after 'Preparing 12 package(s)'", 'rpm -q kernel-core: 7.1.10, 7.2.4, 7.2.5 -- no 7.2.6', 'dnf5daemon-server cache revision 1789950156 (20:01) vs user cache 1790036627 (23:05)'],
          _meta: { model: 'opus', checks: 4, turns: 9, duration_ms: 41000 },
        } });
      return;
    }
    at(100, { step: 'fix', status: 'start', pct: 0, msg: 'Running: Refresh dnf and install the kernel' });
    at(250, { step: 'fix', status: 'progress', msg: 'Asking for permission to run step 1 as root (face or password)…' });
    at(300, { step: 'fix', status: 'progress', pct: 0, msg: 'Step 1 of 2: sudo dnf5 -y --refresh upgrade kernel …', log: '$ dnf5 -y --refresh upgrade kernel kernel-core …' });
    at(900, { step: 'fix', status: 'progress', log: 'Upgrading kernel-core-0:7.2.6-200.fc44.x86_64' });
    at(900, { step: 'fix', status: 'progress', log: 'Complete!' });
    at(400, { step: 'fix', status: 'progress', pct: 50, msg: 'Step 2 of 2: sudo akmods --kernels 7.2.6-200.fc44.x86_64', log: '$ akmods --kernels 7.2.6-200.fc44.x86_64' });
    at(1200, { step: 'fix', status: 'progress', log: 'Building and installing nvidia-kmod  [  OK  ]' });
    at(300, { step: 'fix', status: 'ok', pct: 100, msg: '2 of 2 step(s) ran without errors.' });
    at(300, { step: 'verify', status: 'start', pct: 0, msg: 'Checking that it worked…' });
    at(500, { step: 'verify', status: 'progress', pct: 0, msg: 'rpm -q kernel-core-7.2.6-200.fc44.x86_64', log: '$ rpm -q kernel-core-7.2.6-200.fc44.x86_64' });
    at(500, { step: 'verify', status: 'ok', pct: 100, msg: 'kernel-core 7.2.6 is installed and its NVIDIA module loads.' });
    at(200, { step: 'done', status: 'ok', pct: 100, summary: 'Fixed: Refresh dnf and install the kernel.', results: { ran: 2, planned: 2 } });
  }

  // Other software's Update without a backend: a short canned stream, nothing changes
  function mockOther(id, then) {
    const it = ewItems().find(i => i.id === id) || { name: id };
    const ev = (o) => receive({ type: 'other', event: Object.assign({ other_id: id, pct: null, log: null, msg: null }, o) });
    let t = 0; const at = (ms, o) => { t += ms; later(t, () => ev(o)); };
    if (ewCore(it)) {         // HA core (2026-11-10): config check, backup, the expected restart
      at(150, { step: 'other', status: 'start', pct: 0, msg: 'Checking Home Assistant’s configuration first… (mock)', log: 'POST /api/config/core/check_config' });
      at(500, { step: 'other', status: 'progress', pct: 12, msg: `Asking Home Assistant to install ${it.latest}… (mock)`, log: `POST /api/services/update/install {"entity_id": "${it.entity_id || ''}", "backup": true}` });
      at(600, { step: 'other', status: 'progress', pct: 40, msg: 'Home Assistant is restarting, this is expected. Rivet waits for it (up to 30 min)… (mock)' });
      at(1500, { step: 'other', status: 'progress', pct: 70, msg: 'Home Assistant answers again and is starting (starting)… (mock)' });
      at(600, { step: 'done', status: 'ok', summary: `Home Assistant is now ${it.latest} and running. (mock: nothing ran)`,
        other: { id, result: 'installed', item: Object.assign({}, it, { status: 'updated', installed: it.latest, action: null, confirm: false }) } });
      if (then) later(t + 300, then);
      return;
    }
    at(150, { step: 'other', status: 'start', pct: 0, msg: `Updating ${it.name}…`, log: it.command ? '$ ' + it.command : `POST /api/services/update/install {"entity_id": "${it.entity_id || ''}"}` });
    at(500, { step: 'other', status: 'progress', msg: 'changed 1 package in 2s (mock)', log: 'changed 1 package in 2s (mock)' });
    at(400, { step: 'done', status: 'ok', summary: `${it.name} is now ${it.latest || '?'}. (mock: nothing ran)`,
      other: { id, result: 'updated', item: Object.assign({}, it, { status: 'updated', installed: it.latest, action: null, confirm: false }) } });
    if (then) later(t + 300, then);
  }

  // A run without a backend (2026-12-30): places side by side, mockOther per row, like Bridge._run_begin
  function mockRun(items, ids, ticked) {
    const lanes = [], place = (id) => { const it = ewItemById(id) || {}; return !ticked ? 'pc' : ewLocal(it) ? 'local' : ewMachine(it) ? 'm:' + it.machine : it.source === 'ha' ? 'ha' : 'pc'; };
    const lane = (id, it) => { let l = lanes.find(x => x.id === id); if (!l) { l = { id, kind: /^m:/.test(id) ? 'machine' : id, label: id === 'ha' ? 'Home Assistant' : id === 'pc' || id === 'local' ? 'This PC' : (it && it.machine_label) || id.slice(2), ids: [], now: null, over: false, ran: [], refused: [], skipped: [], held: [], left: [], done: [] }; lanes.push(l); } return l; };
    if (items.length) lane('pc').now = '_system';
    ids.forEach(id => lane(place(id), ewItemById(id)).ids.push(id));
    const run = mockBatch = { id: Date.now(), phase: 'running', ticked, items, ids, stop: false, restart: null, lanes };
    const say = () => receive({ type: 'run', run: clone(run) });
    const next = (l) => {
      l.done = l.ran.slice(); l.now = run.stop ? null : l.ids[l.ran.length] || null;
      if (l.now) { const id = l.now; l.ran.push(id); say(); mockOther(id, () => next(l)); return; }
      l.over = true; l.left = l.ids.slice(l.ran.length);
      const local = lanes.find(x => x.kind === 'local' && !x.over);
      if (lanes.every(x => x.over || x === local)) { if (local) { next(local); return; } run.phase = 'over'; mockBatch = null; }
      say();
      if (run.phase === 'over' && ids.length) receive({ type: 'other', event: { step: 'batch', status: 'done', batch: { ids, ticked, lanes, ran: [].concat(...lanes.map(x => x.ran)), refused: [], stopped: run.stop && lanes.some(x => x.left.length) } } });
    };
    say();
    if (items.length) mockProgress(items, () => next(lanes[0]));
    lanes.forEach(l => { if (!l.now && l.kind !== 'local') next(l); });
    if (lanes.length === 1 && lanes[0].kind === 'local') next(lanes[0]);
  }
  let mockBatch = null;
  // Remove without a backend: a short canned uninstall, then the row goes (nothing reaches HA)
  function mockRemove(id) {
    const it = ewItems().find(i => i.id === id) || { name: id };
    const ev = (o) => receive({ type: 'other', event: Object.assign({ other_id: id, pct: null, log: null, msg: null }, o) });
    if (it.source === 'machine') { later(600, () => ev({ step: 'done', status: 'ok', summary: 'Removed. (mock: nothing ran)', other: { id, result: 'removed', item: it } })); return; }
    later(300, () => ev({ step: 'other', status: 'progress', msg: `Uninstalling ${it.name}… (mock)`, log: `supervisor/api POST /addons/${it.addon_slug}/uninstall` }));
    later(900, () => ev({ step: 'done', status: 'ok', summary: `${it.name} was uninstalled from Home Assistant. (mock: nothing ran)`, other: { id, result: 'removed', item: null, removed: true } }));
  }

  const mockVersion = { text: '0.2.0.73 (mock)', started_at: new Date().toISOString(), disk: null, queued: false };
  // change the sample document like the backend would, then push it as the fresh state
  function mockMachines(change) {
    if (!mockDoc) return;
    change(mockDoc);
    const d = clone(state.doc || mockDoc);
    change(d);
    later(250, () => receive({ type: 'state', state: d }));
  }
  function mockHandle(msg) {
    switch (msg.cmd) {
      case 'ready':
        receive({ type: 'settings', settings: mockSettings });
        if (params.get('newer')) mockVersion.disk = { text: '0.2.0.78 (4889aa9)', newer: true };
        receive({ type: 'version', version: clone(mockVersion) });
        loadSample().then(d => {
          mockDoc = d;
          receive({ type: 'state', state: clone(d) });
        }).catch(err => {
          receive({ type: 'error', msg: 'Mock mode could not load sample-state.json (' + err.message + '). Serve this directory over HTTP: python3 -m http.server' });
        });
        break;
      case 'refresh':
        if (!mockDoc) { loadSample().then(d => { mockDoc = d; mockHandle({ cmd: 'refresh' }); }); return; }
        receive({ type: 'state', state: Object.assign(clone(mockDoc), { status: 'checking' }) });
        later(1400, () => {
          const d = clone(mockDoc);
          d.status = 'ok';
          d.checked_at = d.generated_at = new Date().toISOString();
          receive({ type: 'state', state: d });
        });
        break;
      case 'apply': mockRun(msg.items || [], (msg.then || []).filter(id => ewTickable(ewItemById(id))), true); break;
      case 'fixIt': mockDoctor('diagnose'); break;
      case 'runFix': mockDoctor('run'); break;
      case 'tryHeld': mockHeld('try', msg.ref); break;
      case 'verifyHeld': mockHeld('verify', msg.ref); break;
      case 'keepHeld': clearMockTimers(); mockHeld('keep', msg.ref); break;
      case 'rollbackHeld': clearMockTimers(); mockHeld('rollback', msg.ref); break;
      case 'quitSteam': later(700, () => { mockSteam(false); receive({ type: 'steam', event: { reason: 'quit', steam_running: false, changed: true, wrote: true, skipped: null, waited_ms: 300 } }); }); break;
      case 'restart': later(1200, () => toast('(mock) logind Reboot(true) would be called here.', false, 3000)); break;
      case 'openUrl': window.open(msg.url, '_blank', 'noopener'); break;
      case 'otherUpdate': mockOther(msg.id); break;
      // like the bridge: the safe set, or for rows ticked for Update now (2026-11-10) any row-updatable one
      case 'otherUpdateMany': mockRun([], (msg.ids || []).filter(id => (msg.ticked ? ewTickable : ewSafe)(ewItemById(id) || {})), msg.ticked === true); break;
      case 'otherStop': if (mockBatch) mockBatch.stop = true; break;
      case 'otherRemove': mockRemove(msg.id); break;
      // 2026-12-27 r/s: the two answers the redesign sends; like the bridge, a fresh state is the reply
      case 'machineRoutine': mockMachines(d => { const m = ((d.elsewhere || {}).machines || []).find(x => x.id === msg.id); if (m) m.routine = msg.on === true ? 'on' : 'off'; }); break;
      case 'machineKeep': mockMachines(d => { for (const it of ((d.elsewhere || {}).items || [])) if (it.machine === msg.id) for (const p of (it.members || [])) if ((p.cask ? 'cask:' : 'formula:') + p.name === msg.package) { p.kept = true; delete p.remove; } }); break;
      case 'leftoverKeep': mockMachines(d => { const l = d.leftovers; if (!l) return;
        const inProgs = msg.on && (l.programs || []).some(m => m.id === msg.id);
        const [from, to] = inProgs ? [l.programs, l.kept] : msg.on ? [l.members, l.kept] : [l.kept, l.members], i = from.findIndex(m => m.id === msg.id);
        if (i >= 0) { const m = from.splice(i, 1)[0]; delete m.chosen; to.push(m); }
        l.count = l.members.length; l.size_bytes = l.members.reduce((n, m) => n + (m.size_bytes || 0), 0);
        l.summary = `${plural(l.count, 'package')} nothing needs any more (${fmtBytes(l.size_bytes)})`; }); break;
      case 'leftoverProgram': mockMachines(d => { const l = d.leftovers; if (!l) return;
        const [from, to] = msg.on ? [l.programs, l.members] : [l.members, l.programs], i = from.findIndex(m => m.id === msg.id);
        if (i >= 0) { const m = from.splice(i, 1)[0]; if (msg.on) m.chosen = true; else delete m.chosen; to.push(m); }
        l.count = l.members.length; l.size_bytes = l.members.reduce((n, m) => n + (m.size_bytes || 0), 0);
        l.summary = `${plural(l.count, 'package')} nothing needs any more (${fmtBytes(l.size_bytes)})`; }); break;
      case 'restartApp': later(300, () => { if (mockVersion.disk) { mockVersion.queued = msg.when_done === true && !!restartWait(); receive({ type: 'version', version: clone(mockVersion) }); if (!mockVersion.queued) toast('(mock) Rivet would restart here.', false, 3000); } }); break;
      case 'restartCancel': mockVersion.queued = false; receive({ type: 'version', version: clone(mockVersion) }); break;
      case 'otherFix': later(1200, () => receive({ type: 'other', event: { other_id: msg.id, step: 'done', status: 'ok', summary: 'Fixed: Home Assistant needed a restart to load it (mock: nothing ran).', other: { id: msg.id, result: 'fixed', item: null } } })); break;
      case 'haRestart': later(1200, () => receive({ type: 'other', event: { other_id: 'ha:_restart', step: 'done', status: 'ok', summary: 'Restarted Home Assistant. (mock)', other: { id: 'ha:_restart', result: 'restarted', items: [] } } })); break;
      case 'copyText': try { navigator.clipboard.writeText(msg.text).catch(() => {}); } catch (e) { /* no clipboard in this browser */ } break;
      case 'setSetting': mockSettings[msg.key] = msg.value; receive({ type: 'settings', settings: mockSettings }); break;
      default: break;
    }
  }

  /* ------------------------------------------------------------------ */
  /* Boot                                                                */
  /* ------------------------------------------------------------------ */
  const early = (window.rivet && window.rivet._q) || [];
  window.rivet = { receive, state, render, send, config, views: VIEWS };
  render();
  send({ cmd: 'ready' });
  early.forEach(receive);

  // ?q= and ?expand= are screenshot-QA conveniences in mock mode
  if (MOCK && (params.get('q') || params.get('expand') || params.get('bulk'))) {
    document.documentElement.classList.add('no-anim');
    const tq = setInterval(() => {
      if (!state.doc) return;
      clearInterval(tq);
      if (params.get('q')) { state.query = params.get('q'); el.search.value = state.query; }
      // ids of Other-software rows open those rows' details too
      if (params.get('expand')) params.get('expand').split(',').forEach(id => { state.expanded.add(id); if (ewItems().some(i => i.id === id)) state.ewOpen.add(id); });
      if (params.get('bulk')) { const b = document.querySelector(`[data-action="ew-bulk"][data-group="${params.get('bulk')}"]`); if (b) b.click(); }
      render();
    }, 60);
  }

  // ?view=applying|done in mock mode: jump straight there (for screenshot QA)
  if (MOCK && params.get('view')) {
    const want = params.get('view');
    // deterministic screenshots: no fade/spin animations mid-capture
    document.documentElement.classList.add('no-anim');
    const tries = setInterval(() => {
      if (!state.doc || !state.doc.groups.length) return;
      clearInterval(tries);
      if (want === 'applying' || want === 'done') {
        const ids = [...state.selected];
        state.apply = newApply(ids);
        state.view = 'applying';
        render();
        mockProgress(ids);
        if (want === 'applying') {
          // stop the stream partway so the screenshot catches a mid-run frame
          later(2600, clearMockTimers);
        }
      } else if (want === 'loading') {
        requestCheck(false); render();
      } else if (want === 'empty') { mockShow(false); }
      else if (want === 'clean') { mockDoc.groups = []; if (mockDoc.elsewhere) mockDoc.elsewhere.items = []; mockShow(false); }
      else if (want === 'settings') { state.modal = 'settings'; render(); }
    }, 60);
  }
})();
