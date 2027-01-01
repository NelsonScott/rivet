/* Driver for qa-e2e.sh, the Other software scenarios. Runs inside the real WebKit page; every
 * button reaches qa/fake-apply.py (nothing real runs). SCENARIO picks the story:
 *   other       (alias elsewhere) the section on the updates screen: groups This PC / Home
 *               Assistant / Containers in that order, severity sort, one-line rows with badges
 *               only (no dot), one hint at most, Remove on the unused add-on; then the buttons:
 *               Update (ruff), a major with the in-row confirm (pnpm), Install in HA (Samba share),
 *               a failing pull (nginx), Copy from the details; then the "nothing pending" screen
 *               (status strip, one Check now) and the truly empty one (trimmed hero). 2026-10-31 c.
 *   other-row   a row collapsed and expanded (details behind the chevron), light + dark.
 *   other-bulk  "Update the safe ones (N)": the confirmation lists exactly the safe rows (never a
 *               major, a warning, HA OS or firmware), Cancel runs nothing, a run streams row by
 *               row with the rest queued, Stop after this one drops the rest. Light + dark.
 *   other-remove Remove on the unused add-on (Matter Server, 2026-11-01): the confirmation (name,
 *               "Nothing in Home Assistant uses it", what happens, Cancel / Remove), Cancel runs
 *               nothing, the first Remove fails (fake-apply's live re-check says no) with the reason
 *               and an Open in Home Assistant fallback, the second removes it and the row goes,
 *               also after the state.json push. qa-e2e.sh checks the bridge ran --other-remove.
 *   other-machines-apply (2026-12-27 b) the same machines with "apply": true, the REAL rivet-apply through
 *                   fixtures/fake_ssh.py: Update and a checkbox on the Mac's Homebrew row (Tailscale updates itself there: no row), the
 *                   confirmation with the exact remote commands, a Homebrew run macOS half refuses (amber,
 *                   "needs you at MacBook"), the NAS on hold while
 *                   this PC is unwell and, once that is fixed, an apt run that leaves a failed unit
 *                   ("Updated, but ...", yellow, nothing repaired). 2026-12-27 e: the Homebrew run leaves the two
 *                   packages of the first real run (one disabled, one whose installer wants the password), and
 *                   Check now shows it still knows which and why. h: the one that wants the password keeps its
 *                   Update, which asks for it (driver-password.js runs that part).
 *   other-machines-tailscale (2026-12-27 f) a Mac whose Tailscale does not update itself: the row's one
 *               button turns that on, the row goes; still gone at the next check; behind for 15 days
 *               it is back, yellow, and says so. Light + dark.
 *   other-machines-page (2026-12-27 r) the redesigned page's own parts through the REAL bridge and backend
 *               (the fixtures of other-machines-routine): the consent row and its answer, a check that starts
 *               a routine run (working), "What changed" afterwards, Keep it, the way back, and a Homebrew row
 *               that holds only kept packages. Light + dark.
 *   other-machines (2026-12-27) Other machines, read-only: one group per machine after the built-in
 *               ones, each with its status line; rows coloured by risk with a one-line reason; Homebrew
 *               as ONE row with its packages in the details; a machine that patches itself shows
 *               "Nothing waiting."; one that is off keeps its last rows ("as of"); a refused key is a
 *               failed check. No row there has Update, Install or a checkbox. Light + dark.
 *   other-real  look only: THIS box's real state.json, never presses a button.
 *   other-fix   (2026-11-01) containers OFF (the default): no Containers section, no podman row,
 *               the Preferences toggle; then Alexa Media Player fails the way it did on 2026-11-01,
 *               the row shows the reason and Fix it, Fix it runs the REAL backend (canned evidence,
 *               qa/fake-claude.py) and its "Fixed: …" line lands in the row. qa-e2e.sh checks the
 *               claude command line and apply.log.
 * other / other-row / other-bulk run with show_containers on (qa-e2e.sh writes settings.json);
 * other-bulk's Home Assistant bulk (2026-11-01) leaves one row out with its checkbox and ends
 * with ONE Home Assistant restart for the integration.
 * Prints [QA] lines; "DRIVER DONE" when every check passed, "DRIVER FAILED" otherwise. */
