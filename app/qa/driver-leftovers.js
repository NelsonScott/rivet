/* Driver for qa-e2e.sh leftovers (2026-12-30): every row says who needs the package, and ONE row offers to remove what
 * nothing needs any more. The REAL rivet-collect and rivet-apply on a made-up PC: dnf lists 35, six of them are
 * programs a person can start and three only those use, so 26 are in the tick. Remove it too, and Keep it on a program; its tick is never
 * set by Select all / Safe only / Security only; Keep it and Offer it again; then one story per run: dnf would take one more
 * (refused, the updates are in), the password prompt cancelled, stopped half way, one in use by now, put back. */
(function () {
  const { log, q, qa, txt, st, theme, sleep, check, until, shot, start } = QA;
  const both = async (name) => { for (let k = 0; k < 2; k++) { await shot(name); q('#theme-btn').click(); await sleep(500); } };
  const row = () => q('.left-row'), cb = () => q('.left-row .cb'), name = () => txt('.left-row .name'), count = () => txt('[data-action="update-now"] .count');
  const click = async (s) => { (typeof s === 'string' ? q(s) : s).click(); await sleep(200); };
  const show = (e) => { const l = q('#list'); if (l && e) l.scrollTop += e.getBoundingClientRect().top - l.getBoundingClientRect().top - 60; };
  const pending = (n) => q(`.row[data-id="dnf:${n}"], .member[data-id="dnf:${n}"]`);
  const result = async (what) => { await until(() => st().view === 'done', what, 30000); await sleep(400); };
  const off = (b) => b.disabled || b.classList.contains('disabled');
  // the check after a run has to be over before the next tick: the collector's own answer, not the patch of the run
  const settled = async (s) => { const old = st().doc.checked_at; await click(s); await until(() => /updates|empty/.test(st().view) && !st().checking && st().doc.status === 'ok' && st().doc.checked_at !== old, 'the check after it', 20000); await sleep(300); };

  start(async () => {
    await until(() => row(), 'the list is up');
    if (st().routineOpen === false && q('[data-action="toggle-routine"]')) await click('[data-action="toggle-routine"]');
    check(/^26 packages nothing needs any more \(\d\d MB\)$/.test(name()) && txt('.left-h .n') === '26', 'the row: "' + name() + '"');
    check(!cb().classList.contains('on') && qa('.left-row').length === 1, 'one row, not ticked');
    // Part 1: who needs it
    await click(pending('kmodtool'));
    let d = txt('.expand .needs');
    check(d === 'Tool for building kmod packages. Needed by akmod-nvidia and akmods.', 'kmodtool: "' + d + '"');
    show(pending('kmodtool')); await sleep(900); await both('needs-kmodtool'); await click(pending('kmodtool'));
    await click(pending('htop'));
    check(/You installed it\./.test(txt('.expand .needs')), 'htop: "' + txt('.expand .needs') + '"'); await click(pending('htop'));
    const svn = () => qa('#list .row').find(r => /subversion/i.test(txt('.name', r)) && !r.classList.contains('left-row'));      // it and its library are one row
    // a program no package needs: not in the tick until its owner says so
    await click(svn());
    check(/No package needs it\. You may be starting it yourself \(svn, svnadmin, svndumpfilter and 6 more\)\..*Needed by subversion\./.test(txt('.expand .needs')) && !q('.left-tag'), 'an update of a program: "' + txt('.expand .needs') + '", and no tag');
    await click(svn());
    const block = () => q('.left-m.prog') && q('.left-m.prog').parentNode, progs = () => qa('.left-m.prog .name').map(e => txt(e)).join();
    await click(row());
    check(progs() === 'mercurial,flashrom,subversion,nm-connection-editor,vpnc,libjcat' && /PROGRAMS NOTHING NEEDS\s*No package needs these either, but you may be starting them yourself, so they are not part of the tick\./.test(txt(block())), 'six programs in their own block: ' + progs());
    check(/You start it with: hg and hg-ssh/.test(txt(qa('.left-m.prog')[0])) && qa('.left-m.prog').every(r => qa('button', r).map(b => txt(b)).join() === 'Remove it too,Keep it'), 'each with its commands and two answers');
    check(/No program you have running now has them loaded/.test(txt('.left-p')) && !/heuristic|\blane|candidate/i.test(txt('.left-d')), 'and the card says what was looked at');
    show(q('.left-m.prog')); await both('programs');
    // Keep it on a program: an answer too, so the card stops asking about it
    await click('.left-m.prog [data-action="left-keep"][data-id="vpnc.x86_64"]');
    await until(() => /YOU KEEP\s*vpnc/i.test(txt('.left-d')) && !/vpnc/.test(progs()) && /^26 /.test(name()), 'Keep it on a program: under "You keep", out of the block, still 26');
    await click('.left-m [data-on="0"][data-id="vpnc.x86_64"]');
    await until(() => /vpnc/.test(progs()) && !/YOU KEEP/i.test(txt('.left-d')), 'Offer it again: back in the block');
    await click('.left-m.prog [data-action="left-program"][data-id="subversion.x86_64"]');
    await until(() => /^29 /.test(name()) && !/subversion/.test(progs()), 'Remove it too: 29 now, what only it used comes along');
    const line = () => (q('.left-m [data-action="left-keep"][data-on="1"][data-id="subversion.x86_64"]') || document.body).closest('.left-m');
    check(line() && !line().classList.contains('prog') && qa('button', line()).map(b => txt(b)).join() === 'Keep it' && !st().leftTick, 'it is one of them, with the one button they all have, and nothing got ticked');
    show(line()); await both('program-chosen');
    await click(qa('button', line())[0]);
    await until(() => /^26 /.test(name()) && /YOU KEEP\s*subversion/i.test(txt('.left-d')), 'Keep it takes the choice back: 26 again, and you keep it');
    await click('.left-m [data-on="0"][data-id="subversion.x86_64"]');
    await until(() => /subversion/.test(progs()) && !/YOU KEEP/i.test(txt('.left-d')) && /^26 /.test(name()), 'Offer it again: a program in its block, not chosen');
    await click('.left-m.prog [data-action="left-program"][data-id="subversion.x86_64"]');
    await until(() => /^29 /.test(name()), 'and once more Remove it too');
    await click(row());
    const tag = q('.left-tag');
    check(tag && /^Nothing needs this any more/.test(txt(tag)), 'the update of a leftover says so: "' + txt(tag) + '"');
    check(!/Nothing needs/.test(txt(pending('curl'))), 'and curl does not');
    await click(tag); await sleep(200);
    check(q('.left-h').getBoundingClientRect().top < innerHeight - 60, 'its link goes to the row');
    // the bulk buttons never touch it
    const all = st().selected.size;
    for (const a of ['select-security', 'select-safe', 'select-all-global', 'select-all-global']) { const b = q(`[data-action="${a}"]`); if (b && !off(b)) await click(b); check(!st().leftTick, a + ' leaves it alone'); }
    // the details
    await click(row());
    check(qa('.left-m:not(.prog) [data-action="left-keep"][data-on="1"]').length === 29 && qa('.left-m.prog [data-action="left-keep"]').length === 5 && /Common Trace Format Babel Tower/.test(txt('.left-d')), '29 packages, each with what it is and Keep it; the 5 programs left have it too');
    show(q('.left-h')); await both('row-open');
    await click('.left-m [data-id="evince-libs.x86_64"]');
    await until(() => /YOU KEEP\s*evince-libs/i.test(txt('.left-d')), 'Keep it: it is under "You keep"');
    const kept = parseInt(name(), 10);
    check(kept < 29 && !q('.left-m [data-on="1"][data-id="evince-libs.x86_64"]') && /LEFT ALONE BY RIVET.*gspell/i.test(txt('.left-d')), 'and what it uses stays with it (' + kept + ' left)');
    show(qa('.left-d h4')[0]); await both('kept');
    await click('.left-m [data-on="0"][data-id="evince-libs.x86_64"]');
    await until(() => /^29 /.test(name()) && !/YOU KEEP/i.test(txt('.left-d')), 'Offer it again: 29');
    await click(row());
    // run 1: with the updates; dnf would take fwupd along
    while (st().selected.size < 5) await click('[data-action="select-all-global"]');
    await click(cb());
    check(cb().classList.contains('on') && count() === '6' && !q('#overlay .backdrop'), 'ticked: Update now 6, and nothing asks');
    show(q('.left-h')); await both('ticked');
    await click('[data-action="update-now"]');
    await result('run 1 ends');
    check(st().apply.steps.map(s => s.id).join().endsWith('verify,leftovers') && st().apply.byId.leftovers.label === 'Remove what nothing needs', 'the run had its step, last');
    check(/Updated, with a warning/.test(txt('.hero h1')) && /^No leftover was removed: dnf would also remove fwupd\.$/.test(txt('.hero .cause')) && /5 of 5 packages installed/.test(txt('.tally')) && !q('[data-action="fix-it"], .no-claude'), 'one more than planned: refused, the updates are in. "' + txt('.hero .cause') + '"');
    await both('refused');
    await settled('[data-action="restart-later"]');
    check(st().view === 'empty' && /^29 /.test(name()) && !cb().classList.contains('on') && q('[data-action="update-now"]').disabled, 'nothing else to update: the row is still there, not ticked');
    // run 2: the password prompt is cancelled
    await click(cb()); check(count() === '1', 'alone: Update now 1');
    await both('alone');
    await click('[data-action="update-now"]'); await result('run 2 ends');
    check(txt('.hero h1') === 'Nothing was removed' && /cancelled or denied\. No leftover was removed\./.test(txt('.hero .cause')) && !q('[data-action="fix-it"]'), 'cancelled: "' + txt('.hero .cause') + '"');
    await both('cancelled');
    await settled('[data-action="check-now"]');
    // run 3: stops after twelve
    await click(cb()); await click('[data-action="update-now"]');
    await until(() => /Removing|Remove /.test(txt('.step.active .d')), 'it says what it does'); await shot('running');
    await result('run 3 ends');
    check(/^Removed 12 packages nothing needed \(.*\)\. Not removed: /.test(txt('.hero .cause')) && /put them back for 30 days/.test(txt('.hero .cause')), 'half way: "' + txt('.hero .cause') + '"');
    await both('half');
    await settled('[data-action="restart-later"]');
    check(/^17 packages/.test(name()) && /^12 packages removed .* You can put them back until /.test(txt('.left-undo span')), '17 left, 12 can be put back: "' + txt('.left-undo span') + '"');
    await both('undo-offer');
    // run 4: a program has loaded one of them since the last look
    await click(cb()); await click('[data-action="update-now"]'); await result('run 4 ends');
    check(txt('.hero h1') === 'All done' && /^Removed 15 packages .* pipewire-codec-aptx stays: wireplumber is using it right now\. libfreeaptx stays: pipewire-codec-aptx uses it and stays\.$/.test(txt('.hero .cause')), 'one in use by now: "' + txt('.hero .cause') + '"');
    await both('removed');
    await settled('[data-action="restart-later"]');
    check(!cb() && name() === 'Nothing to remove now' && /^No package needs mercurial, flashrom, nm-connection-editor and 2 more, but you may be starting them yourself\./.test(txt('.left-row .verdict')) && /^27 packages removed/.test(txt('.left-undo span')) && !q('[data-action="update-now"]'), 'nothing left to tick, five programs to decide on, 27 can be put back');
    await click(row()); check(/pipewire-codec-aptx\s*wireplumber is using it right now/.test(txt('.left-d')), 'the one in use says who uses it');
    show(qa('.left-d h4').pop()); await both('in-use'); await click(row());
    await both('all-removed');
    // run 5: put them back
    await click('[data-action="left-undo"]');
    await result('run 5 ends');
    check(st().apply.steps.map(s => s.label).join() === 'Put packages back', 'one step: Put packages back');
    check(txt('.hero h1') === 'All done' && txt('.hero .cause') === 'Put 27 packages back.', 'put back: "' + txt('.hero .cause') + '"');
    await both('put-back');
    await settled('[data-action="restart-later"]');
    check(!cb() && name() === 'Nothing to remove now' && !q('.left-undo') && qa('.left-m.prog').length === 0, 'and they are not offered again');
    await click(row()); check(progs() === 'mercurial,flashrom,nm-connection-editor,vpnc,libjcat', 'subversion is back, and is no question any more: ' + progs());
    log('selected at the start: ' + all + ', theme ' + theme());
  });
})();
