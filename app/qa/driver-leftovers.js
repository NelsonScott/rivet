/* Driver for qa-e2e.sh leftovers (2026-12-30): every row says who needs the package, and ONE row offers to remove what
 * nothing needs any more. The REAL rivet-collect and rivet-apply on a made-up PC with 35 leftovers. Its tick is never set
 * by Select all / Safe only / Security only; Keep it and Offer it again; then one story per run: dnf would take one more
 * (refused, the updates are in), the password prompt cancelled, stopped half way, one needed again, put back. */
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
    check(/^35 packages nothing needs any more \(86 MB\)$/.test(name()), 'the row: "' + name() + '"');
    check(!cb().classList.contains('on') && qa('.left-row').length === 1, 'one row, not ticked');
    // Part 1: who needs it
    await click(pending('kmodtool'));
    let d = txt('.expand .needs');
    check(d === 'Tool for building kmod packages. Needed by akmod-nvidia and akmods.', 'kmodtool: "' + d + '"');
    show(pending('kmodtool')); await sleep(900); await both('needs-kmodtool'); await click(pending('kmodtool'));
    await click(pending('htop'));
    check(/You installed it\./.test(txt('.expand .needs')), 'htop: "' + txt('.expand .needs') + '"'); await click(pending('htop'));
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
    check(qa('.left-m [data-on="1"]').length === 35 && /Common Trace Format Babel Tower/.test(txt('.left-d')), '35 packages, each with what it is and Keep it');
    show(q('.left-h')); await both('row-open');
    await click('.left-m [data-id="evince-libs.x86_64"]');
    await until(() => /YOU KEEP\s*evince-libs/i.test(txt('.left-d')), 'Keep it: it is under "You keep"');
    const kept = parseInt(name(), 10);
    check(kept < 35 && !q('.left-m [data-on="1"][data-id="evince-libs.x86_64"]') && /LEFT ALONE BY RIVET.*gspell/i.test(txt('.left-d')), 'and what it uses stays with it (' + kept + ' left)');
    show(qa('.left-d h4')[0]); await both('kept');
    await click('.left-m [data-on="0"][data-id="evince-libs.x86_64"]');
    await until(() => /^35 /.test(name()) && !/YOU KEEP/i.test(txt('.left-d')), 'Offer it again: 35');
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
    check(st().view === 'empty' && /^35 /.test(name()) && !cb().classList.contains('on') && q('[data-action="update-now"]').disabled, 'nothing else to update: the row is still there, not ticked');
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
    check(/^23 packages/.test(name()) && /^12 packages removed .* You can put them back until /.test(txt('.left-undo span')), '23 left, 12 can be put back: "' + txt('.left-undo span') + '"');
    await both('undo-offer');
    // run 4: one came back needed
    await click(cb()); await click('[data-action="update-now"]'); await result('run 4 ends');
    check(txt('.hero h1') === 'All done' && /^Removed 22 packages .* poppler-cpp stays: something needs it again\.$/.test(txt('.hero .cause')), 'one needed again: "' + txt('.hero .cause') + '"');
    await both('removed');
    await settled('[data-action="restart-later"]');
    check(!cb() && !q('.left-row[data-action]') && name() === 'Nothing to remove now' && /^34 packages removed/.test(txt('.left-undo span')) && !q('[data-action="update-now"]'), 'nothing left to tick, 34 can be put back');
    await both('all-removed');
    // run 5: put them back
    await click('[data-action="left-undo"]');
    await result('run 5 ends');
    check(st().apply.steps.map(s => s.label).join() === 'Put packages back', 'one step: Put packages back');
    check(txt('.hero h1') === 'All done' && txt('.hero .cause') === 'Put 34 packages back.', 'put back: "' + txt('.hero .cause') + '"');
    await both('put-back');
    await settled('[data-action="restart-later"]');
    check(!row(), 'and they are not offered again');
    log('selected at the start: ' + all + ', theme ' + theme());
  });
})();