(function () {
  const SC = typeof SCENARIO !== 'undefined' ? SCENARIO : 'other';
  const log = (m) => console.log('[QA] ' + SC + ': ' + m);
  const q = (s) => document.querySelector(s);
  const qa = (s) => [...document.querySelectorAll(s)];
  const click = (s) => { const e = q(s); if (e) e.click(); return !!e; };
  const txt = (s, root) => (((root || document).querySelector(s) || {}).textContent || '').replace(/\s+/g, ' ').trim();
  const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
  const shot = (name) => post({ cmd: 'qaShot', name });
  const theme = () => document.documentElement.getAttribute('data-theme');
  const st = () => window.rivet.state;
  const row = (id) => q(`.ew-row[data-id="${id}"]`);
  const runOf = (id) => q(`.ew-run[data-id="${id}"]`);
  const lister = () => q('#list') || q('.empty-held');
  const scrollTo = (el, off) => { const l = lister(); if (el && l) l.scrollTop += el.getBoundingClientRect().top - l.getBoundingClientRect().top - (off == null ? 60 : off); };
  const btnText = (id) => txt('.ew-btn .btn', row(id));
  const SEV = { major: 0, minor: 1, patch: 2, unknown: 3 };
  let wait = 0, bad = 0, sel0 = -1, count0 = ''; const t0 = Date.now();
  const LIMIT_MS = SC === 'other' || SC === 'elsewhere' || SC === 'other-bulk' || SC === 'other-remove' || SC === 'other-fix' || /^other-machines-(apply|tailscale|remove|fix|page)$/.test(SC) ? 150000 : /^other-(tick|hacore|haos|hacs)/.test(SC) ? 110000 : 55000;
  const check = (cond, what) => { if (!cond) { bad++; log('CHECK FAILED: ' + what); } else log('ok: ' + what); };
  const steps = [];
  const then = (fn, w) => steps.push([fn, w || 3]);
  const until = (pred, what, fn) => steps.push([() => { if (!pred()) return 'again'; if (fn) fn(); }, 1, what]);
  const push = (mut) => { const d = JSON.parse(JSON.stringify(st().doc)); mut(d); window.rivet.receive({ type: 'state', state: d }); };
  const nothingPending = (d) => { d.groups = d.groups.filter(g => g.id === 'held'); d.summary = { total: 0, total_bytes: 0 }; };
  const toggleTheme = () => then(() => q('#theme-btn').click(), 4);
  const dumpRows = () => qa('.ew-row').forEach(r => log('  row: [' + (r.closest('.ew-group') || {}).dataset?.group + '] ' + (txt('.src', r) ? '[' + txt('.src', r) + '] ' : '')
    + txt('.name', r) + ' ' + txt('.ver', r) + ' {' + txt('.badge', r) + '} btn=' + (txt('.ew-btn .btn', r) || '-') + (txt('.ew-remove', r) ? ' +' + txt('.ew-remove', r) : '')
    + (txt('.ew-hint', r) ? '\n        hint: ' + txt('.ew-hint', r) : '')));

  // the shape every Other-software screen must have, whatever the data
  function shapeChecks(doc) {
    const items = ((doc.elsewhere && doc.elsewhere.items) || []).filter(i => st().settings.show_containers || i.source !== 'podman');
    const groups = qa('.ew-group').map(g => g.dataset.group);
    check(st().settings.show_containers || (!groups.includes('containers') && !q('.ew-row[data-id^="podman:"]')), 'containers off: no Containers section, no podman row');
    // Other machines (2026-12-27): one group per machine, after the built-in ones, in config order
    const builtin = groups.filter(g => !/^m:/.test(g)), mach = groups.filter(g => /^m:/.test(g));
    check(builtin.join(',') === ['pc', 'ha', 'containers'].filter(g => groups.includes(g)).join(','), 'groups in the order This PC, Home Assistant, Containers (' + groups + ')');
    check(groups.join(',') === builtin.concat(mach).join(','), 'machine groups come after the built-in ones');
    const ms = (doc.elsewhere && doc.elsewhere.machines) || [];
    check(mach.filter(g => g !== 'm:').join(',') === ms.map(m => 'm:' + m.id).join(','), 'one group per machine, in the order of machines.json (' + mach + ')');
    check(qa('.ew-group:not(.machine) .ew-sub-t').filter(h => h.closest('.ew-group').dataset.group !== 'm:').every(h => /^(This PC|Home Assistant|Containers)\d+$/.test(txt('.ew-sub-t', h.parentNode))), 'each group has its sub-heading with a count');
    // the redesign (2026-12-27 r): a machine's rows are a dot, a name, one sentence and one button; no tag, no count
    check(qa('.ew-group.machine').every(g => !!txt('.ew-sub-t', g) && !/\d+$/.test(txt('.ew-sub-t', g)) && !g.querySelector('.ew-mnote') && !!g.querySelector('.ew-card').children.length), 'each machine has its name (no count) and a card that is never empty');
    check(qa('.ew-group.machine .badge, .ew-group.machine .ew-manual, .ew-group.machine .ew-run, .ew-group.machine .src').length === 0, 'no word tag, "needs you" label or result banner in a machine group');
    check(qa('.mg-row').every(r => r.querySelectorAll('.lead').length === 1 && r.querySelectorAll('.ew-btn .btn').length <= 1 && r.querySelectorAll('.ew-hint').length <= 1), 'a machine row: one dot, at most one sentence, at most one button');
    const bw = [...new Set(qa('.mg-row .ew-btn').map(e => Math.round(e.getBoundingClientRect().width) + '@' + Math.round(e.getBoundingClientRect().left)))];
    check(bw.length <= 1, 'the machine buttons are one column of one width (' + bw + ')');
    check(qa('.mg-row .ew-btn .btn').every(b => b.scrollWidth <= b.clientWidth + 1), 'no button label is cut off');
    check(qa('.ew-group.machine .foot p').every(p => !/undefined|null|NaN|\(\)|: \.|, \./.test(p.textContent)), 'the quiet lines are whole sentences');
    const lefts = [...new Set(qa('.ew-group.machine .ew-row .name').map(e => Math.round(e.getBoundingClientRect().left)))];
    check(lefts.length <= 1, 'the names in every machine group share one left edge (' + lefts + ')');
    // read-only unless its machine has "apply": true (2026-12-27 b): then Update and a checkbox, never Install
    const applies = (r) => (ms.find(m => 'm:' + m.id === r.closest('.ew-group').dataset.group) || {}).apply === true;
    check(qa('.ew-group[data-group^="m:"] .ew-row').every(r => applies(r) ? r.dataset.act !== 'ha_install'
      : !r.querySelector('.cb') && !r.querySelector('[data-action="ew-update"]') && !/^(update|ha_install)$/.test(r.dataset.act || '')), 'a machine without "apply": no Update, Install or checkbox on its rows');
    check(qa('.ew-group[data-group^="m:"] .ew-bulk').length === 0, 'no "Update the safe ones" on a machine');
    const own = items.filter(i => i.source !== 'machine');
    check(qa('.ew-row:not(.mg-row)').length === own.length, 'one row per item of this PC, Home Assistant and containers (' + qa('.ew-row:not(.mg-row)').length + '/' + own.length + ')');
    check(qa('.ew-row:not(.mg-row) .risk').length === 0, 'no severity dot on a row of this PC / Home Assistant');
    check(qa('.ew-row:not(.mg-row)').every(r => r.querySelectorAll('.badge').length === (r.dataset.status === 'rebuilt' ? 0 : 1)), 'every such row carries exactly one badge (a rebuilt image none)');
    // 2026-11-10: a checkbox on exactly the rows with Update / Install in HA (never Open, Copy,
    // a runbook, firmware Home Assistant only reports), none ticked by default
    // 2026-12-29: on another machine too, except a row on hold (its button is off) and Clean up; left of the dot
    const held = (r) => r.classList.contains('mg-row') && (/^Not now: /.test(txt('.ew-hint', r)) || txt('.ew-btn .btn', r) === 'Clean up');
    const tickable = (r) => !held(r) && r.dataset.status === 'ok' && /^(update|ha_install)$/.test(r.dataset.act) && !r.querySelector('.ew-manual');
    check(qa('.ew-row').every(r => !!r.querySelector('.cb[data-action="ew-tick"]') === tickable(r)), 'a checkbox on every Update / Install in HA row and on no other row');
    check(qa('.ew-row .cb.on').length === 0 && !st().ewTicked.size, 'no Other-software row starts ticked');
    const anyTick = !!q('.mg-row .cb');
    check(qa('.mg-row').every(r => /^(cb|cb-slot)( |$)/.test(r.firstElementChild.className) === anyTick), anyTick ? 'machine rows: a checkbox or its empty slot left of every dot' : 'no machine row can be ticked: no checkbox column');
    check(qa('.ew-row').every(r => !r.querySelector('.ew-what, .ew-used')), 'what it is / used by are not in the collapsed rows');
    check(qa('.ew-row:not(.mg-row)').every(r => r.querySelectorAll('.ew-hint').length <= 1 && (!r.querySelector('.ew-hint') || r.querySelector('.ew-hint').scrollHeight <= 22)), 'at most one hint per row, one line high');
    for (const g of qa('.ew-group')) {
      if (/^m:/.test(g.dataset.group)) continue;      // a machine's rows are in risk order (red, yellow, green)
      const ranks = [...g.querySelectorAll('.ew-row')].filter(r => r.dataset.status === 'ok').map(r => SEV[r.dataset.severity]);
      check(ranks.every((x, i) => !i || ranks[i - 1] <= x), g.dataset.group + ': stale rows sorted major, minor, patch, unknown (' + ranks + ')');
    }
    // containers (2026-11-01): versions, never digests; rebuilt = no badge, no button; data = no Update
    const pods = qa('.ew-group[data-group="containers"] .ew-row[data-status="ok"]');
    check(pods.every(r => /^(MAJOR|MINOR|PATCH|NEW VERSION)$/.test(txt('.badge', r))), 'podman rows use the same badge family');
    check(qa('.ew-row[data-id^="podman:"]').every(r => !/sha256|\b[0-9a-f]{12}\b/.test(txt('.ver', r))), 'no container row shows a digest');
    check(qa('.ew-row[data-id^="podman:"][data-status="rebuilt"]').every(r => !r.querySelector('.badge') && !r.querySelector('.ew-btn .btn') && !r.querySelector('.ew-hint')), 'a rebuilt image: no badge, no button, no hint');
    const items0 = (doc.elsewhere && doc.elsewhere.items) || [];
    check(items0.filter(i => i.source === 'podman' && i.stateful).every(i => !row(i.id) || !row(i.id).querySelector('[data-action="ew-update"]')), 'a container that holds data never has Update');
    check(!/elsewhere/i.test(document.body.innerText), 'the word "elsewhere" is not on the page');
  }

  if (SC === 'other' || SC === 'elsewhere') {
    then(() => {
      sel0 = st().selected.size; count0 = txt('[data-action="update-now"] .count');
      log('section="' + txt('.ew-h .group-title') + '" note="' + txt('.ew-note') + '" pointer="' + txt('.ew-link') + '"');
      dumpRows();
      check(/^OTHER SOFTWARE\d+$/.test(txt('.ew-h .group-title')), 'the section is called OTHER SOFTWARE');
      check(/^Outside dnf and Flatpak/.test(txt('.ew-note')), 'subtitle "Outside dnf and Flatpak"');
      check(/more in Other software/.test(txt('.ew-link')), 'the updates screen keeps the header pointer');
      const heldH = q('.held-h'), ewH = q('.ew-h');
      check(heldH && ewH && (ewH.compareDocumentPosition(heldH) & Node.DOCUMENT_POSITION_FOLLOWING), 'Held back comes last, after Other software');
      shapeChecks(st().doc);
      const inGroup = (g) => qa(`.ew-group[data-group="${g}"] .ew-row`).map(r => r.dataset.id);
      check(inGroup('pc').includes('npm:pnpm') && inGroup('pc').includes('cargo:_source') && inGroup('pc').includes('gnome-ext:tilingshell@ferrarodomenico.com'), 'npm, cargo and GNOME extensions are under This PC');
      check(inGroup('ha').length === 7 && inGroup('ha').every(id => /^ha:/.test(id)), 'every HA row is under Home Assistant');
      check(inGroup('containers').length === 6 && inGroup('containers').every(id => /^podman:/.test(id)), 'podman rows are under Containers');
      const P = (n) => 'podman:docker.io/' + n;
      check(btnText(P('library/couchdb:3')) === 'Open runbook ↗' && /runbooks\/notes-sync$/.test(row(P('library/couchdb:3')).querySelector('.ew-runbook').dataset.url), 'CouchDB (holds data, runbook known): Open runbook');
      check(txt('.ver', row(P('library/couchdb:3'))) === '3.5.2.1 → 3.5.3' && txt('.badge', row(P('library/couchdb:3'))) === 'PATCH', 'CouchDB shows versions: 3.5.2.1 → 3.5.3, PATCH');
      check(txt('.ew-manual', row(P('library/ghost:5-alpine'))) === 'Manual: holds data, upgrade by hand' && !row(P('library/ghost:5-alpine')).querySelector('.ew-btn .btn'), 'Ghost (holds data, no runbook): the manual note as plain text');
      check(txt('.ver', row(P('library/redis:7.2'))) === '7.2.14' && !row(P('library/redis:7.2')).querySelector('.badge'), 'redis (rebuilt upstream): its version only, no badge');
      check(btnText(P('library/nginx:1.27')) === 'Update' && btnText(P('library/caddy:2')) === 'Update', 'stateless containers with a newer tag: Update');
      check(btnText(P('traefik/whoami:v1.10.1')) === 'Open ↗', 'a stateless container pinned to a tag: Open (the tags page)');
      check(/Major jump 9 → 12/.test(txt('.ew-hint', row('npm:pnpm'))) && row('npm:pnpm').querySelector('.ew-hint .ic'), 'pnpm shows its major-jump warning as a one-line hint');
      const matter = row('ha:update.matter_server_update');
      check(txt('.ew-hint', matter) === 'Nothing uses it; consider removing.', 'the unused add-on says "nothing uses it; consider removing"');
      const rm = matter.querySelector('.ew-remove');
      check(rm && txt('.ew-remove', matter) === 'Remove' && rm.dataset.action === 'ew-remove' && rm.classList.contains('ghost'), 'the unused add-on has a secondary Remove button');
      check(qa('.ew-remove').length === 1, 'only the unused add-on offers Remove');
      check(!row('ha:update.samba_share_update').querySelector('.ew-hint') && !row('uv:ruff').querySelector('.ew-hint'), 'rows with nothing to warn about are one line');
      check(btnText('npm:pnpm') === 'Update' && btnText('uv:ruff') === 'Update' && btnText('podman:docker.io/library/nginx:1.27') === 'Update', 'user-level rows get Update');
      check(btnText('ha:update.matter_server_update') === 'Install in HA' && btnText('ha:update.alexa_media_player_update') === 'Install in HA', 'add-ons and HACS integrations get Install in HA');
      check(btnText('ha:update.home_assistant_operating_system_update') === 'Install in HA' && btnText('ha:update.smart_plug_firmware') === 'Open in HA ↗', 'HA OS (2026-12-29): Install in HA; firmware Home Assistant only reports stays Open');
      check(btnText('ha:update.home_assistant_core_update') === 'Install in HA', 'HA core (2026-11-10): Install in HA, after its release check');
      check(btnText('gnome-ext:tilingshell@ferrarodomenico.com') === 'Open ↗', 'GNOME extensions stay Open');
      check(qa('.ew-row').some(r => r.dataset.status === 'failed' && /CHECK FAILED/.test(txt('.badge', r))), 'a failed collector says CHECK FAILED');
      check(qa('.ew-row').some(r => r.dataset.status === 'cant_check' && /CAN.T CHECK/.test(txt('.badge', r))), 'an AppImage says CAN’T CHECK');
      const bulk = (g) => txt(`.ew-group[data-group="${g}"] .ew-bulk`);
      check(bulk('pc') === 'Update the safe ones (2)' && bulk('ha') === 'Update the safe ones (3)' && bulk('containers') === 'Update the safe ones (2)', 'each group offers its safe ones; HA add-ons and integrations at any non-major bump (' + [bulk('pc'), bulk('ha'), bulk('containers')] + ')');
      check(/^Installing reboots the Home Assistant VM/.test(txt('.ew-hint', row('ha:update.home_assistant_operating_system_update'))), 'HA OS says in the row what installing costs');
      check(Number(txt('.summary .stat b')) === st().doc.summary.total, 'summary total unchanged by Other software');
      q('.ew-link').click();
    }, 4);
    then(() => { check(q('#list').scrollTop > 0, 'the header pointer scrolls to Other software'); shot('other-' + theme()); }, 8);
    toggleTheme();
    then(() => q('.ew-link').click(), 3);
    then(() => shot('other-' + theme()), 8);
    // --- Update, no confirm (ruff 0.13 -> 0.14)
    // 2026-12-22 "it flashes": an open details panel must not fade in again, and a spinner must
    // not restart, on the re-render each output line of a run causes (app.js holdStill)
    const flash = { renders: 0, faded: 0, spins: 0, spinReset: 0 };
    const flashMo = new MutationObserver(() => {
      const x = q('.ew-expand[data-id="npm:pnpm"]');
      if (x) { flash.renders++; if (parseFloat(getComputedStyle(x).opacity) < 0.99) flash.faded++; }
      const s = q('.ew-run .spin'), a = s && s.getAnimations ? s.getAnimations()[0] : null;
      if (a) { flash.spins++; if (a.currentTime < 1000) flash.spinReset++; }
    });
    then(() => { row('npm:pnpm').click(); }, 2);
    then(() => {
      check(!!q('.ew-expand[data-id="npm:pnpm"]'), 'pnpm details open before the ruff run');
      flashMo.observe(q('#main'), { childList: true, subtree: true });      // 2026-12-30: the list itself stays, what is in it is new
      log('Update on ruff'); row('uv:ruff').querySelector('[data-action="ew-update"]').click();
    }, 1);
    until(() => runOf('uv:ruff'), 'the run panel opens', () => {
      check(qa('.ew-row [data-action="ew-update"]:disabled').length > 0, 'other Update buttons are disabled while one runs');
      check(qa('.ew-bulk:disabled').length === qa('.ew-bulk').length, 'the bulk buttons are disabled while one runs');
    });
    until(() => runOf('uv:ruff') && runOf('uv:ruff').classList.contains('ok'), 'ruff finishes', () => {
      log('ruff done: "' + txt('.st', runOf('uv:ruff')) + '" badge=' + txt('.badge', row('uv:ruff')) + ' ver="' + txt('.ver', row('uv:ruff')) + '"');
      check(txt('.badge', row('uv:ruff')) === 'UPDATED' && /now 0\.14\.1/.test(txt('.ver', row('uv:ruff'))), 'the row refreshes: UPDATED, now 0.14.1');
      check(!row('uv:ruff').querySelector('[data-action="ew-update"]'), 'no Update button after it ran');
      check(st().selected.size === sel0 && txt('[data-action="update-now"] .count') === count0, 'the dnf selection is untouched');
      flashMo.disconnect();
      log('flash: ' + JSON.stringify(flash));
      check(flash.renders >= 3 && flash.faded === 0, 'the open details panel never fades in again during the run (' + flash.faded + ' of ' + flash.renders + ' re-renders)');
      check(flash.spins >= 2 && flash.spinReset === 0, 'the run spinner never restarts (' + flash.spinReset + ' of ' + flash.spins + ')');
      row('npm:pnpm').click();
    });
    // --- major bump: confirm in the row (pnpm 9 -> 12)
    then(() => { row('npm:pnpm').querySelector('[data-action="ew-update"]').click(); }, 2);
    then(() => {
      const c = q('.ew-confirm[data-id="npm:pnpm"]');
      check(!!c && !runOf('npm:pnpm'), 'a major bump asks first and runs nothing yet');
      check(/i -g --prefix ~\/.npm-global pnpm@latest/.test(txt('.cmd', c)), 'the confirm shows the exact command');
      check(/Website does not pin/.test(txt('.warn', c)) && !row('npm:pnpm').querySelector('.ew-hint'), 'the warning moves into the confirm (shown once)');
      scrollTo(row('npm:pnpm'));
    }, 2);
    then(() => shot('other-confirm-' + theme()), 8);
    then(() => q('.ew-confirm [data-action="ew-go"]').click(), 1);
    until(() => runOf('npm:pnpm') && runOf('npm:pnpm').classList.contains('ok'), 'pnpm finishes', () => check(!q('.ew-confirm'), 'the confirm closes once it runs'));
    // --- Install in HA (Samba share add-on)
    then(() => { row('ha:update.samba_share_update').querySelector('[data-action="ew-update"]').click(); }, 1);
    until(() => runOf('ha:update.samba_share_update') && /[1-9]\d*%/.test(txt('.st', runOf('ha:update.samba_share_update'))), 'HA progress streams', () => {
      scrollTo(row('ha:update.samba_share_update'));
      check(/update\/install/.test(txt('.ew-log', runOf('ha:update.samba_share_update'))), 'the HA call is shown');
      shot('other-running-' + theme());
    });
    until(() => runOf('ha:update.samba_share_update') && runOf('ha:update.samba_share_update').classList.contains('ok'), 'Samba share finishes');
    // --- a pull that fails (nginx)
    then(() => { row('podman:docker.io/library/nginx:1.27').querySelector('[data-action="ew-update"]').click(); }, 1);
    until(() => runOf('podman:docker.io/library/nginx:1.27') && runOf('podman:docker.io/library/nginx:1.27').classList.contains('fail'), 'nginx fails', () => {
      const r = runOf('podman:docker.io/library/nginx:1.27');
      check(/no such host/.test(txt('.st', r)) && !!r.querySelector('.ew-log'), 'a failure is red, says why and keeps the output');
      check(txt('.badge', row('podman:docker.io/library/nginx:1.27')) === 'PATCH', 'a failed row is still stale');
      scrollTo(row('podman:docker.io/library/nginx:1.27'));
    });
    then(() => shot('other-results-' + theme()), 8);
    // --- Copy from the details
    then(() => { row('npm:verdaccio').click(); }, 2);
    then(() => { const a = q('.ew-expand [data-action="ew-copy"]'); a.click(); }, 2);
    then(() => check(/^Copied: .*verdaccio@latest/.test(txt('.toast')), 'Copy the command shows a toast'), 1);
    // --- nothing pending in dnf/Flatpak/fwupd: the status strip, no hero
    then(() => push(nothingPending), 3);
    then(() => {
      const doc = st().doc, ew = doc.elsewhere.items;
      const stale = ew.filter(i => i.status === 'ok').length, held = doc.groups.find(g => g.id === 'held').items.length;
      const want = `Fedora and Flatpak: up to date · ${held} held back, 1 to try · ${stale} other updates · 1 check failed`;
      log('strip="' + txt('.status-strip .st-line') + '" sub="' + txt('.st-sub') + '"');
      check(st().view === 'empty' && !!q('.status-strip') && !q('main .hero'), 'nothing pending + rows below: a status strip, no hero');
      check(txt('.status-strip .st-line') === want, 'the strip reads as one sentence: "' + want + '"');
      const line = q('.st-line'), segs = qa('.st-line > *');
      check(segs.every(s => Math.abs(s.getBoundingClientRect().top - segs[0].getBoundingClientRect().top) < 4), 'the strip fits on one line at 1280 px');
      check(/^Kernel .* · Secure Boot on$/.test(txt('.st-sub')), 'the kernel / Secure Boot line is the quiet subline');
      check(q('.status-strip .glyph.ok') && txt('.status-strip .glyph') === '✓', 'green check: Fedora and Flatpak are clean');
      check(qa('main [data-action="check-now"]').length === 0 && qa('#header-actions [data-action="check-now"]').length === 1, 'one Check now, in the header');
      check(!q('#brand-sub .ew-link'), 'no second pointer in the header (the strip says it)');
      check(qa('.ew-row').length === ew.length && !!q('.held-row'), 'Held back and Other software rows are right under the strip');
      check(line.getBoundingClientRect().bottom < 140, 'the strip sits at the top of the page');
      q('.st-link[data-action="scroll-elsewhere"]').click();
    }, 3);
    then(() => { check(q('#list').scrollTop > 0, 'the "other updates" segment scrolls to its section'); q('#list').scrollTop = 0; }, 2);
    then(() => shot('strip-after-runs-' + theme()), 8);
    // --- no rows anywhere: the trimmed hero
    then(() => push(d => { d.groups = []; d.summary = { total: 0, total_bytes: 0 }; d.elsewhere.items = []; delete d.leftovers; }), 3);
    then(() => {
      log('empty: h1="' + txt('main h1') + '" p="' + txt('main .hero p') + '" fine="' + txt('main .hero .fine') + '"');
      check(!!q('.hero.trimmed') && txt('main h1') === 'You’re up to date' && !q('.status-strip'), 'nothing anywhere: the hero, trimmed');
      check(qa('main .hero .btn').length === 0 && qa('#header-actions [data-action="check-now"]').length === 1, 'the trimmed hero has no button; Check now stays in the header');
      check(q('.hero.trimmed .ring').getBoundingClientRect().height <= 64, 'the ring is the small one');
    }, 2);
    then(() => shot('empty-' + theme()), 8);
    toggleTheme();
    then(() => shot('empty-' + theme()), 8);
  }

  if (SC === 'other-row') {
    // the "nothing pending" screen untouched: the status strip over Held back + Other software
    then(() => push(nothingPending), 3);
    then(() => {
      check(!!q('.status-strip') && !q('main .hero') && /^Fedora and Flatpak: up to date · 2 held back, 1 to try · 17 other updates · 1 check failed$/.test(txt('.st-line')), 'the strip, as one sentence: "' + txt('.st-line') + '"');
      const strip = q('.status-strip').getBoundingClientRect(), h = q('#list .group-h').getBoundingClientRect();
      check(strip.height <= 80 && h.top - strip.bottom <= 44, 'compact: the first section starts right under the strip (' + Math.round(strip.height) + ' px, gap ' + Math.round(h.top - strip.bottom) + ')');
      shot('strip-' + theme());
    }, 8);
    toggleTheme();
    then(() => shot('strip-' + theme()), 8);
    then(() => { scrollTo(q('.ew-h'), 10); }, 2);
    then(() => {
      const r = row('npm:pnpm');
      log('collapsed pnpm: ' + Math.round(r.getBoundingClientRect().height) + ' px, hint="' + txt('.ew-hint', r) + '"');
      check(!q('.ew-expand') && r.getAttribute('aria-expanded') === 'false', 'rows start collapsed');
      check(r.getBoundingClientRect().height <= 72, 'a row with a hint is at most two short lines');
      check(row('uv:ruff').getBoundingClientRect().height <= 54, 'a row without a hint is one line');
      shot('row-collapsed-' + theme());
      r.querySelector('svg.chev').dispatchEvent(new MouseEvent('click', { bubbles: true }));   // the chevron opens it
    }, 8);
    then(() => {
      const r = row('npm:pnpm'), x = q('.ew-expand[data-id="npm:pnpm"]');
      log('expanded pnpm: "' + txt('.ew-about', x).slice(0, 160) + '…"');
      check(!!x && r.getAttribute('aria-expanded') === 'true' && r.classList.contains('open'), 'the chevron opens the details');
      check(/WHAT IT IS/.test(txt('h4', x)) && /JavaScript package manager/.test(txt('.ew-what', x)), 'details: what it is');
      check(/^USED BY ?Builds Website/i.test(txt('.ew-used', x)) && /~\/.npm-global/.test(txt('.ew-used', x)), 'details: used by and where');
      check(/Website does not pin pnpm.*stay on 9/.test(txt('.ew-warn', x)), 'details: the whole warning');
      check(!r.querySelector('.ew-hint'), 'the truncated hint is not repeated while open');
      check(/i -g --prefix ~\/.npm-global pnpm@latest/.test(txt('.notes', x)), 'details: the exact command');
    }, 2);
    then(() => shot('row-expanded-' + theme()), 8);
    toggleTheme();
    then(() => shot('row-expanded-' + theme()), 8);
    then(() => row('npm:pnpm').click(), 2);
    then(() => { check(!q('.ew-expand[data-id="npm:pnpm"]'), 'clicking the row again collapses it'); shot('row-collapsed-' + theme()); }, 8);
    then(() => { row('ha:update.matter_server_update').click(); }, 2);
    then(() => {
      const x = q('.ew-expand[data-id="ha:update.matter_server_update"]');
      log('expanded matter: "' + txt('.ew-about', x) + '"');
      check(/nothing uses it yet \(0 Matter entities\)/.test(txt('.ew-used', x)) && /Remove uninstalls it from Home Assistant after you confirm/.test(txt('.ew-about', x)), 'the unused add-on explains Remove');
      check(!!row('ha:update.matter_server_update').querySelector('.ew-remove'), 'Remove stays on the open row');
      scrollTo(row('ha:update.matter_server_update'));
    }, 2);
    then(() => shot('row-unused-' + theme()), 8);
    // containers (2026-11-01): a rebuilt image says so only in its details; CouchDB points at its runbook
    then(() => { row('ha:update.matter_server_update').click(); row('podman:docker.io/library/redis:7.2').click(); }, 2);
    then(() => {
      const x = q('.ew-expand[data-id="podman:docker.io/library/redis:7.2"]');
      log('expanded redis: "' + txt('.ew-about', x) + '" / "' + txt('.why p', x.children[1]) + '"');
      check(/Image rebuilt upstream \(same version\)/.test(txt('.ew-rebuilt', x)), 'rebuilt: one quiet line in the details');
      check(/Nothing to do/.test(x.textContent), 'and nothing to do');
      row('podman:docker.io/library/couchdb:3').click();
    }, 2);
    then(() => {
      const x = q('.ew-expand[data-id="podman:docker.io/library/couchdb:3"]');
      check(/holds data, so Rivet never updates it.*Notes sync/.test(x.textContent), 'CouchDB: holds data, upgrade by hand following the runbook');
      check(/release notes/.test(txt('.meta a', x)), 'CouchDB links its release notes');
      scrollTo(row('podman:docker.io/library/couchdb:3'));
    }, 2);
    then(() => shot('row-containers-' + theme()), 8);
  }

  if (SC === 'other-bulk') {
    const grp = (g) => q(`.ew-group[data-group="${g}"]`);
    const listIds = () => qa('.bulk-list li').map(li => li.dataset.id);
    then(() => push(nothingPending), 3);
    // the HA group: exactly the safe add-ons
    then(() => { grp('ha').querySelector('.ew-bulk').click(); }, 2);
    then(() => {
      log('ha confirm: "' + txt('.ew-bulk-modal .t') + '" ids=' + listIds());
      check(listIds().join(',') === 'ha:update.alexa_media_player_update,ha:update.mosquitto_broker_update,ha:update.samba_share_update', 'HA: the add-ons and the integration, Alexa minor included (never Matter 9.x, HA OS or firmware)');
      check(qa('.bulk-list .cmd').every(c => /^Home Assistant: update\.install update\./.test(txt('.cmd', c.parentNode))), 'each line says the exact HA call');
      check(qa('.bulk-list li .cb.on').length === 3 && txt('[data-action="ew-bulk-go"]') === 'Update 3', 'every row starts ticked: Update 3');
      check(/restarts once .* to load Alexa Media Player/.test(txt('.ew-bulk-restart')), 'it says Home Assistant restarts once for the integration');
      q('.confirm-actions [data-action="ew-bulk-cancel"]').click();
    }, 2);
    then(() => check(!q('.ew-bulk-modal') && !Object.keys(st().ewRuns).length, 'Not now closes it and runs nothing'), 1);
    // This PC: the patch releases only
    then(() => { grp('pc').querySelector('.ew-bulk').click(); }, 2);
    then(() => {
      log('pc confirm ids=' + listIds());
      check(listIds().join(',') === 'npm:verdaccio,pipx:httpie', 'This PC: verdaccio + httpie, never pnpm (major, warned) or ruff (minor)');
      check(qa('.bulk-list .cmd').map(c => txt('.cmd', c.parentNode)).join(' | ') === '$ ~/.nvm/versions/node/v26.12.1/bin/npm i -g --prefix ~/.npm-global verdaccio@latest | $ pipx upgrade httpie', 'each line shows the exact command');
      shot('bulk-confirm-pc-' + theme());
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    }, 8);
    then(() => check(!q('.ew-bulk-modal'), 'Escape closes the confirmation'), 1);
    // Containers: the two stateless pulls, one fails (fake-apply's nginx), confirmation shots light + dark
    then(() => { scrollTo(grp('containers'), 20); grp('containers').querySelector('.ew-bulk').click(); }, 2);
    then(() => {
      log('containers confirm: "' + txt('.ew-bulk-modal .confirm-text') + '" ids=' + listIds());
      check(listIds().join(',') === 'podman:docker.io/library/nginx:1.27,podman:docker.io/library/caddy:2', 'Containers: only the two stateless pulls (never CouchDB, Ghost, redis or a pinned tag)');
      check(/nothing is restarted/.test(txt('.ew-bulk-modal .confirm-text')), 'it says a pull restarts nothing');
      shot('bulk-confirm-' + theme());
    }, 8);
    toggleTheme();
    then(() => shot('bulk-confirm-' + theme()), 8);
    then(() => q('[data-action="ew-bulk-go"]').click(), 1);
    until(() => runOf('podman:docker.io/library/nginx:1.27') && q('.ew-bulk-run'), 'the bulk run starts', () => {
      log('running: group="' + txt('.ew-bulk-run') + '" queued=' + qa('.ew-run.queued').length);
      check(/^Updating 1 of 2/.test(txt('.ew-bulk-run')) && !!q('.ew-bulk-run [data-action="ew-bulk-stop"]'), 'the group says Updating 1 of 2, with Stop after this one');
      check(qa('.ew-run.queued').length === 1 && /Waiting its turn \(2 of 2\)/.test(txt('.ew-run.queued')), 'the other one waits its turn');
      check(qa('.ew-row [data-action="ew-update"]:not(:disabled)').length === 0, 'every Update button is disabled during the bulk run');
      scrollTo(grp('containers'), 20);
    });
    then(() => shot('bulk-running-' + theme()), 6);
    until(() => !st().ewBatch, 'the bulk run ends', () => {
      const res = ['nginx:1.27', 'caddy:2'].map(n => { const r = runOf('podman:docker.io/library/' + n); return n + '=' + (r ? (r.classList.contains('ok') ? 'ok' : r.classList.contains('fail') ? 'fail' : 'running') : 'none'); });
      log('bulk done: ' + res.join(' '));
      check(res.join(' ') === 'nginx:1.27=fail caddy:2=ok', 'one failure does not stop the rest; each row has its own result');
      check(!q('.ew-bulk-run') && !q('.ew-group[data-group="containers"] .ew-bulk'), 'the group button is gone (nothing safe left to run)');
      scrollTo(grp('containers'), 20);
    });
    then(() => shot('bulk-done-' + theme()), 8);
    // Stop after this one: This PC's two, stopped during the first
    then(() => { scrollTo(grp('pc'), 20); grp('pc').querySelector('.ew-bulk').click(); }, 2);
    then(() => q('[data-action="ew-bulk-go"]').click(), 1);
    until(() => q('.ew-bulk-run [data-action="ew-bulk-stop"]'), 'the second bulk run starts', () => q('.ew-bulk-run [data-action="ew-bulk-stop"]').click());
    then(() => check(/stopping after this one/.test(txt('.ew-bulk-run')), 'Stop says it will stop after the running row'), 1);
    until(() => !st().ewBatch, 'the stopped run ends', () => {
      log('after stop: verdaccio=' + (runOf('npm:verdaccio') || {}).className + ' httpie=' + ((runOf('pipx:httpie') || {}).className || 'none') + ' toast="' + txt('.toast') + '"');
      check(runOf('npm:verdaccio') && runOf('npm:verdaccio').classList.contains('ok') && !runOf('pipx:httpie'), 'the running row finished, the next never started');
      check(/^Stopped\. 1 not started\./.test(txt('.toast')), 'a toast says what was not started');
      check(txt('.badge', row('pipx:httpie')) === 'PATCH' && !!row('pipx:httpie').querySelector('[data-action="ew-update"]:not(:disabled)'), 'the skipped row is still there with its own Update');
    });
    until(() => !q('.toast'), 'the toast clears');
    // Home Assistant (2026-11-01): leave Mosquitto out with its checkbox, run Alexa + Samba share,
    // then ONE Home Assistant restart for the integration
    const AL = 'ha:update.alexa_media_player_update', MQ = 'ha:update.mosquitto_broker_update', TS = 'ha:update.samba_share_update';
    then(() => { scrollTo(grp('ha'), 20); grp('ha').querySelector('.ew-bulk').click(); }, 2);
    then(() => q(`.bulk-list .cb[data-id="${MQ}"]`).click(), 2);
    then(() => {
      log('after unticking Mosquitto: button="' + txt('[data-action="ew-bulk-go"]') + '" off=' + qa('.bulk-list li.off').map(li => li.dataset.id));
      check(txt('[data-action="ew-bulk-go"]') === 'Update 2' && qa('.bulk-list li.off').map(li => li.dataset.id).join() === MQ, 'unticking a row leaves it out: Update 2');
      shot('bulk-ha-untick-' + theme());
    }, 8);
    then(() => q('[data-action="ew-bulk-go"]').click(), 1);
    until(() => q('.ew-ha-restart'), 'Home Assistant restarts after the integration', () => {
      log('restart: "' + txt('.ew-ha-restart') + '" alexa="' + txt('.st', runOf(AL)) + '"');
      check(/Restarting Home Assistant|Home Assistant is (restarting|back)|configuration/.test(txt('.ew-ha-restart')), 'the HA group says Home Assistant is restarting');
      check(!runOf(MQ) && !(st().ewBatch && st().ewBatch.ids.includes(MQ)), 'Mosquitto was left out');
      check(qa('.ew-row [data-action="ew-update"]:not(:disabled)').length === 0, 'every Update button is disabled while Home Assistant restarts');
      scrollTo(grp('ha'), 20);
      shot('bulk-ha-restart-' + theme());
    });
    until(() => !q('.ew-ha-restart') && runOf(AL) && runOf(AL).classList.contains('ok') && /loaded: Home Assistant restarted/.test(txt('.st', runOf(AL))), 'the restart ends', () => {
      log('after restart: alexa="' + txt('.st', runOf(AL)) + '" samba=' + (runOf(TS) || {}).className + ' mosquitto=' + ((runOf(MQ) || {}).className || 'none'));
      check(!!runOf(TS) && !runOf(MQ), 'Samba share ran, Mosquitto did not');
      check(!row(AL).querySelector('.ew-restart'), 'no Restart HA button left on Alexa');
      scrollTo(grp('ha'), 20);
    });
    then(() => shot('bulk-ha-done-' + theme()), 8);
  }

  if (SC === 'other-fix') {
    const AL = 'ha:update.alexa_media_player_update';
    then(() => {
      shapeChecks(st().doc);
      check(st().settings.show_containers === false, 'show_containers is off by default');
      check(!/Containers/.test(txt('.ew-h')) && !q('.ew-group[data-group="containers"]'), 'no Containers section');
      click('[data-action="open-settings"]');
    }, 3);
    then(() => {
      const t = q('.set-row[data-key="show_containers"]');
      check(!!t && /Show containers/.test(t.textContent) && !t.querySelector('.toggle.on'), 'Preferences has a Show containers toggle, off');
      shot('prefs-containers-' + theme());
    }, 8);
    then(() => q('.modal [data-action="close-modal"]').click(), 2);
    then(() => { scrollTo(row(AL)); row(AL).querySelector('[data-action="ew-update"]').click(); }, 1);
    until(() => runOf(AL) && runOf(AL).classList.contains('fail'), 'Alexa fails', () => {
      const r = runOf(AL), fx = r.querySelector('[data-action="ew-fix"]');
      log('failed: "' + txt('.st', r) + '"');
      check(/stopped without installing it/.test(txt('.st', r)), 'the row shows the short reason');
      check(fx && txt('[data-action="ew-fix"]', r) === 'Fix it' && !fx.disabled, 'and a Fix it button');
      scrollTo(row(AL));
    });
    then(() => shot('fix-offered-' + theme()), 8);
    then(() => runOf(AL).querySelector('[data-action="ew-fix"]').click(), 1);
    until(() => runOf(AL) && runOf(AL).classList.contains('running') && /Checking: Fix it: (state|restart)|Looking into it|Evidence/.test(txt('.st', runOf(AL))), 'Fix it streams', () => {
      log('fixing: "' + txt('.st', runOf(AL)) + '"');
      check(qa('.ew-row [data-action="ew-update"]:not(:disabled)').length === 0, 'Update buttons are disabled while Fix it runs');
      shot('fix-running-' + theme());
    });
    until(() => runOf(AL) && runOf(AL).classList.contains('ok'), 'Fix it ends', () => {
      log('fixed: "' + txt('.st', runOf(AL)) + '"');
      check(/^✓ Fixed: HACS had downloaded v5\.18\.0 but Home Assistant needed a restart; restarted, now v5\.18\.0/.test(txt('.st', runOf(AL))), 'the result line lands in the row');
      check(!runOf(AL).querySelector('[data-action="ew-fix"]'), 'no Fix it button once it is fixed');
      scrollTo(row(AL));
    });
    then(() => shot('fix-done-' + theme()), 8);
    toggleTheme();
    then(() => shot('fix-done-' + theme()), 8);
  }

  if (SC === 'other-hacs') {
    // 2026-12-13: HACS answers every install with HTTP 500 until its warning is accepted
    const AL = 'ha:update.alexa_media_player_update';
    then(() => { scrollTo(row(AL)); row(AL).querySelector('[data-action="ew-update"]').click(); }, 1);
    until(() => runOf(AL) && runOf(AL).classList.contains('needs'), 'Alexa waits on the user', () => {
      const r = runOf(AL);
      log('waiting: "' + txt('.st', r) + '"');
      check(/HACS is waiting for you to accept its warning once/.test(txt('.st', r)), 'the row says HACS wants its warning accepted');
      check(/Open the Marketplace and read the warning first/.test(txt('.st', r)), 'with what Home Assistant said');
      const o = r.querySelector('[data-action="open-url"]');
      check(o && txt('[data-action="open-url"]', r) === 'Open HACS ↗' && /\/hacs\/dashboard$/.test(o.dataset.url), 'an Open HACS button to its page');
      check(!r.querySelector('[data-action="ew-fix"]') && !r.classList.contains('fail'), 'no Fix it, not red');
      check(!/HTTP 500/.test(txt('.st', r)), 'no bare "HTTP 500"');
      scrollTo(row(AL));
    });
    then(() => shot('hacs-needs-you-' + theme()), 8);
    toggleTheme();
    then(() => shot('hacs-needs-you-' + theme()), 8);
    then(() => runOf(AL).querySelector('[data-action="ew-dismiss"]').click(), 2);
    then(() => {
      const r = row(AL), h = r.querySelector('.ew-hint');
      log('after dismiss: hint="' + txt('.ew-hint', r) + '" buttons=' + qa('.ew-row[data-id="' + AL + '"] .btn').map(b => b.textContent.trim()).join('/'));
      check(h && h.classList.contains('warn') && /accept its warning/.test(h.textContent), 'the row keeps an amber hint');
      check(!!r.querySelector('[data-action="open-url"][data-url$="/hacs/dashboard"]') && !r.querySelector('[data-action="ew-fix"]'), 'and Open HACS, no Fix it');
      scrollTo(row(AL));
      shot('hacs-row-' + theme());
    }, 8);
  }

  if (SC === 'other-remove') {
    const MID = 'ha:update.matter_server_update';
    const haCount = () => Number(txt('.ew-group[data-group="ha"] .ew-sub-t .n'));
    let ha0 = 0;
    then(() => push(nothingPending), 3);
    then(() => {
      ha0 = haCount();
      const rm = row(MID).querySelector('.ew-remove');
      log('matter row: ' + txt('.name', row(MID)) + ' hint="' + txt('.ew-hint', row(MID)) + '" remove="' + txt('.ew-remove', row(MID)) + '"');
      check(rm && txt('.ew-remove', row(MID)) === 'Remove' && rm.classList.contains('ghost') && !rm.disabled, 'Matter Server: a secondary Remove button');
      scrollTo(row(MID));
      rm.click();
    }, 2);
    then(() => {
      const m = q('.ew-remove-modal');
      log('dialog: "' + txt('.t', m) + '" | ' + qa('.ew-remove-modal .confirm-text').map(p => txt('.confirm-text', p.parentNode) && p.textContent.trim()).join(' | '));
      check(!!m && txt('.t', m) === 'Remove Matter Server?', 'the confirmation names the add-on');
      check(/^Nothing in Home Assistant uses it \(0 Matter entities\)/.test(txt('.confirm-text', m)), 'it says nothing in Home Assistant uses it (0 Matter entities)');
      check(/uninstalls the add-on and deletes the data it keeps/.test(m.textContent) && /Integrations that depended on it are not touched/.test(m.textContent), 'it says what happens and what is not touched');
      check(/supervisor\/api POST \/addons\/core_matter_server\/uninstall/.test(txt('.cmd', m)), 'it shows the exact Supervisor call');
      check(qa('.ew-remove-modal .confirm-actions .btn').map(b => b.textContent.trim()).join('/') === 'Cancel/Remove', 'Cancel / Remove');
      check(!runOf(MID), 'nothing runs before confirming');
      shot('remove-confirm-' + theme());
    }, 8);
    toggleTheme();
    then(() => shot('remove-confirm-' + theme()), 8);
    then(() => q('.confirm-actions [data-action="ew-remove-cancel"]').click(), 2);
    then(() => check(!q('.ew-remove-modal') && !runOf(MID) && !!row(MID), 'Cancel closes it, runs nothing, the row stays'), 1);
    // first try: the (fake) live re-check finds entities -> fails, keeps the row and a fallback
    then(() => row(MID).querySelector('.ew-remove').click(), 2);
    then(() => q('.confirm-actions [data-action="ew-remove-go"]').click(), 1);
    until(() => runOf(MID) && runOf(MID).classList.contains('running'), 'the row shows its busy state', () => {
      log('running: "' + txt('.st', runOf(MID)) + '"');
      check(/Checking that nothing in Home Assistant uses Matter Server/.test(txt('.st', runOf(MID))), 'busy: it says it is checking first');
      check(row(MID).querySelector('.ew-remove').disabled, 'Remove is disabled while it runs');
      check(qa('.ew-row [data-action="ew-update"]:not(:disabled)').length === 0, 'every Update button is disabled while it runs');
    });
    until(() => runOf(MID) && runOf(MID).classList.contains('fail'), 'the first remove fails', () => {
      const r = runOf(MID), fb = r.querySelector('[data-action="open-url"]');
      log('failed: "' + txt('.st', r) + '"');
      check(/Matter Server was not removed: the Matter integration has 2 entities now/.test(txt('.st', r)), 'a failure shows the reason');
      check(fb && /Open in Home Assistant/.test(fb.textContent) && /\/_my_redirect\/supervisor_addon\?addon=core_matter_server$/.test(fb.dataset.url), 'and an Open in Home Assistant fallback to the add-on page');
      check(!!row(MID) && haCount() === ha0, 'the row stays');
      scrollTo(row(MID));
    });
    then(() => shot('remove-failed-' + theme()), 8);
    // second try: it goes
    then(() => row(MID).querySelector('.ew-remove').click(), 2);
    then(() => q('.confirm-actions [data-action="ew-remove-go"]').click(), 1);
    until(() => runOf(MID) && /Uninstalling Matter Server/.test(txt('.st', runOf(MID))), 'the uninstall streams', () => shot('remove-running-' + theme()));
    until(() => !row(MID), 'the row disappears', () => {
      log('removed: toast="' + txt('.toast') + '" ha group=' + haCount());
      check(/Matter Server was uninstalled from Home Assistant/.test(txt('.toast')), 'a toast says it was uninstalled');
      check(haCount() === ha0 - 1 && !st().doc.elsewhere.items.some(i => i.id === MID), 'the Home Assistant group lost exactly that row');
      check(!q('.ew-remove'), 'no Remove left anywhere');
    });
    then(() => shot('remove-done-' + theme()), 8);
    then(() => check(!row(MID) && !st().doc.elsewhere.items.some(i => i.id === MID), 'still gone after the state.json push'), 6);
    until(() => !q('.toast'), 'the toast clears');
  }

  if (SC === 'other-machines-apply') {
    const grp = (id) => q(`.ew-group[data-group="m:${id}"]`);
    const BREW = 'machine:laptop:brew', TS = 'machine:laptop:tailscale', MACOS = 'machine:laptop:su-macos', APT = 'machine:nas:apt';
    const cb = (id) => row(id).querySelector('.cb[data-action="ew-tick"]');
    const HELD = 'Not now: this PC reported a problem, and NAS is set to be left alone until that is cleared';
    const conf = (id) => q(`.ew-machine-confirm[data-id="${id}"]`);
    const upd = (id) => row(id).querySelector('[data-action="ew-update"]');
    // the redesign (2026-12-27 r): no banner; the outcome is the row's own sentence
    const hint = (id) => txt('.ew-hint', row(id)), run = (id) => st().ewRuns[id], foot = (id, kind) => txt('.foot.' + kind + ' p', grp(id));
    const dot = (id) => ((row(id).querySelector('.lead .risk') || {}).dataset || {}).risk || (row(id).querySelector('.lead .spin') ? 'spin' : row(id).querySelector('.lead.ok') ? 'tick' : '');
    const both = (name) => { then(() => shot(name + '-' + theme()), 8); toggleTheme(); then(() => shot(name + '-' + theme()), 8); toggleTheme(); };
    until(() => q('.health-banner'), 'this PC reports a problem (the fake document portal)');
    then(() => {
      dumpRows();
      shapeChecks(st().doc);
      qa('.ew-group.machine .foot').forEach(f => log('  foot: ' + f.textContent.replace(/\s+/g, ' ').trim()));
      // the switch is on for the Mac: its one button is the verb
      check(btnText(BREW) === 'Update' && !upd(BREW).querySelector('.ic-key') && dot(BREW) === 'yellow', 'MacBook has "apply": Homebrew says Update (no key: nothing asks for a password), yellow dot');
      check(hint(BREW) === 'ffmpeg jumps from 7 to 9. The other 8 are routine.', 'its one sentence (' + hint(BREW) + ')');
      check(qa('.ew-group.machine .cb').map(c => c.dataset.id).join() === BREW + ',machine:laptop:su-command-line-tools-for-xcode', 'a checkbox on Homebrew and Command Line Tools: macOS restarts the Mac, the NAS is on hold, the rest has nothing to run (' + qa('.ew-group.machine .cb').map(c => c.dataset.id) + ')');
      check(/^Include in Update now \(at the same time as the system updates\): laptop \$ brew upgrade -- ffmpeg/.test(cb(BREW).title), 'its title says what the tick will run');
      // Tailscale (2026-12-27 f) and macOS install themselves: no row, one quiet line
      // k: macOS itself has a button now (Install and restart, driver-apple.js), so it is a row
      check(!row(TS) && txt('.ew-btn .btn', row(MACOS)) === 'Install and restart…' && /^Looks after itself: /.test(foot('laptop', 'self')), 'Tailscale is not a row; macOS has "Install and restart" (' + foot('laptop', 'self') + ')');
      check(!/update --yes/.test(document.body.innerHTML), 'the command that does not exist on macOS is nowhere on the page');
      check(qa('.ew-group[data-group^="m:"] .ew-bulk').length === 0, 'no "Update the safe ones" on a machine');
      check(!grp('pi').querySelector('.ew-row'), 'the Pi patches itself: "apply" gives it nothing to run');
      check(!grp('backup-vault').querySelector('[data-action="ew-update"]'), 'the box without "apply" has no Update');
      // the NAS is hold_when_unwell and this PC has a health problem: the button is there, off, and the sentence says why
      const b = row(APT).querySelector('.ew-btn .btn');
      check(!!b && b.disabled && b.textContent === 'Update' && !upd(APT), 'NAS apt: Update is off while this PC is unwell');
      check(hint(APT).includes(HELD), 'its sentence is the one rivet-apply would refuse with (' + hint(APT) + ')');
      scrollTo(grp('laptop'), 70);
    }, 4);
    both('machines-apply');
    // 2026-12-29: the tick is the consent, a yellow row asks nothing; a second click unticks
    then(() => { st().selected.clear(); cb(BREW).click(); }, 3);
    then(() => {
      check(st().ewTicked.has(BREW) && cb(BREW).classList.contains('on') && !q('.ew-confirm'), 'one click ticks a yellow row, no panel');
      check(txt('[data-action="update-now"] .count') === '1', 'Update now counts it');
      ['select-safe', 'select-security'].forEach(a => { const e = q(`[data-action="${a}"]`); if (e) e.click(); });
      check([...st().ewTicked].join() === BREW, 'Safe only / Security only leave it alone');
      st().selected.clear();
    }, 3);
    both('machines-apply-ticked');
    then(() => cb(BREW).click(), 3);
    then(() => check(!st().ewTicked.size && !cb(BREW).classList.contains('on') && !q('.ew-confirm'), 'a second click unticks it'), 1);
    // Homebrew is yellow (a major jump): its own Update button asks first, with the exact remote commands
    then(() => upd(BREW).click(), 3);
    then(() => {
      const c = conf(BREW);
      check(!!c && !run(BREW), 'Update on Homebrew opens a confirmation, nothing runs yet');
      log('confirm: ' + c.innerText.replace(/\n+/g, ' | '));
      check(/^Update Homebrew on MacBook\? 9 packages, over ssh\./.test(c.innerText), 'it says what, where and how many');
      check(/1 major jump among the ones you installed \(ffmpeg 7 → 9\)/.test(txt('.warn', c)), 'it gives the whole reason the row is yellow (the long text)');
      check(c.querySelector('.cmd').textContent === 'MacBook $ brew upgrade -- ffmpeg gh jq ripgrep aom x265 libpng openssl@3\nMacBook $ brew upgrade --cask -- maccy' && /^laptop \$ brew upgrade -- ffmpeg/.test(c.querySelector('.cmd').title), 'the exact remote commands, the packages by name; the ssh alias is in the tooltip');
      check(/checks that the services Homebrew runs are still up/.test(c.innerText) && /repairs nothing/.test(c.innerText), 'it says what is checked afterwards');
      check([...c.querySelectorAll('.btns .btn')].map(b => b.textContent).join(',') === 'Cancel,Update', 'Cancel and Update');
      scrollTo(row(BREW), 70);
    }, 3);
    both('machines-apply-confirm');
    then(() => conf(BREW).querySelector('[data-action="ew-go"]').click(), 1);
    until(() => run(BREW) && run(BREW).phase === 'running' && /Pouring/.test(txt(`.r-log[data-id="${BREW}"] .ew-log`)), 'brew output streams under the row', () => {
      check(dot(BREW) === 'spin' && row(BREW).querySelector('.ew-btn .btn').disabled && btnText(BREW) === 'Update', 'while it runs: a spinner for the dot, the button stays where it is, off');
      check(qa('.ew-row [data-action="ew-update"]:not([disabled])').length === 0, 'other rows wait while it runs');
      shot('machines-apply-running-' + theme());
    });
    until(() => run(BREW) && run(BREW).phase === 'done', 'the Homebrew run ends', () => {
      log('brew run: say=' + row(BREW).dataset.say + ' "' + hint(BREW) + '"');
      check(row(BREW).dataset.say === 'warn' && dot(BREW) === 'yellow', 'two packages could not go in: the sentence is plain and the dot yellow, not red, not green');
      check(/Updated 7 of 9 packages on MacBook\. Not updated: openssl@3 \(Homebrew no longer offers it\)\. Not updated, needs the password of MacBook: maccy\./.test(hint(BREW)), '7 of 9 updated, the two left named: one Homebrew dropped, one only wants the password');
      check(/Checked: 2 services still running, nothing missing, no broken links/.test(hint(BREW)), 'the sentence says what was checked afterwards');
      check(!grp('laptop').querySelector('[data-action="ew-dismiss"]') && !grp('laptop').querySelector('.ew-fix'), 'nothing to dismiss, no Fix it');
      // 2026-12-27 e: what could not go in is remembered; h: what only wants the password keeps its Update, now with the key
      check(txt('.ver', row(BREW)) === '1 package' && /Left alone: openssl@3 \(Homebrew no longer offers it\)/.test(foot('laptop', 'alone')) && !!upd(BREW) && !!upd(BREW).querySelector('.ic-key') && btnText(BREW) === 'Update…', 'the row is read again: 1 package left for the button (the other is in "Left alone"), a key and "…" on Update for the one that needs the password');
      scrollTo(row(BREW), 70);
    });
    both('machines-apply-partial');
    // this PC gets well again: the hold lifts
    then(() => { lister().scrollTop = 0; q('.health-banner [data-action="health-fix"]').click(); }, 1);
    until(() => !q('.health-banner') && row(APT) && upd(APT), 'the problem is fixed and the NAS row offers Update', () => {
      check(!hint(APT).includes(HELD), 'the hold is gone: Update, its own sentence (' + hint(APT) + ')');
      check(!!cb(APT), 'and its checkbox is there');
      upd(APT).click();
    });
    until(() => run(APT) && run(APT).phase === 'done', 'the apt run ends (no core package: it did not ask)', () => {
      log('apt run: say=' + row(APT).dataset.say + ' "' + hint(APT) + '"');
      check(row(APT).dataset.say === 'warn' && dot(APT) === 'yellow', 'a unit failed afterwards: yellow, not a green tick');
      check(/Updated 2 packages on NAS, but the unit docker\.service failed after the update\. Checked: the package database is consistent/.test(hint(APT)), 'updated, but: the failed unit, and what was checked');
      check(!row(APT).querySelector('.ew-btn .btn'), 'the row has no button: Rivet repairs nothing on that machine');
      row(APT).click();
    });
    then(() => {
      const ex = q(`.ew-expand[data-id="${APT}"]`), a = ex && ex.querySelector('.ew-after');
      check(!!a && /Off afterwards\s*the unit docker\.service failed after the update/i.test(a.innerText) && /Checked\s*the package database is consistent/i.test(a.innerText), 'the details list what is off and what was checked');
      check(/no rollback, no restart, no repair/.test(a ? a.innerText : ''), 'and say nothing else was changed');
      scrollTo(row(APT), 70);
    }, 3);
    both('machines-apply-after-check');
    then(() => row(APT).click(), 3);
    then(() => check(!/undefined|null|NaN/.test(grp('laptop').innerText + grp('nas').innerText), 'no stray undefined / null in the machine groups'), 1);
    // 2026-12-27 e: Check now builds every row again (last_run is gone); Rivet still knows what it could not update.
    // r: the results of the runs go with that check, nobody had to dismiss them
    then(() => { const b = q('[data-action="check-now"]'); check(!!b, 'there is a Check now'); if (b) b.click(); }, 5);
    until(() => !row(APT) && row(BREW) && !st().ewRuns[BREW] && !(st().doc.elsewhere.items.find(i => i.id === BREW) || {}).last_run, 'the check is back: the results are gone by themselves (the NAS has nothing left, the Homebrew row is new)', () => {
      const it = st().doc.elsewhere.items.find(i => i.id === BREW);
      log('after the re-check: ' + JSON.stringify({ action: it.action, manual: it.manual, summary: it.summary, stuck_count: it.stuck_count, reason: it.reason, detail: it.detail }));
      qa('.ew-group.machine .foot').forEach(f => log('  foot: ' + f.textContent.replace(/\s+/g, ' ').trim()));
      check(!!upd(BREW) && /^Asks for the password of MacBook, in a box\./.test(upd(BREW).title) && btnText(BREW) === 'Update…' && !!upd(BREW).querySelector('.ic-key'), 'after the re-check: still Update with the key, and its title says it asks for the password');
      check(!/password/i.test(hint(BREW)), 'no sentence about passwords in the row (' + hint(BREW) + ')');
      check(!st().ewRuns[APT] && !run(BREW), 'no run result is kept');
      row(BREW).click();
    });
    then(() => {
      const ex = q(`.ew-expand[data-id="${BREW}"]`), mem = ex ? [...ex.querySelectorAll('.ew-mem')] : [];
      check(mem.length === 2 && !mem[0].classList.contains('stuck') && mem[1].classList.contains('stuck'), 'the details list the 2 packages, only the disabled one marked');
      check(mem.length === 2 && /^asks for the password/.test(txt('.t', mem[0])) && txt('.t', mem[1]) === 'not updated: Homebrew no longer offers it', 'each with its sentence');
      check(/Update asks for the password of MacBook, then runs this on MacBook over ssh/.test(ex ? ex.innerText : ''), 'WHAT TO DO: Update asks for the password first');
      check(/brew upgrade --cask -- maccy/.test(ex ? ex.innerText : '') && !/brew upgrade[^\n]*openssl@3/.test(ex ? ex.innerText : ''), 'the command names only the package that can go in');
      scrollTo(row(BREW), 70);
    }, 3);
    both('machines-apply-stuck');
  }

  if (SC === 'other-machines-tailscale') {
    const TS = 'machine:laptop:tailscale', BREW_ROW = 'machine:laptop:brew', grp = () => q('.ew-group[data-group="m:laptop"]');
    const nrows = () => grp().querySelectorAll('.mg-row').length, feet = () => qa('.foot').filter(f => grp().contains(f)).map(f => f.textContent.replace(/\s+/g, ' ').trim()).join(' | ');
    const both = (name) => { then(() => shot(name + '-' + theme()), 8); toggleTheme(); then(() => { scrollTo(grp(), 70); shot(name + '-' + theme()); }, 8); toggleTheme(); };
    const recheck = (what, fn) => {
      let at = '';
      then(() => { at = (st().doc.elsewhere.items.find(i => i.id === 'machine:laptop:brew') || {}).checked_at; const b = q('[data-action="check-now"]'); check(!!b, 'there is a Check now'); if (b) b.click(); }, 5);
      until(() => { const b = st().doc.elsewhere.items.find(i => i.id === 'machine:laptop:brew'); return b && b.checked_at !== at && grp(); }, what, fn);
    };
    let n0 = 0;
    then(() => {
      dumpRows();
      shapeChecks(st().doc);
      log('feet: ' + feet());
      const r = row(TS), b = r.querySelectorAll('.ew-btn .btn');
      check(b.length === 1 && b[0].textContent === 'Turn on' && !b[0].querySelector('.ic-key'), 'Tailscale has ONE button: Turn on');
      check(r.querySelector('.ew-btn').offsetWidth === row(BREW_ROW).querySelector('.ew-btn').offsetWidth, 'its button is as wide as Homebrew\'s');
      check(!r.querySelector('.cb') && r.dataset.safe === '0' && !r.querySelector('.ew-copy'), 'no checkbox, not in the safe set, no Copy');
      check(txt('.ew-hint', r) === 'Automatic updates are off on this Mac.', 'the row says why in one short sentence (' + txt('.ew-hint', r) + ')');
      check(txt('.ver', r) === '1.90.2 → 1.90.8' && !!r.querySelector('.lead .risk'), 'its versions, and a dot');
      n0 = nrows();
      scrollTo(grp(), 70);
    }, 4);
    both('tailscale-off');
    then(() => row(TS).click(), 3);
    then(() => {
      const ex = q(`.ew-expand[data-id="${TS}"]`);
      check(/changes this one setting on MacBook over ssh, then reads it back:/.test(ex.innerText) && /MacBook \$ defaults write io\.tailscale\.ipn\.macsys SUAutomaticallyUpdate -bool true/.test(ex.innerText), 'the details show the one command');
      check(/Tailscale on MacBook is not set to update itself\. Turn that on once and Rivet leaves it alone\./.test(ex.innerText), 'and the whole reason');
      shot('tailscale-details-' + theme());
    }, 8);
    then(() => row(TS).click(), 3);
    then(() => row(TS).querySelector('.ew-turn-on').click(), 1);
    until(() => !row(TS), 'one click, no question: the row goes', () => {
      check(txt('.toast').includes('Tailscale now updates itself on MacBook.'), 'the toast: "' + txt('.toast') + '"');
      check(nrows() === n0 - 1 && !st().ewRuns[TS], 'one row less, nothing is left behind');
      shot('tailscale-turned-on-' + theme());
    });
    then(() => {}, 8);
    recheck('the next check is back', () => { log('feet: ' + feet()); check(!row(TS) && nrows() === n0 - 1, 'still behind, updates itself: no row'); });
    then(() => { scrollTo(grp(), 70); }, 3);
    both('tailscale-quiet');
    recheck('a check 15 days later is back', () => {
      log('feet: ' + feet());
      const r = row(TS);
      check(!!r && !!r.querySelector('.lead .risk.yellow'), 'behind for 15 days: the row is back, yellow');
      check(txt('.ew-hint', r) === 'Set to update itself, but has not for 15 days.', 'and says so in one sentence (' + txt('.ew-hint', r || document) + ')');
      check(!r.querySelector('.ew-btn .btn') && nrows() === n0, 'nothing Rivet could run: no button');
      scrollTo(grp(), 70);
    });
    both('tailscale-overdue');
  }

  if (SC === 'other-machines-remove') {
    const BREW = 'machine:laptop:brew', grp = () => q('.ew-group[data-group="m:laptop"]');
    const both = (name) => { then(() => shot(name + '-' + theme()), 8); toggleTheme(); then(() => shot(name + '-' + theme()), 8); toggleTheme(); };
    const rm = () => q(`.mg-remove[data-of="${BREW}"][data-pkg="cask:rar"]`), run = () => st().ewRuns[BREW];
    const hint = (r) => txt('.ew-hint', r);
    until(() => row(BREW), 'the Homebrew row is there');
    then(() => {
      dumpRows();
      shapeChecks(st().doc);
      // state 3 (r): leftovers are the Homebrew row's own verb; the package Homebrew dropped is ONE row of its own
      check(txt('.ver', row(BREW)) === '2 to clean up' && btnText(BREW) === 'Clean up' && !!row(BREW).querySelector('.lead .risk.green'), 'Homebrew: 2 to clean up, green, its button is Clean up');
      check(hint(row(BREW)) === '2 leftovers nothing uses.', 'its sentence (' + hint(row(BREW)) + ')');
      check(!!rm() && txt('.name', rm()) === 'rar' && txt('.ew-btn .btn', rm()) === 'Remove rar' && txt('.mg-keep', rm()) === 'Keep it', 'rar is one row: Remove rar, and a quiet Keep it');
      check(hint(rm()) === 'Homebrew no longer offers it. Once removed it cannot be installed again.', 'its sentence says what and that it cannot come back');
      check(getComputedStyle(rm().querySelector('.mg-rm')).borderTopColor !== 'rgba(0, 0, 0, 0)' && getComputedStyle(rm().querySelector('.mg-keep')).borderTopStyle === 'none', 'Remove rar is a button with a border, Keep it is plain words');
      check(!/needs you/i.test(row(BREW).innerText + rm().innerText), 'neither row says "needs you": going there would not help');
      scrollTo(grp(), 70);
    }, 4);
    both('machines-remove-row');
    then(() => row(BREW).click(), 3);
    then(() => {
      const ex = q(`.ew-expand[data-id="${BREW}"]`), mem = [...ex.querySelectorAll('.ew-mem')];
      check(mem.map(m => txt('.n', m) + ':' + txt('.t', m)).join('|') === 'icu4c@76:leftover, nothing uses it|icu4c@77:leftover, nothing uses it|rar:Homebrew no longer offers this', 'the details name each for what it is');
      check(mem.every(m => !m.querySelector('.ew-pkg-remove')) && qa('.ew-pkg-remove').length === 1, 'one Remove for rar: in its row, not again in the list');
      check(/brew uninstall --formula -- icu4c@76\n.*brew uninstall --formula -- icu4c@77/.test(txt('.notes', ex).replace(/\s*MacBook \$/g, '\nMacBook $')) || /icu4c@76[\s\S]*icu4c@77/.test(ex.querySelector('.notes').textContent), 'the exact commands are shown');
      scrollTo(grp(), 70);
    }, 3);
    both('machines-remove-details');
    then(() => row(BREW).click(), 3);
    then(() => row(BREW).querySelector('[data-action="ew-update"]').click(), 1);
    until(() => run() && run().phase === 'done', 'Clean up ran on one click', () => {
      log('clean up: say=' + row(BREW).dataset.say + ' "' + hint(row(BREW)) + '"');
      check(row(BREW).dataset.say === 'ok' && !!row(BREW).querySelector('.lead.ok svg') && /Removed 2 leftovers from MacBook: icu4c@76, icu4c@77\. Checked: 2 services still running, nothing missing\./.test(hint(row(BREW))), 'both gone, and what was checked: the row\'s own sentence, green, with a tick');
      check(getComputedStyle(row(BREW).querySelector('.ew-hint')).color === getComputedStyle(row(BREW).querySelector('.lead.ok svg')).color, 'sentence and tick share the green');
      check(!row(BREW).querySelector('.ew-btn .btn') && !grp().querySelector('[data-action="ew-dismiss"]'), 'no button left on it, nothing to dismiss');
      check(!!rm() && txt('.ew-btn .btn', rm()) === 'Remove rar', 'what is left: the rar row');
      scrollTo(grp(), 70);
    });
    both('machines-remove-cleaned');
    then(() => rm().querySelector('.ew-pkg-remove').click(), 3);
    then(() => {
      const m = q('.ew-remove-modal');
      check(!!m && run().phase === 'done', 'Remove asks first (its one confirmation stays), nothing runs yet');
      log('confirm: ' + m.innerText.replace(/\n+/g, ' | '));
      check(/Remove rar from MacBook\?/.test(m.innerText) && /Homebrew no longer offers it: it does not pass the macOS Gatekeeper check/.test(m.innerText), 'what, where, and the reason Homebrew gives');
      check(/It cannot be installed again from Homebrew\./.test(m.innerText) && txt('.cmd', m) === 'MacBook $ brew uninstall --cask -- rar', 'it says it cannot come back, and the exact command');
    }, 3);
    both('machines-remove-confirm');
    then(() => q('.ew-remove-modal .confirm-actions [data-action="ew-remove-cancel"]').click(), 3);
    then(() => { check(!q('.ew-remove-modal') && run().kind !== 'remove', 'Cancel: nothing ran'); rm().querySelector('.ew-pkg-remove').click(); }, 3);
    then(() => q('[data-action="ew-remove-go"]').click(), 1);
    // 2026-12-27 h: removing it wants the Mac's password; Rivet's own box takes it (a wrong one first)
    const type = (text, press) => post({ cmd: 'qaPassword', text, press });
    const win = (name) => { then(() => post({ cmd: 'qaWindow', name: name + '-' + theme() }), 6); toggleTheme(); then(() => post({ cmd: 'qaWindow', name: name + '-' + theme() }), 6); toggleTheme(); };
    until(() => run() && run().kind === 'remove' && run().phase === 'done', 'Remove stopped', () => {
      log('remove: ' + JSON.stringify({ result: run().result, password: run().password, summary: run().summary }));
      const b = rm() && rm().querySelector('.ew-btn .btn');
      // state 2 (r): the same button, now with a key and "…"; no sentence about passwords
      check(!!b && b.classList.contains('ew-password') && !!b.querySelector('.ic-key') && b.textContent === 'Remove rar…', 'the rar row\'s button now has a key: Remove rar…');
      check(!/password/i.test(Array.from(grp().querySelectorAll('.ew-card.machine > :not(.mg-ask)')).map(e => e.innerText).join(' ')), 'no sentence about passwords in the group\'s rows (the routine question is not one)');
      check(!row(BREW) || !row(BREW).querySelector('.ew-password'), 'and no second password button on the Homebrew row');
      scrollTo(grp(), 70);
    });
    both('machines-remove-asks');
    then(() => rm().querySelector('.ew-password').click(), 8);
    win('machines-remove-box');
    then(() => type('not-the-one', 'ok'), 30);
    win('machines-remove-wrong');
    then(() => { check(run() && run().phase === 'running', 'a wrong one: nothing ran, the box takes one more'); type('qa-c4nary-pw', 'ok'); }, 3);
    until(() => run() && run().phase === 'done' && !rm(), 'Remove ran', () => {
      log('remove: say=' + (row(BREW) || { dataset: {} }).dataset.say + ' "' + hint(row(BREW)) + '"');
      check(!!row(BREW) && row(BREW).dataset.say === 'ok' && /Removed rar from MacBook\. Checked:/.test(hint(row(BREW))) && !!row(BREW).querySelector('.lead.ok'), 'removed, and checked: green with a tick');
      check(!row(BREW).querySelector('.ew-btn .btn') && !rm(), 'no button, and the rar row is gone');
      check(!/undefined|null|NaN/.test(grp().innerText), 'no stray undefined / null');
      scrollTo(grp(), 70);
    });
    both('machines-remove-done');
    then(() => { const b = q('[data-action="check-now"]'); check(!!b, 'there is a Check now'); if (b) b.click(); }, 5);
    until(() => !row(BREW) && !run(), 'after the next check the result is gone by itself: nothing left to do', () => check(!/c4nary|not-the-one/.test(document.documentElement.outerHTML + JSON.stringify([st().ewRuns, st().doc])), 'the page never saw the password'));
  }

  if (SC === 'other-machines-fix') {
    // 2026-12-27 i: an update that leaves three things off, Fix it twice (a service that will not stay
    // up the first time), and a clean row at the end. This PC has no Claude Code.
    const BREW = 'machine:laptop:brew', APT = 'machine:nas:apt';
    const both = (name) => { then(() => shot(name + '-' + theme()), 8); toggleTheme(); then(() => shot(name + '-' + theme()), 8); toggleTheme(); };
    const post = (m) => window.webkit.messageHandlers.rivet.postMessage(JSON.stringify(m));
    const item = () => st().doc && st().doc.elsewhere.items.find(i => i.id === BREW);
    // the redesign (2026-12-27 r): the outcome is the row's own sentence, Fix it is the row's one button
    const fixBtn = (el) => el && el.querySelector('[data-action="ew-fix"]');
    const run = () => st().ewRuns[BREW], hint = () => txt('.ew-hint', row(BREW)), say = () => row(BREW).dataset.say;
    const ended = () => run() && run().phase === 'done';
    const grpL = () => q('.ew-group[data-group="m:laptop"]');
    then(() => { check(!fixBtn(row(BREW)), 'before the update: no Fix it'); row(BREW).querySelector('[data-action="ew-update"]').click(); }, 4);
    then(() => q(`.ew-machine-confirm[data-id="${BREW}"] [data-action="ew-go"]`).click(), 3);
    until(ended, 'the update ends', () => {
      log('update: say=' + say() + ' "' + hint() + '"');
      check(say() === 'warn' && !!row(BREW).querySelector('.lead .risk.yellow') && /Updated 9 packages on MacBook, then linked gh .*, but/.test(hint()), 'updated, then linked, but (2026-12-27 s: the update tried once itself): the row says it, yellow dot, no green tick');
      const b = row(BREW).querySelectorAll('.ew-btn .btn');
      check(b.length === 1 && b[0].textContent === 'Fix it' && b[0].classList.contains('primary') && !b[0].disabled, 'the row\'s one button is Fix it, filled (it is the only action), without Claude Code');
      check(!/Install Claude Code/.test(grpL().innerText), 'and no note about Claude Code');
      check(!grpL().querySelector('[data-action="ew-dismiss"]') && !grpL().querySelector('.ew-run'), 'no banner, nothing to dismiss');
      check(row(BREW).querySelectorAll('.ew-hint').length === 1, 'the sentence is there once');
      check(Math.round(row(BREW).querySelector('.ew-btn').getBoundingClientRect().width) === 156, 'a long sentence does not squeeze the button column');
      scrollTo(row(BREW), 70);
    });
    both('machines-fix-before');
    then(() => fixBtn(row(BREW)).click(), 1);
    until(() => run() && run().phase === 'running' && /Restarting postgresql@17 on MacBook/.test(hint()), 'Fix it says its steps in the row', () => {
      check(!!row(BREW).querySelector('.lead .spin') && row(BREW).querySelector('.ew-btn .btn').disabled, 'a spinner, and the button is off while it runs');
      shot('machines-fix-running-' + theme());
    });
    until(ended, 'the first Fix it ends', () => {
      log('fix 1: say=' + say() + ' "' + hint() + '"');
      check(say() !== 'ok' && /Not fixed: the Homebrew service postgresql@17 does not stay up after a restart \(it says error\); x265 on MacBook needs the password of MacBook\./.test(hint()) && !/Done:/.test(hint()), 'what is still wrong, in the row (under it: ' + txt('.mg-did', grpL()) + ')');
      const b = row(BREW).querySelectorAll('.ew-btn .btn');
      check(b.length === 1 && b[0].classList.contains('ew-password') && b[0].textContent === 'Fix it…' && !!b[0].querySelector('.ic-key'), 'one button: Fix it with a key and "…"');
      check(!q(`.r-log[data-id="${BREW}"]`), 'the output is not left under the row');
      scrollTo(row(BREW), 70);
    });
    both('machines-fix-not-fixed');
    // the next check builds the list again: what is still off stays, with its button
    let at = '';
    then(() => { at = item().checked_at; q('[data-action="check-now"]').click(); }, 5);
    until(() => item() && item().checked_at !== at && row(BREW), 'the next check is back', () => {
      log('after the check: ' + hint() + ' btn=' + btnText(BREW));
      check(!run(), 'the run\'s result went with the check');
      check(/Updated, but the Homebrew service postgresql@17 is not running any more/.test(hint()) && /^(Fix it|Try again)$/.test(txt('.ew-fix', row(BREW))), 'the problem and its button are still there');
      check(item().after_check.problems.length === 2, 'both open points');
      scrollTo(row(BREW), 70);
    });
    both('machines-fix-stays');
    then(() => fixBtn(row(BREW)).click(), 1);
    until(() => ended() && run().kind === 'fix', 'the second Fix it ends', () => {
      log('fix 2: say=' + say() + ' "' + hint() + '"');
      check(say() !== 'ok' && /x265 on MacBook needs the password of MacBook\.?$/.test(hint()) && txt('.mg-did', grpL()) === 'What the run did: Restarted postgresql@17.', 'only the password is missing; what was done is under the row');
      const b = row(BREW).querySelectorAll('.ew-btn .btn');
      check(b.length === 1 && b[0].classList.contains('ew-password') && b[0].textContent === 'Fix it…', 'and one button for it, with the key');
      scrollTo(row(BREW), 70);
    });
    both('machines-fix-password');
    then(() => row(BREW).querySelector('[data-action="ew-password"]').click(), 8);
    then(() => post({ cmd: 'qaWindow', name: 'machines-fix-password-box-' + theme() }), 8);
    then(() => post({ cmd: 'qaPassword', text: 'qa-c4nary-pw', press: 'ok' }), 12);
    until(() => ended() && run().ok, 'the third Fix it ends', () => {
      log('fix 3: say=' + say() + ' "' + hint() + '"');
      check(say() === 'ok' && /^Fixed: installed x265\.?$/.test(hint()) && !!row(BREW).querySelector('.lead.ok svg'), 'Fixed: the row\'s own sentence, green, with a tick');
      check(!row(BREW).querySelector('.ew-btn .btn'), 'the button is gone');
      check(!fixBtn(row(APT)), 'the Debian box has no Fix it');
      check(!/undefined|null|NaN/.test(grpL().innerText), 'no stray undefined / null');
      scrollTo(row(BREW), 70);
    });
    both('machines-fix-after');
    then(() => row(BREW).click(), 3);
    then(() => {
      const a = q(`.ew-expand[data-id="${BREW}"] .ew-after`);
      log('details: ' + (a ? a.innerText.replace(/\n+/g, ' | ') : 'none'));
      check(!!a && /What the run did\s*linked gh .*moved-by-rivet.*; restarted postgresql@17; installed x265/i.test(a.innerText) && !/no rollback/.test(a.innerText), 'the details say what the run did');
    }, 3);
    then(() => shot('machines-fix-details-' + theme()), 8);
    // a problem an update left behind, through a Remove (2026-12-27 g + i): the page's words, on a changed row
    const open = { ok: false, checked: [], not_checked: [], notes: [], problems: ['the Homebrew service postgresql@17 is not running any more (it says error)'], fix: { restart: ['postgresql@17'], ran: ['postgresql@17'], missing: [] } };
    const as = (extra, want, what) => {
      then(() => { delete st().ewRuns[BREW]; Object.assign(item(), { status: 'updated', badge: null, summary: '', can_fix: 'steps', after_check: open, last_run: null }, extra); window.rivet.render(); }, 2);
      then(() => { log(what + ': ' + txt('.ew-hint', row(BREW))); check(want.test(txt('.ew-hint', row(BREW))) && txt('.ew-fix', row(BREW)) === 'Fix it' && row(BREW).querySelectorAll('.ew-btn .btn').length === 1, what); }, 3);
    };
    then(() => row(BREW).click(), 3);
    as({ badge: 'done', summary: 'rar removed' }, /^Removed, but the Homebrew service postgresql@17 is not running/, 'after a Remove');
    then(() => scrollTo(row(BREW), 70), 3);
    both('machines-fix-removed');
    as({ badge: 'done', summary: 'nothing removed' }, /^Not removed, and the Homebrew service postgresql@17/, 'nothing removed');
    as({ status: 'ok', badge: 'retired', risk: 'green', summary: '1 no longer offered', last_run: { result: 'failed', note: 'nothing was removed from MacBook', package: 'cask:rar' } },
      /nothing was removed from MacBook\. Since the last update: the Homebrew service postgresql@17 is not running/, 'a Remove that failed names both');
    then(() => scrollTo(row(BREW), 70), 3);
    both('machines-fix-remove-failed');
  }

  if (SC === 'other-machines-page') {
    // 2026-12-27 r: what only the redesigned page shows, against the REAL bridge and backend (the fixtures of
    // other-machines-routine: fake_ssh.py, the real rivet-apply --machine-routine / --machine-keep / --routine).
    // Every answer is a click on the page; qa-e2e.sh reads in the log what the bridge then ran.
    const grp = (id) => q(`.ew-group[data-group="m:${id}"]`), BREW = 'machine:laptop:brew';
    const both = (name) => { then(() => shot(name + '-' + theme()), 8); toggleTheme(); then(() => shot(name + '-' + theme()), 8); toggleTheme(); };
    const mach = (id) => st().doc.elsewhere.machines.find(m => m.id === id), item = (d, id) => d.elsewhere.items.find(i => i.id === id);
    const ask = (id) => grp(id).querySelector('.mg-ask'), more = (id) => grp(id).querySelector('.mg-more'), panel = (id) => grp(id).querySelector('.mg-x');
    const rm = () => q(`.mg-remove[data-of="${BREW}"]`), foot = (id, kind) => txt('.foot.' + kind + ' p', grp(id));
    const kv = (id) => [...panel(id).querySelectorAll('.mg-xr')].map(r => txt('.k', r) + ' = ' + txt('.v', r));
    until(() => row(BREW) && grp('nas'), 'the list is up');
    then(() => {
      dumpRows();
      shapeChecks(st().doc);
      log('routine: ' + st().doc.elsewhere.machines.map(m => m.id + '=' + m.routine + (m.apply ? '' : ' (no apply)')).join(' '));
      // the one consent: the first thing in the card of a machine that has something Rivet could do and no answer
      const a = ask('laptop');
      check(!!a && a === grp('laptop').querySelector('.ew-card').firstElementChild, 'MacBook has not been asked: the question is the first thing in its card');
      check(/^Let Rivet do the routine things on MacBook by itself\?/.test(txt('.q', a)) && /Green updates, leftovers nothing uses.*It still asks before anything yellow, anything that cannot be undone, and any password\./.test(txt('.why', a)), 'it asks plainly, and says what stays a question');
      check([...a.querySelectorAll('button')].map(b => b.textContent).join('|') === 'Keep asking me|Yes, do it' && a.querySelector('.btn.primary').textContent === 'Yes, do it', 'two answers: a quiet "Keep asking me" and the button "Yes, do it"');
      check(mach('pi').routine === 'ask' && !ask('pi'), 'the Pi has nothing Rivet could do: it is not asked (its answer is still open)');
      check(mach('backup-vault').routine === 'off' && !ask('backup-vault') && !more('backup-vault'), 'a machine Rivet may not update: no question, and no "What changed" to answer in');
      check(!more('laptop'), 'no "What changed" before there is an answer or a record');
      check(!!rm() && txt('.mg-keep', rm()) === 'Keep it' && txt('.ew-btn .btn', rm()) === 'Remove rar', 'the app Homebrew dropped: Remove rar, and Keep it');
      scrollTo(grp('laptop'), 70);
    }, 4);
    both('page-rest');
    then(() => { ask('laptop').querySelector('.btn.primary').click();        // the page redraws in the click; the bridge answers a moment later
      check(st().mgRoutine === 'laptop' && [...ask('laptop').querySelectorAll('button')].every(b => b.disabled), 'Yes, do it: both answers wait for the reply'); }, 1);
    until(() => mach('laptop').routine === 'on', 'the bridge stored the yes and pushed the state', () => {
      check(!ask('laptop') && !!more('laptop') && !st().mgRoutine, 'answered: the question is gone for good, "What changed" is there instead');
      check(!mach('laptop').working && !!row(BREW), 'the yes itself starts nothing');
      more('laptop').click();
    });
    then(() => {
      log('what changed: ' + kv('laptop').join(' | '));
      check(kv('laptop').length === 2 && /Rivet has changed nothing on MacBook today\./.test(kv('laptop')[0]) && txt('.mg-xsw button', panel('laptop')) === 'Ask me first', 'nothing done yet: it says so, with the way back');
      more('laptop').click();
      q('[data-action="check-now"]').click();           // the check starts the routine run, as rivet-routine.service does
    }, 3);
    // while Rivet works on that machine by itself
    until(() => mach('laptop').working && grp('laptop').querySelector('.mg-work'), 'after the check Rivet works there by itself', () => {
      const w = grp('laptop').querySelector('.mg-work');
      log('working: ' + JSON.stringify(mach('laptop').working) + ' -> "' + txt('p', w) + '"');
      check(/ done\.$|\.$/.test(txt('p', w)) && !!w.querySelector('.spin') && !/undefined|null|NaN/.test(txt('p', w)), 'one line with a spinner');
      check([...grp('laptop').querySelectorAll('.ew-btn .btn, .mg-keep')].every(b => b.disabled) && /Rivet is working on MacBook/.test(row(BREW).querySelector('.ew-btn .btn').title), 'its buttons wait, and say why');
      scrollTo(grp('laptop'), 70);
      shot('page-working-' + theme());
    });
    until(() => !mach('laptop').working && mach('laptop').changed.length && !grp('laptop').querySelector('.mg-work'), 'the run ends', () => {
      check(!row(BREW).querySelector('.ew-btn .btn').disabled, 'done: the line is gone, the buttons are back');
      more('laptop').click();
    });
    then(() => {
      log('what changed: ' + kv('laptop').join(' | '));
      const k = kv('laptop');
      check(k.length === 7 && /^Updated today \d\d:\d\d = 6 packages: gh 2\.74\.0 → 2\.83\.1, /.test(k[0]) && k[1] === 'Fixed = restarted postgresql@17' && /^Checked after = /.test(k[2]), 'the record: what was updated (with the time, once), fixed, checked after');
      check(/^Left for you = ffmpeg 7\.1\.1_3 → 9\.1_1: a new major version/.test(k[3]) && /^Left for you = aom, x265: wait with ffmpeg/.test(k[4]) && /^Left for you = rar: Homebrew no longer offers it/.test(k[5]), 'and the three things left for you, each with why');
      check(/Rivet does the routine things on MacBook by itself\./.test(k[6]), 'the last line is the answer, with the way back');
      log('row: ' + txt('.ver', row(BREW)) + ' "' + txt('.ew-hint', row(BREW)) + '" btn=' + btnText(BREW));
      check(btnText(BREW) === 'Update' && !!row(BREW).querySelector('.lead .risk.yellow'), 'what is left is a row with its button: the major jump');
      check(!!rm(), 'and rar still asks');
      scrollTo(grp('laptop'), 70);
    }, 3);
    both('page-after');
    then(() => more('laptop').click(), 3);
    // Keep it: remembered, the question stops
    then(() => { rm().querySelector('.mg-keep').click();
      check(st().mgKeeping === 'laptop|cask:rar' && txt('.ew-hint', rm()) === 'Keeping it…' && [...rm().querySelectorAll('button')].every(b => b.disabled), 'Keep it: the row waits for the reply'); }, 1);
    until(() => (item(st().doc, BREW).members.find(p => p.name === 'rar') || {}).kept, 'the bridge stored it and pushed the state', () => {
      check(!rm() && !q('.ew-remove-modal') && !st().mgKeeping, 'kept: the row is gone, nothing was asked');
      check(/^Left alone: (.*; )?rar [\d.]+ \(kept\)[.;]/.test(foot('laptop', 'alone')), 'and it is named in the quiet line (' + foot('laptop', 'alone') + ')');
      check(btnText(BREW) === 'Update' && txt('.ew-hint', row(BREW)).indexOf('rar') < 0, 'the Homebrew row is as it was, without rar in its sentence (' + txt('.ew-hint', row(BREW)) + ')');
      scrollTo(grp('laptop'), 70);
    });
    both('page-kept');
    // the way back, in "What changed"
    then(() => more('laptop').click(), 3);
    then(() => panel('laptop').querySelector('.mg-xsw button').click(), 1);
    until(() => mach('laptop').routine === 'off', 'the answer is taken back through the bridge', () => {
      const k = kv('laptop');
      check(/Rivet asks before every routine thing on MacBook\./.test(k[k.length - 1]) && txt('.mg-xsw button', panel('laptop')) === 'Do them by itself' && !ask('laptop'), 'it says so, offers the other way, and does not ask again');
      check(k.length === 7, 'what was done is still told');
      scrollTo(grp('laptop'), 70);
    });
    both('page-changed');
    then(() => more('laptop').click(), 3);
    // a Homebrew row that holds only kept packages is not a row and counts nowhere (the state machines_keep.close writes)
    then(() => push(d => { const b = item(d, BREW); Object.assign(b, { status: 'kept', action: null, count: 0, summary: '1 left alone', reason: '' }); delete b.detail; b.members = b.members.filter(p => p.kept); nothingPending(d); }), 3);
    then(() => {
      log('strip: "' + txt('.st-line') + '"');
      check(!row(BREW) && /^Left alone: (.*; )?rar [\d.]+ \(kept\)[.;]/.test(foot('laptop', 'alone')), 'only kept packages: no Homebrew row, the quiet line stays');
      const stale = st().doc.elsewhere.items.filter(i => i.status === 'ok' && i.source !== 'machine' && (st().settings.show_containers || i.source !== 'podman')).length + qa('.mg-row[data-status="ok"]').length;
      check(new RegExp(stale + ' other updates').test(txt('.st-line')), 'the strip does not count it (' + stale + ')');
      check(!/undefined|null|NaN/.test(grp('laptop').innerText + grp('nas').innerText), 'no stray undefined / null');
    }, 4);
  }

  if (SC === 'other-machines') {
    const grp = (id) => q(`.ew-group[data-group="m:${id}"]`);
    const BREW = 'machine:laptop:brew', TS = 'machine:laptop:tailscale', MACOS = 'machine:laptop:su-macos', CLT = 'machine:laptop:su-command-line-tools-for-xcode';
    const body = () => {
      dumpRows();
      shapeChecks(st().doc);
      qa('.ew-group.machine').forEach(g => { log('  machine: ' + txt('.ew-sub-t', g) + ' | ' + txt('.os', g)); qa('.foot').filter(f => g.contains(f)).forEach(f => log('     foot: ' + f.textContent.replace(/\s+/g, ' ').trim())); });
      const foot = (id, kind) => txt('.foot.' + kind + ' p', grp(id));
      const rowsOf = (id) => [...grp(id).querySelectorAll('.mg-row')];
      // the Mac (the redesign, 2026-12-27 r): ONE row, the rest is two quiet lines
      check(txt('.ew-sub-t', grp('laptop')) === 'MacBook' && txt('.os', grp('laptop')) === 'macOS 27.2.1', 'MacBook: its name, then what it runs');
      check(rowsOf('laptop').length === 1 && rowsOf('laptop')[0] === row(BREW), 'MacBook has one row: Homebrew');
      check(txt('.name', row(BREW)) === 'Homebrew' && txt('.ver', row(BREW)) === '9 packages', 'Homebrew is ONE row: "9 packages"');
      check(txt('.ew-hint', row(BREW)) === 'ffmpeg jumps from 7 to 9. The other 8 are routine.', 'its one sentence: the major jump, then the rest (' + txt('.ew-hint', row(BREW)) + ')');
      check(!!row(BREW).querySelector('.lead .risk.yellow') && btnText(BREW) === 'Copy the command', 'a yellow dot, and its one button copies the command (read-only machine)');
      // what wants nothing from here is not a row
      check(!row(TS) && !row(MACOS) && !row(CLT), 'Tailscale, macOS and the Command Line Tools are not rows');
      check(/^Looks after itself: macOS installs its own updates overnight\. Waiting for that: macOS 27\.3\.1 \(installing it restarts the Mac\)\.$/.test(foot('laptop', 'self')), 'Looks after itself: macOS (' + foot('laptop', 'self') + ')');
      check(/^Left alone: Tailscale 1\.90\.8 \(automatic updates are off, turn them on at MacBook\); Command Line Tools for Xcode 27\.3 \(no restart, needs you at MacBook\)\.$/.test(foot('laptop', 'alone')), 'Left alone: Tailscale and the Command Line Tools, each with why (' + foot('laptop', 'alone') + ')');
      check(!/update --yes/.test(document.body.innerHTML), 'the command that does not exist on macOS is nowhere on the page');
      // the Pi looks after itself: one line
      check(txt('.ew-sub-t', grp('pi')) === 'Pi' && !rowsOf('pi').length && grp('pi').querySelectorAll('.foot').length === 1, 'Pi: no rows, one line');
      check(/^Looks after itself: patches itself nightly \(Debian, Debian security, Raspberry Pi\), last run (today|yesterday) \d\d:\d\d; restarts itself at 04:30 when an update asks\. Nothing waiting\.$/.test(foot('pi', 'self')), 'Pi: patches itself, last run, restart rule, nothing waiting');
      // the NAS is off: one line with what it had an hour ago
      check(!rowsOf('nas').length && txt('.os', grp('nas')) === 'Debian 13, not reachable', 'NAS: no rows, the header says not reachable');
      check(/^Not reachable \(asleep or off the network\), last reached (today|yesterday) \d\d:\d\d\. Waiting there \(\d\d:\d\d\): apt: 2 packages\.$/.test(foot('nas', 'asleep')), 'NAS: one line, what waited there and as of when (' + foot('nas', 'asleep') + ')');
      // a refused key is a failure, with the cure on the button
      const bk = grp('backup-vault').querySelector('.mg-row');
      check(txt('.name', bk) === 'Cannot log in' && txt('.ew-hint', bk) === 'Run ssh-copy-id backup@vault once in a terminal on this PC.' && !!bk.querySelector('.lead .risk.red') && txt('.os', grp('backup-vault')) === 'not checked', 'Backup box: red, "Cannot log in", the cure in one sentence');
      check(txt('.ew-btn .btn', bk) === 'Copy the command' && bk.querySelector('.ew-btn .btn').dataset.text === 'ssh-copy-id backup@vault', 'its button copies exactly the command');
      // the rest of Rivet does not count machines as system updates
      check(st().doc.summary.total === (st().doc.groups || []).filter(g => g.id !== 'held').reduce((n, g) => n + g.items.length, 0), 'summary.total is still dnf + Flatpak + firmware only');
      check(!/elsewhere|undefined|null|NaN/.test(grp('laptop').innerText + grp('pi').innerText + grp('nas').innerText), 'no stray undefined / null in the machine groups');
      scrollTo(grp('laptop'), 70);
    };
    then(body, 4);
    then(() => shot('machines-' + theme()), 8);
    then(() => { row(BREW).click(); }, 4);
    then(() => {
      const ex = q(`.ew-expand[data-id="${BREW}"]`);
      check(!!ex, 'the Homebrew row opens');
      const mem = [...ex.querySelectorAll('.ew-mem')];
      check(mem.length === 9 && txt('.n', mem[0]) === 'ffmpeg' && mem[0].classList.contains('lead') && /you installed it/.test(txt('.t', mem[0])), 'its details list the 9 packages, the ones you installed first');
      check(/app/.test(mem.map(m => txt('.t', m)).join(' ')) && mem.filter(m => !m.classList.contains('lead')).length === 4, '4 dependencies are listed, quieter; the app is tagged');
      check(mem.every(m => m.querySelector('.n').getBoundingClientRect().width > 10 && m.getBoundingClientRect().width > 300), 'every package line is whole: its name can be read');
      check(/Rivet only reads this machine: updating it from here is switched off/.test(ex.innerText) && /ssh laptop \/opt\/homebrew\/bin\/brew upgrade/.test(ex.innerText), 'WHAT TO DO: read-only for now, with the command to run yourself');
      check(txt('.ew-mach .lbl', ex) === 'Why', 'the details say why');
      check(/^4 machines checked \d\d:\d\d$/.test(txt('.meta span', ex)), 'the footer: ' + txt('.meta span', ex));
      scrollTo(row(BREW), 70);
    }, 4);
    then(() => shot('machines-brew-' + theme()), 8);
    then(() => { row(BREW).click(); }, 3);
    // the box that refuses the key: the row says the cure, the open row what ssh said
    const HOSTB = 'machine:backup-vault:_host';
    then(() => row(HOSTB).click(), 4);
    then(() => {
      check(/ssh said: .*Permission denied/.test(txt('.ew-ssh-said', q(`.ew-expand[data-id="${HOSTB}"]`))), 'open: ssh\'s own words');
      scrollTo(grp('backup-vault'), 70);
    }, 4);
    then(() => shot('machines-login-' + theme()), 8);
    then(() => row(HOSTB).click(), 3);
    // the filter finds a package inside the Homebrew row
    then(() => { const i = q('#search') || q('input[type="search"]') || q('.search input'); if (i) { i.value = 'ripgrep'; i.dispatchEvent(new Event('input', { bubbles: true })); } else log('no search box on this screen'); }, 4);
    then(() => { const i = q('#search') || q('input[type="search"]') || q('.search input'); if (i) { check(!!row(BREW) && !row(MACOS), 'filter "ripgrep": the Homebrew row stays, macOS goes'); i.value = ''; i.dispatchEvent(new Event('input', { bubbles: true })); } }, 4);
    toggleTheme();
    then(() => { scrollTo(grp('laptop'), 70); }, 3);
    then(() => shot('machines-' + theme()), 8);
    // nothing pending in dnf / Flatpak: the strip counts the machine rows with the rest
    then(() => { push(nothingPending); if (lister()) lister().scrollTop = 0; }, 3);
    then(() => {
      log('strip: "' + txt('.st-line') + '"');
      // only what is a row counts: of the machines that is Homebrew (the quiet lines want nothing)
      const stale = st().doc.elsewhere.items.filter(i => i.status === 'ok' && i.source !== 'machine' && (st().settings.show_containers || i.source !== 'podman')).length + qa('.mg-row[data-status="ok"]').length;
      check(qa('.mg-row[data-status="ok"]').length === 1, 'one machine row wants something');
      check(new RegExp(stale + ' other updates').test(txt('.st-line')), 'the strip counts machine rows among the other updates (' + stale + ')');
      check(!!grp('pi'), 'the machine groups are on the nothing-pending screen too');
      shot('machines-strip-' + theme());
    }, 8);
  }

  if (SC === 'other-real') {
    // the real state.json of this box: look only, never press a button
    then(() => {
      dumpRows();
      log('view=' + st().view + ' strip="' + txt('.status-strip .st-line') + '" sub="' + txt('.st-sub') + '"');
      shapeChecks(st().doc);
      check(qa('.ew-row[data-id^="podman:"] .name').every(n => n.scrollWidth <= n.clientWidth + 1), 'podman image names are not cut off');
      if (lister()) lister().scrollTop = 0;
    }, 4);
    then(() => shot('real-' + theme()), 8);
    then(() => { scrollTo(q('.ew-h'), 10); }, 3);
    then(() => shot('real-other-' + theme()), 8);
    then(() => { const l = lister(); if (l) l.scrollTop += 560; }, 3);
    then(() => shot('real-other-more-' + theme()), 8);
    // Other machines on this box (2026-12-27), when machines.json lists any
    then(() => { const g = q('.ew-group.machine'); if (g) { qa('.ew-group.machine').forEach(x => log('  machine: ' + txt('.ew-sub-t', x) + ' | ' + txt('.ew-mnote', x))); scrollTo(g, 70); } }, 3);
    then(() => { if (q('.ew-group.machine')) shot('real-machines-' + theme()); }, 8);
    toggleTheme();
    then(() => { const g = q('.ew-group.machine'); if (g) scrollTo(g, 70); }, 3);
    then(() => { if (q('.ew-group.machine')) shot('real-machines-' + theme()); }, 8);
    then(() => { if (lister()) lister().scrollTop = 0; }, 3);
    then(() => shot('real-' + theme()), 8);
    then(() => { scrollTo(q('.ew-h'), 10); }, 3);
    then(() => shot('real-other-' + theme()), 8);
    then(() => { const l = lister(); if (l) l.scrollTop += 560; }, 3);
    then(() => shot('real-other-more-' + theme()), 8);
    // the same real rows with dnf/Flatpak/fwupd emptied in the page only (nothing is written):
    // what the front page looks like on this box when nothing is pending
    then(() => { push(nothingPending); if (lister()) lister().scrollTop = 0; }, 3);
    then(() => { if (lister()) lister().scrollTop = 0; log('real strip (simulated, dnf emptied): "' + txt('.st-line') + '"'); check(!!q('.status-strip') && !q('main .hero'), 'real rows: the strip, not the hero'); shot('real-strip-' + theme()); }, 8);
    toggleTheme();
    then(() => shot('real-strip-' + theme()), 8);
  }

  // 2026-11-10: ticked Other-software rows ride along with Update now.
  //   other-tick       one system item + uv:ruff (minor, never in a safe set) + Samba share (HA):
  //                    the selection shortcuts never tick an Other row, the count is 3, the system run
  //                    goes first, then the two rows stream on the result screen (Restart / Done
  //                    disabled meanwhile), then each row's outcome. qa-e2e.sh checks the order in the
  //                    bridge log.
  //   other-tick-fail  the default selection fails (fake-apply fail): the ticked rows never run, the
  //                    result screen says so in one line, and they are still ticked back on the list.
  //   other-tick-only  no system item, verdaccio + pnpm (a major: no confirmation, ticking was it):
  //                    no apply at all, the rows stream in place in the list.
  if (/^other-tick/.test(SC)) {
    const RUFF = 'uv:ruff', SAMBA = 'ha:update.samba_share_update', VERD = 'npm:verdaccio', PNPM = 'npm:pnpm';
    const tick = (id) => row(id).querySelector('.cb[data-action="ew-tick"]').click();
    const nowCount = () => txt('[data-action="update-now"] .count');
    const heroBtns = () => qa('.hero .actions .btn');
    const noneSelected = () => { for (let k = 0; k < 2 && st().selected.size; k++) q('[data-action="select-all-global"]').click(); };
    let meta0 = '', sel1 = 0, sawApplying = false, ranDuringApply = false, haDuringApply = false;
    const ids = SC === 'other-tick-only' ? [VERD, PNPM] : [RUFF, SAMBA];
    then(() => {
      shapeChecks(st().doc);
      const dnfCb = q('.card[data-group="dnf"] .row .cb'), ewCb = q('.ew-row .cb');
      check(dnfCb && ewCb && Math.abs(dnfCb.getBoundingClientRect().left - ewCb.getBoundingClientRect().left) < 1, 'Other-software checkboxes sit in the same column as the System ones');
      const names = qa('.ew-group[data-group="ha"] .ew-row .name').map(n => Math.round(n.getBoundingClientRect().left));
      check(names.every(x => x === names[0]), 'names line up in a card with tickable and untickable rows (' + names + ')');
      if (SC === 'other-tick') { noneSelected(); qa('.row:not(.cluster):not(.routine) > .cb[data-action="toggle-row"]:not(.disabled)')[0].click(); }
      if (SC === 'other-tick-only') noneSelected();
      sel1 = st().selected.size; meta0 = txt('.summary .meta');
      log('system selection: ' + sel1 + ' (' + [...st().selected].join(' ') + '), meta="' + meta0 + '"');
      ids.forEach(tick);
    }, 2);
    then(() => {
      check(ids.every(id => st().ewTicked.has(id) && row(id).querySelector('.cb.on')) && st().ewTicked.size === 2, 'a click on a row checkbox ticks it (' + [...st().ewTicked] + ')');
      check(nowCount() === String(sel1 + 2) && !q('[data-action="update-now"]').disabled, 'Update now counts the system items plus the ticked rows: ' + nowCount());
      check(txt('.summary .meta') === meta0, 'the "selected" size stays system-only');
      if (SC === 'other-tick-only') check(!!row(PNPM).querySelector('.cb') && !q('.ew-confirm'), 'a major row can be ticked; no confirmation opens');
      // none of the selection shortcuts touches an Other row
      const before = [...st().ewTicked].sort().join();
      for (const a of ['select-all-global', 'select-all-global', 'select-safe', 'select-security']) { const b = q(`[data-action="${a}"]:not([disabled])`); if (b) b.click(); }
      const g = q('[data-action="select-group"][data-group="dnf"]'); if (g) { g.click(); g.click(); }
      check([...st().ewTicked].sort().join() === before, 'Select all / Safe only / Security only / group Select all never tick or untick an Other row');
      // back to the selection this scenario wants
      if (SC === 'other-tick') { noneSelected(); qa('.row:not(.cluster):not(.routine) > .cb[data-action="toggle-row"]:not(.disabled)')[0].click(); }
      if (SC === 'other-tick-only') noneSelected();
      if (SC === 'other-tick-fail') { noneSelected(); q('[data-action="select-safe"]').click(); }
      sel1 = st().selected.size;
      check(nowCount() === String(sel1 + 2), 'count after the shortcuts: ' + nowCount() + ' (' + sel1 + ' system + 2)');
      scrollTo(q('.ew-h'), 10);
    }, 2);
    then(() => shot(SC + '-list-' + theme()), 8);
    if (SC === 'other-tick-only') {
      // 2026-12-30 b: two answers that are no run. The messages are the bridge's own (selftest never_stuck).
      then(() => {
        st().starting = true;                                  // clicked, and the bridge was busy: a batch that ran nothing
        window.rivet.receive({ type: 'other', event: { step: 'batch', status: 'done', batch: { ids, ran: [], refused: ids, ticked: true, stopped: false } } });
        check(!st().starting, 'refused as a whole: Update now is alive again');
        st().starting = true;                                  // clicked, a password was typed, and then nothing could start
        window.rivet.receive({ type: 'run', run: { id: 0, phase: 'asking', ticked: true, items: ['dnf:nano'], ids, lanes: [] } });
        window.rivet.receive({ type: 'run', run: null });
        window.rivet.receive({ type: 'error', msg: 'The updates could not start: No space left on device. Nothing was changed.' });
        check(st().view === 'updates' && /No space left/.test(txt('.toast')) && !st().starting && st().ewTicked.size === 2, 'it could not start after the password: one line over the list, the ticks stay');
        const lane = { id: 'pc', kind: 'pc', label: 'This PC', ids, now: null, over: true, ran: ids, refused: [], skipped: [], held: [], left: [], done: [], waits: null };
        window.rivet.receive({ type: 'other', event: { step: 'batch', status: 'done', batch: { ids, later: ['npm:x', 'npm:y'], ran: ids, refused: [], ticked: true, stopped: false, lanes: [lane] } } });
        check(/One run takes 2 rows\. 2 more wait for the next run; they stay ticked\.$/.test(txt('.toast')), 'more rows than one run takes: ' + txt('.toast'));
      }, 2);
      then(() => q('[data-action="update-now"]').click(), 1);
      until(() => q('.ew-bulk-run'), 'the ticked rows start in place', () => {
        log('running: view=' + st().view + ' group="' + txt('.ew-bulk-run') + '" in ' + (q('.ew-bulk-run').closest('.ew-group') || {}).dataset?.group);
        check(st().view === 'updates' && !st().apply, 'no system run: the list stays');
        check(/^Updating 1 of 2/.test(txt('.ew-bulk-run')) && q('.ew-bulk-run').closest('.ew-group').dataset.group === 'pc' && !!q('.ew-bulk-run [data-action="ew-bulk-stop"]'), 'This PC says Updating 1 of 2, with Stop after this one');
        check(!q('.ew-confirm'), 'pnpm (major) runs without its in-row confirmation');
        scrollTo(q('.ew-group[data-group="pc"]'), 20);
      });
      then(() => shot(SC + '-running-' + theme()), 6);
      until(() => !st().ewBatch && !st().run, 'the ticked run ends', () => {
        const res = ids.map(id => id + '=' + ((runOf(id) || {}).className || 'none'));
        log('done: ' + res.join(' ') + ' toast="' + txt('.toast') + '"');
        check(ids.every(id => runOf(id) && runOf(id).classList.contains('ok')), 'both rows show their outcome in place');
        check(/^Other software: 2 done\.$/.test(txt('.toast')), 'one toast line sums it up');
        check(!st().ewTicked.size && nowCount() === '0', 'the rows that ran are no longer ticked: Update now 0');
        scrollTo(q('.ew-group[data-group="pc"]'), 20);
      });
      then(() => shot(SC + '-done-' + theme()), 8);
      toggleTheme();
      then(() => shot(SC + '-done-' + theme()), 8);
    } else {
      then(() => {
        // watch closely (the fake system run can end within one driver tick): every view the page passes
        // through, and whether an Other row had started while the system run was on screen
        const w = setInterval(() => {
          if (st().view === 'applying') { sawApplying = true; if (st().ewRuns[ids[0]]) ranDuringApply = true; if (st().ewRuns[ids[1]] || (st().run && st().run.lanes.some(l => l.id === 'ha' && l.now === ids[1]))) haDuringApply = true; }
          if (st().view !== 'applying' && st().view !== 'updates') clearInterval(w);
        }, 10);
        q('[data-action="update-now"]').click();
      }, 1);
      until(() => st().view === 'done', 'the system run ends', () => {
        check(sawApplying && !ranDuringApply && haDuringApply, 'this PC\'s row waited for the system run; Home Assistant\'s did not (2026-12-30)');
      });
      if (SC === 'other-tick-fail') {
        then(() => {
          log('fail: h1="' + txt('main h1') + '" then="' + txt('.then-held') + '" buttons=' + heroBtns().map(b => b.textContent.trim() + (b.disabled ? '(disabled)' : '')).join('|'));
          check(/fail/i.test(txt('main h1')) && st().apply.held.join() === ids[0], 'the system run failed');
          check(txt('.then-held') === 'The 1 ticked Other software update of this PC did not run because the system update failed. It is still ticked.', 'one plain line says this PC\'s row did not run');
          check(heroBtns().every(b => b.disabled) && txt('.then-note') === 'The buttons below work when Home Assistant is finished.', 'Fix it, Check again and Back are grey, and one line says what they wait for: ' + txt('.then-note'));
          shot(SC + '-waits-' + theme());
        }, 2);
        until(() => st().run && st().run.phase === 'over', 'Home Assistant finishes on its own', () => {
          check(Object.keys(st().ewRuns).join() === ids[1] && qa('.ew-then .ew-row').map(r => r.dataset.id).join() === ids[1] && runOf(ids[1]).classList.contains('ok'), 'Home Assistant\'s row ran and is on the result screen');
          check(heroBtns().every(b => !b.disabled), 'the result buttons are live (nothing else runs)');
        });
        then(() => shot(SC + '-result-' + theme()), 8);
        toggleTheme();
        then(() => shot(SC + '-result-' + theme()), 8);
        then(() => q('[data-action="back-to-list"]').click(), 2);
        until(() => st().view === 'updates' && q('.ew-row'), 'back on the list', () => {
          check(row(ids[0]).querySelector('.cb.on') && st().ewTicked.size === 1, 'the row that did not run is still ticked');
          check(nowCount() === String(st().selected.size + 1), 'and still counted: ' + nowCount());
          scrollTo(q('.ew-h'), 10);
        });
        then(() => shot(SC + '-list-after-' + theme()), 8);
      } else {
        until(() => q('.ew-then .ew-bulk-run'), 'the ticked rows start on the result screen', () => {
          log('result: h1="' + txt('main h1') + '" then="' + txt('.ew-then .ew-sub') + '" buttons=' + heroBtns().map(b => b.textContent.trim() + (b.disabled ? '(disabled)' : '')).join('|'));
          check(/^Updating 1 of 1/.test(txt('.ew-then [data-place="pc"] .ew-bulk-run')) && qa('.ew-then [data-action="ew-bulk-stop"]').length === 1, 'This PC\'s card says Updating 1 of 1, and there is one Stop');
          check(qa('.ew-then .ew-row').map(r => r.dataset.id).join() === ids.join(), 'it lists exactly the ticked rows, in order');
          check(heroBtns().length > 0 && heroBtns().every(b => b.disabled && /still updating/.test(b.title)), 'Done / Restart now are disabled with the reason meanwhile');
          check(/^The buttons below work when this PC (is|and Home Assistant are) finished\.$/.test(txt('.then-note')), 'and a line says what for: ' + txt('.then-note'));
          shot(SC + '-running-' + theme());
        });
        until(() => st().apply && st().apply.thenState === 'done', 'the ticked rows finish', () => {
          const res = ids.map(id => id + '=' + ((runOf(id) || {}).className || 'none'));
          log('then done: ' + res.join(' ') + ' sum="' + txt('.then-sum') + '"');
          check(ids.every(id => runOf(id) && runOf(id).classList.contains('ok')), 'each row shows its outcome on the result screen');
          check(qa('.then-sum').map(e => e.textContent).join() === '2 done,1 done,1 done', 'the sub-heading sums it up: 2 done');
          check(heroBtns().every(b => !b.disabled), 'Done is live again');
          check(!st().ewTicked.size, 'the rows that ran are no longer ticked');
        });
        then(() => shot(SC + '-result-' + theme()), 8);
        toggleTheme();
        then(() => shot(SC + '-result-' + theme()), 8);
        then(() => check(ids.every(id => runOf(id) && runOf(id).classList.contains('ok')), 'the outcome stays on the result screen after the re-check'), 6);
        then(() => q('.hero .actions [data-action="restart-later"]').click(), 2);
        until(() => st().view === 'updates' && q('.ew-row'), 'back on the list', () => {
          check(qa('.ew-row .cb.on').length === 0 && nowCount() === String(st().selected.size), 'nothing in Other software is ticked any more: ' + nowCount());
        });
      }
    }
  }

  // 2026-11-10: Home Assistant core, investigated (the REAL ha_core.py in qa/fake-collect.py, canned notes,
  // qa/fake-claude.py) and installed through the REAL elsewhere_apply.run_core against fake_ha.py:
  //   other-hacore       MQTT is in use -> red "Touches MQTT and Automation…" (AI); install -> the
  //                      restart is expected -> back on 2026.11.1 -> UPDATED.
  //   other-hacore-none  nothing in use is touched -> amber MONTHLY "4 breaking changes, none touch…";
  //                      install -> restart -> back on the OLD version: rolled back, red, Fix it offered.
  if (/^other-hacore/.test(SC)) {
    const CORE = 'ha:update.home_assistant_core_update', none = SC === 'other-hacore-none';
    const grp = () => q('.ew-group[data-group="ha"]');
    let sawRestart = false;
    then(() => push(nothingPending), 3);
    then(() => {
      const r = row(CORE), it = st().doc.elsewhere.items.find(i => i.id === CORE);
      log('core row: ' + txt('.name', r) + ' ' + txt('.ver', r) + ' {' + txt('.badge', r) + '/' + r.querySelector('.badge').className + '} btn=' + btnText(CORE) + ' hint="' + txt('.ew-hint', r) + '"');
      shapeChecks(st().doc);
      check(it.core_check && it.core_check.status === 'checked', 'the row carries the investigation (status checked by the real backend)');
      check(txt('.badge', r) === 'MONTHLY' && r.querySelector('.badge').classList.contains(none ? 'minor' : 'major'), none ? 'badge MONTHLY in amber (a monthly release is never below yellow)' : 'badge MONTHLY in red (it touches an integration in use)');
      check(none ? /^Suggested ?4 breaking changes, none touch an integration you use\.$/.test(txt('.ew-hint', r))
        : /^Suggested ?2 of 4 breaking changes touch what you use\. Canned answer from qa\/fake-claude\.py \(core-touches\)\.$/.test(txt('.ew-hint', r)), 'the one plain line, from the real check');
      check(!!r.querySelector('.ew-hint .ai-tag') && r.querySelector('.ew-hint').classList.contains('bad') === !none, 'tagged Suggested; red text only when it touches something');
      check(btnText(CORE) === 'Install in HA' && !!r.querySelector('.cb[data-action="ew-tick"]'), 'Install in HA, and a checkbox for Update now');
      check(!(grp().querySelector('.ew-bulk') || { title: '' }).title.includes('Core'), 'core is not in "Update the safe ones"');
      scrollTo(grp(), 20);
    }, 2);
    then(() => shot(SC + '-row-' + theme()), 8);
    // details: what touches what, the releases read, the notes link
    then(() => row(CORE).click(), 2);
    then(() => {
      const x = q(`.ew-expand[data-id="${CORE}"]`);
      log('details: "' + txt('.ew-core', x).slice(0, 300) + '"');
      check(/4 breaking changes in the notes/.test(txt('.ew-core', x)) && /checked against \d+ integrations/.test(txt('.ew-core', x)), 'details: how many changes, against how many integrations');
      check(none ? !x.querySelector('.ew-core-touches') : qa('.ew-core-touches li', x).length === 2 && /MQTT/.test(txt('.ew-core-touches', x)), none ? 'no touch list when nothing is touched' : 'details: each touch with what changes and what to do');
      check(/Read: 2026\.11 \(4 breaking\) · 2026\.11\.1 \(0 breaking\)/.test(txt('.ew-core-rels', x)), 'details: the releases read, each a link');
      check(/release notes/.test(txt('.meta a', x)), 'and the release-notes link');
      scrollTo(row(CORE), 40);
    }, 2);
    then(() => shot(SC + '-details-' + theme()), 8);
    then(() => row(CORE).click(), 2);
    // 2026-12-29: ticking core just ticks it (the tick is the consent), a second click unticks
    then(() => row(CORE).querySelector('.cb[data-action="ew-tick"]').click(), 2);
    then(() => {
      const c = row(CORE).querySelector('.cb[data-action="ew-tick"]');
      check(st().ewTicked.has(CORE) && c.classList.contains('on') && !q('.ew-confirm'), 'one click ticks core for Update now, no panel');
      scrollTo(grp(), 20);
    }, 2);
    then(() => shot(SC + '-ticked-' + theme()), 8);
    toggleTheme();
    then(() => shot(SC + '-ticked-' + theme()), 8);
    toggleTheme();
    then(() => {
      row(CORE).querySelector('.cb[data-action="ew-tick"]').click();
    }, 2);
    then(() => {
      const c = row(CORE).querySelector('.cb[data-action="ew-tick"]');
      check(!st().ewTicked.has(CORE) && !q('.ew-confirm'), 'a second click unticks it');
      check(/runs last and restarts Home Assistant/.test(c.title), 'the checkbox title says what the tick will do');
    }, 1);
    // Install in HA -> the confirmation (nothing runs) -> Cancel -> again -> Install and restart
    then(() => row(CORE).querySelector('[data-action="ew-update"]').click(), 2);
    then(() => {
      const c = q(`.ew-confirm[data-id="${CORE}"]`);
      log('confirm: "' + txt('p', c) + '" | "' + txt('.cmd', c) + '"');
      check(!!c && !runOf(CORE), 'Install in HA asks first and runs nothing yet');
      check(/Install Home Assistant 2026\.11\.1\?/.test(txt('p', c)) && /restarts/.test(txt('p', c)) && /backup/.test(txt('p', c)), 'it says what happens: a restart, a config check, a backup');
      check(/check_config, then update\.install update\.home_assistant_core_update 2026\.11\.1 \(backup first\)/.test(txt('.cmd', c)), 'the exact calls');
      check(txt('[data-action="ew-go"]', c) === 'Install and restart' && c.querySelector('[data-action="ew-go"]').classList.contains(none ? 'primary' : 'danger'), 'Install and restart (red when it touches something)');
      check(!!c.querySelector('[data-action="open-url"]') && /release-202611/.test(c.querySelector('[data-action="open-url"]').dataset.url), 'Release notes ↗ right there');
      scrollTo(row(CORE), 40);
    }, 2);
    then(() => shot(SC + '-confirm-' + theme()), 8);
    toggleTheme();
    then(() => shot(SC + '-confirm-' + theme()), 8);
    then(() => q(`.ew-confirm[data-id="${CORE}"] [data-action="ew-cancel"]`).click(), 2);
    then(() => check(!q('.ew-confirm') && !runOf(CORE), 'Cancel closes it and runs nothing'), 1);
    then(() => row(CORE).querySelector('[data-action="ew-update"]').click(), 2);
    then(() => q(`.ew-confirm[data-id="${CORE}"] [data-action="ew-go"]`).click(), 1);
    until(() => runOf(CORE) && /restarting, this is expected/.test(txt('.st', runOf(CORE))), 'Home Assistant goes away (expected)', () => {
      sawRestart = true;
      log('restarting: "' + txt('.st', runOf(CORE)) + '" log="' + txt('.ew-log', runOf(CORE)).slice(0, 200) + '"');
      check(/check_config/.test(txt('.ew-log', runOf(CORE))) && /update\/install/.test(txt('.ew-log', runOf(CORE))), 'the stream shows check_config, then the install call');
      check(qa('.ew-row [data-action="ew-update"]:not(:disabled)').length === 0 && qa('.ew-remove[data-action="ew-remove"]:not(:disabled)').length === 0
        && qa('.ew-row .cb[data-action="ew-tick"]').length > 0, 'no other row action may start while core runs');
      scrollTo(row(CORE), 40);
      shot(SC + '-restarting-' + theme());
    });
    until(() => runOf(CORE) && /^ew-run (ok|fail)/.test(runOf(CORE).className), 'the core install ends', () => {
      const r = runOf(CORE);
      log('end: ' + r.className + ' "' + txt('.st', r) + '"');
      check(sawRestart, 'the restart was shown as expected, not as a failure');
      if (none) {
        check(r.classList.contains('fail') && /came back on 2026\.10\.4, not 2026\.11\.1.*rolled back/.test(txt('.st', r)), 'back on the old version: failed, says Home Assistant rolled back');
        check(!!r.querySelector('[data-action="ew-fix"]'), 'and offers Fix it');
      } else {
        check(r.classList.contains('ok') && /Home Assistant is now 2026\.11\.1 and running/.test(txt('.st', r)), 'back on the new version and running: done');
        check(txt('.badge', row(CORE)) === 'UPDATED' && /now 2026\.11\.1/.test(txt('.ver', row(CORE))), 'the row reads UPDATED, now 2026.11.1');
      }
      scrollTo(row(CORE), 40);
    });
    then(() => shot(SC + '-done-' + theme()), 8);
    toggleTheme();
    then(() => shot(SC + '-done-' + theme()), 8);
  }

  // 2026-12-29: Home Assistant OS from its row, the row made by the REAL collect_ha and installed by the REAL
  // ha_system.py against fake_ha.py, which reboots its "VM" (its port really closes):
  //   first   Install in HA, no question: it comes back on the OLD version -> red, says so, can be tried again
  //   then    ticked together with Samba share, the OS first: Samba runs first, the OS last -> UPDATED
  if (SC === 'other-haos') {
    const OS = 'ha:update.home_assistant_operating_system_update', SAMBA = 'ha:update.samba_share_update';
    const grp = () => q('.ew-group[data-group="ha"]');
    const cb = (id) => row(id).querySelector('.cb[data-action="ew-tick"]');
    let samba = '';
    then(() => push(nothingPending), 3);
    then(() => {
      const r = row(OS);
      log('os row: ' + txt('.name', r) + ' ' + txt('.ver', r) + ' {' + txt('.badge', r) + '/' + r.querySelector('.badge').className + '} btn=' + btnText(OS) + ' hint="' + txt('.ew-hint', r) + '"');
      shapeChecks(st().doc);
      check(btnText(OS) === 'Install in HA' && !!cb(OS), 'Install in HA and a checkbox, like an add-on');
      check(r.querySelector('.badge').classList.contains('minor') && txt('.ew-hint', r) === 'Installing reboots the Home Assistant VM, about 5 minutes without your automations.', 'amber, and one line says what it costs');
      check(r.dataset.safe === '0' && !(grp().querySelector('.ew-bulk') || { title: '' }).title.includes('Operating'), 'never in "Update the safe ones"');
      scrollTo(grp(), 20);
    }, 2);
    then(() => shot(SC + '-row-' + theme()), 8);
    toggleTheme();
    then(() => { scrollTo(grp(), 20); shot(SC + '-row-' + theme()); }, 8);
    then(() => row(OS).click(), 2);
    then(() => {
      const x = q(`.ew-expand[data-id="${OS}"]`);
      check(/check_config, then update\.install update\.home_assistant_operating_system_update 18\.4 \(backup first\)/.test(txt('.notes', x)) && /waits until the VM has rebooted/.test(x.textContent), 'details: the exact calls and what Rivet waits for');
      check(/reboots the Home Assistant VM/.test(txt('.ew-about', x)), 'details: what it costs is still there');
      scrollTo(row(OS), 40);
    }, 2);
    then(() => shot(SC + '-details-' + theme()), 8);
    then(() => row(OS).click(), 2);
    then(() => row(OS).querySelector('[data-action="ew-update"]').click(), 1);
    then(() => check(!q('.ew-confirm') && !!runOf(OS), 'the click runs it: no question'), 1);
    until(() => runOf(OS) && /VM is rebooting, this is expected/.test(txt('.st', runOf(OS))), 'the VM goes away (expected)', () => {
      check(/check_config/.test(txt('.ew-log', runOf(OS))) && /update\/install/.test(txt('.ew-log', runOf(OS))), 'the stream shows check_config, then the install call');
      scrollTo(row(OS), 40);
      shot(SC + '-rebooting-' + theme());
    });
    until(() => runOf(OS) && /^ew-run (ok|fail)/.test(runOf(OS).className), 'the first install ends', () => {
      log('end 1: ' + runOf(OS).className + ' "' + txt('.st', runOf(OS)) + '"');
      check(runOf(OS).classList.contains('fail') && /came back on HA OS 18\.3, not 18\.4: the update did not take/.test(txt('.st', runOf(OS))), 'back on the old version: failed, and says what is running');
      check(btnText(OS) === 'Install in HA' && !!cb(OS), 'the row can be tried again');
      scrollTo(row(OS), 40);
    });
    // the fake check after the run swaps the "up to date" page for the full list: scroll after that
    then(() => scrollTo(row(OS), 40), 8);
    then(() => shot(SC + '-failed-' + theme()), 8);
    toggleTheme();
    then(() => scrollTo(row(OS), 40), 3);
    then(() => shot(SC + '-failed-' + theme()), 8);
    then(() => { cb(OS).click(); }, 2);
    then(() => {
      check(st().ewTicked.has(OS) && !q('.ew-confirm'), 'a tick is a tick: no question');
      cb(SAMBA).click();
    }, 2);
    then(() => {
      check(st().ewTicked.has(OS) && st().ewTicked.has(SAMBA), 'both ticked, the OS first');
      q('[data-action="update-now"]').click();
    }, 1);
    until(() => runOf(OS) && runOf(OS).classList.contains('running'), 'the OS starts', () => {
      samba = (runOf(SAMBA) || {}).className || 'none';
      check(/ ok/.test(samba), 'Samba share was done before the OS started (' + samba + ')');
    });
    until(() => runOf(OS) && /^ew-run (ok|fail)/.test(runOf(OS).className) && !st().ewBatch, 'the ticked run ends', () => {
      log('end 2: ' + runOf(OS).className + ' "' + txt('.st', runOf(OS)) + '"');
      check(runOf(OS).classList.contains('ok') && /is now 18\.4, and Home Assistant is running again/.test(txt('.st', runOf(OS))), 'on the new version, and running again');
      check(/that worked before still do/.test(txt('.st', runOf(OS))), 'and what worked before was compared');
      check(txt('.badge', row(OS)) === 'UPDATED' && /now 18\.4/.test(txt('.ver', row(OS))) && !st().ewTicked.size, 'the row reads UPDATED, now 18.4, and is no longer ticked');
      scrollTo(row(OS), 40);
    });
    then(() => shot(SC + '-done-' + theme()), 8);
    toggleTheme();
    then(() => { scrollTo(row(OS), 40); shot(SC + '-done-' + theme()); }, 8);
  }

  // QA_CUT=n (env of qa-e2e.sh): run only the first n steps, to bisect a failure
  if (typeof QA_CUT !== 'undefined') { steps.length = QA_CUT; log('cut at ' + QA_CUT + ' steps'); }
  let i = 0, tries = 0, started = false;
  const iv = setInterval(() => {
    if (wait > 0) { wait--; return; }
    if (!started) { if (!q('.ew-row')) return; started = true; }
    if (i >= steps.length) {
      const anims = document.getAnimations ? document.getAnimations().filter(a => a.playState === 'running') : [];
      log('running animations at the end: ' + anims.length + (anims.length ? ' (' + anims.map(a => (a.animationName || '?') + ' on .' + String((a.effect && a.effect.target && a.effect.target.className) || '').replace(/\s+/g, '.')).join(', ') + ')' : ''));
      clearInterval(iv); log(bad ? bad + ' check(s) failed' : 'all checks passed'); log(bad ? 'DRIVER FAILED' : 'DRIVER DONE'); return;
    }
    const [fn, w, what] = steps[i];
    let r;
    try { r = fn(); } catch (e) { bad++; log('CHECK FAILED: step ' + i + ' threw ' + e); r = undefined; }
    if (r === 'again') { if (++tries > 75) { bad++; log('CHECK FAILED: waited too long for: ' + what); tries = 0; i++; } return; }
    tries = 0; i++; wait = w;
    if (Date.now() - t0 > LIMIT_MS) { log('DRIVER TIMEOUT at step ' + i); clearInterval(iv); }
  }, 200);
})();
