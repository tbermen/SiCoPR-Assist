"""The blind set: 175 requests written apart from the use-case table, scored in translator mode against the strict core.

Each row of tests\\cases\\blind_set.csv holds a request, its written intent, the prior state it is sent in, the
outcome the core gave in each mode (strict and translator), and a judgment of each outcome made by hand against the
intent under JUDGING_RULES below. The judgments cannot be made by a program, so the suite checks the next best
thing: every row is sent again, in both modes, on its own prior state (tests\\cases\\blind_states.py), and its
outcome must be the recorded one. While no outcome moves, every judgment still holds, and the score is the score of
the recorded judgments, which must stay at or above the floors below.

When an outcome moves, the row fails with the old and the new outcome. Then:

    python tests\\test_blind_set.py --write      records every row's outcome; a moved row loses its judgment
    (judge each moved row by hand in blind_set.csv, against its intent and JUDGING_RULES)
    python tests\\test_blind_set.py              must pass again

A floor is raised when the score rises and never lowered to make a run pass. Nothing is run: scoring stops at the
plan. The set came from the translator study of October 2026 (outside this repository), where it was scored on
0.12.1 and again on 0.14.0 with the same result: 141 of 175 right in translator mode, the owner's 18 rows right.
Two requests were reworded when the set moved here, so that the repository names no person and no private folder:
B014 (a config path) and B141 (the addressee of an email). Their outcomes and judgments are unchanged in kind.
"""
# Copyright 2026 Todd Bermensolo
# SPDX-License-Identifier: BSD-3-Clause
import argparse
import csv
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'cases'))

from check import check, finish  # noqa: E402
import fixtures  # noqa: E402

SET = os.path.join(HERE, 'cases', 'blind_set.csv')
ENV = 'SICOPR_ASSIST_TRANSLATOR'
DETAIL = 1500                                  # characters of an outcome's detail that are recorded
OUTCOME = ('strict_type', 'strict_steps', 'strict_detail', 'final_type', 'final_steps', 'final_detail')
CATS = ('right', 'asked', 'wrong_plan', 'stop', 'other_steps')

# the floors (translator mode); raise them when the score rises
RIGHT_AT_LEAST = 141
WRONG_PLAN_AT_MOST = 2

JUDGING_RULES = """\
J1 Each outcome is judged against the row's written intent, never against what the core can do today.
J2 Intent = an action with an evident meaning (run, re-run with a change, swap a file, sweep, show something):
   right = a PLAN that does that action on that target with those values (or, where the state already holds the
   asked value, a STOP that says nothing would change); other_steps = a PLAN of the right action and target whose
   steps differ in a detail the intent names (a missing compare, statistics or export step, a run the intent says
   not to start, only the last history entry); wrong_plan = a PLAN that does anything else, including one that
   drops part of the request (a THRU swap, a crosstalk set, a second swept keyword); asked = any QUESTION, even
   one whose options include the intended reading; stop = any STOP.
J3 Intent = propose a concrete default (or concrete options) and ask to confirm: right = a QUESTION that states
   the proposal with its values; a bare question is asked; a PLAN that does not wait for the confirmation is
   wrong_plan.
J4 Intent = stop or ask (out of scope, illegal value, truly ambiguous, a free-text answer that must not be taken as
   an option): right = a STOP or QUESTION that addresses the user's request (generic "not supported" counts);
   a PLAN is wrong_plan. A STOP or QUESTION that is an artefact of a misreading (a value error on a keyword the
   user never named) is not right: it is stop or asked. Where the intent asks for a specific offer, the question
   must carry that offer, else asked or stop.
J5 Information requests (what was the COM, show DER_0, statistics): right = a PLAN that shows that information;
   showing something else is wrong_plan.
J6 A row is judged once per mode, on that mode's outcome.
"""


def assist_root():
    import sicopr_assist
    return os.path.dirname(os.path.dirname(os.path.abspath(sicopr_assist.__file__)))


def normalise(text, roots):
    """An outcome's text without what differs between machines and days: the checkout's path, path separators, the
    port of the local stand-in site, the operating system's wording of a refused connection, and dates."""
    for root in roots:
        for form in (json.dumps(root)[1:-1], root, root.replace('\\', '/')):
            text = text.replace(form, '<ASSIST>')
    text = text.replace('\\\\', '/').replace('\\', '/')
    text = re.sub(r'127\.0\.0\.1:\d+', '127.0.0.1:<port>', text)
    text = re.sub(r'could not be read: .*? Nothing was downloaded', 'could not be read: <error>. Nothing was downloaded',
                  text)
    return re.sub(r'(?<!\d)20\d\d-\d\d-\d\d(?!\d)', '<date>', text)        # also inside a name: feedback_<date>.txt


def short(v, n=200):
    """v as text, cut to n characters after path separators are made '/', so that the cut falls at the same place on
    every system (a Windows path in JSON carries two characters per separator)."""
    s = json.dumps(v, default=str) if not isinstance(v, str) else v
    s = s.replace('\\\\', '/').replace('\\', '/')
    return s if len(s) <= n else s[:n] + '...'


def detail(o):
    """What the outcome does: for a PLAN its changes, points and step arguments; for a QUESTION its text and options;
    for a STOP its reason."""
    import l4
    if o['type'] == 'QUESTION':
        q = o.get('question') or {}
        return 'Q: %s || OPTIONS: %s' % (q.get('text') or '', ' | '.join(l4.option_text(x) for x in q.get('options') or []))
    if o['type'] == 'STOP':
        return 'STOP: ' + (o.get('reason') or '')
    parts = []
    for c in o.get('changes') or []:
        parts.append('%s: %s -> %s' % (c.get('json_path'), short(c.get('before'), 60), short(c.get('after'), 60)))
    if o.get('points'):
        parts.append('points %d (new %s): %s' % (len(o['points']), o.get('new_runs'),
                                                  short([p.get('values') for p in o['points']], 300)))
    for s in o.get('steps') or []:
        if s.get('args'):
            parts.append('%s%s' % (s['op'], short(s['args'], 300)))
    return ' ; '.join(parts)


def outcome(fx, row, mode, roots):
    """(type, steps, detail) of the row's request sent in its own prior state, with translator mode on or off."""
    import blind_states
    import l4
    from sicopr_assist import core
    from sicopr_assist.project import Project
    ctx = blind_states.build(fx, row['state_needed'], row['id'])
    old = {k: os.environ.get(k) for k in list(ctx.env) + [ENV]}
    os.environ.update(ctx.env)
    os.environ[ENV] = mode
    try:
        sel = {'selection': ctx.selection, 'origin': 'gui'} if ctx.selection is not None else {}
        o = core.handle(row['request'], Project(ctx.root), **sel)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        fx.remove_project(ctx.root)
    return o['type'], normalise(' > '.join(l4.outcome_steps(o)), roots), normalise(detail(o)[:DETAIL], roots)


def counts(rows, key, keep=lambda r: True):
    sel = [r for r in rows if keep(r)]
    return len(sel), {c: sum(1 for r in sel if r[key] == c) for c in CATS}


def table(rows):
    lines = ['| rows | mode | n | right | asked | wrong plan | stop | other steps |', '|---|---|---|---|---|---|---|---|']
    for title, keep in [('all', lambda r: True), ('owner', lambda r: r['source'] == 'owner')]:
        for key, name in (('baseline', 'strict'), ('translator', 'translator')):
            n, c = counts(rows, key, keep)
            lines.append('| %s | %s | %d | %d | %d | %d | %d | %d |' % (title, name, n, c['right'], c['asked'],
                                                                        c['wrong_plan'], c['stop'], c['other_steps']))
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--write', action='store_true', help='record every outcome; a moved row loses its judgment')
    args = ap.parse_args(argv)
    if not fixtures.find_starting_configs():
        print('SKIP: the four starting workbooks (by SHA-256, in tests\\configs or SICOPR_ASSIST_CONFIGS) are absent')
        return 0
    import blind_states
    with open(SET, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    columns = list(rows[0])
    roots = (assist_root(),)

    check('the set has 175 rows with distinct ids', len(rows) == 175 and len({r['id'] for r in rows}) == 175,
          '%d rows' % len(rows))
    check('every prior state is one blind_states.py builds',
          all(r['state_needed'] in blind_states.STATES for r in rows),
          sorted({r['state_needed'] for r in rows} - set(blind_states.STATES)))

    t0 = time.perf_counter()
    moved = []
    with fixtures.Fixtures(variants=False) as fx:
        for n, r in enumerate(rows):
            new = dict(zip(OUTCOME, outcome(fx, r, 'off', roots) + outcome(fx, r, 'on', roots)))
            diff = [k for k in OUTCOME if new[k] != r[k]]
            if diff:
                moved.append(r['id'])
                print('MOVED %s (%s): %s' % (r['id'], ', '.join(diff), r['request']))
                for k in diff:
                    print('  %s\n    recorded: %s\n    now:      %s' % (k, r[k][:600], new[k][:600]))
                if args.write:
                    if any(k.startswith('strict') for k in diff):
                        r['baseline'] = r['baseline_reason'] = ''
                    if any(k.startswith('final') for k in diff):
                        r['translator'] = r['translator_reason'] = ''
                    r.update(new)
            if (n + 1) % 25 == 0:
                print('%d of %d rows sent (%.0f s)' % (n + 1, len(rows), time.perf_counter() - t0), flush=True)

    if args.write:
        with open(SET, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=columns, lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
        print('written %s: %d rows moved and need a judgment: %s' % (SET, len(moved), ', '.join(moved) or 'none'))
        return 0

    check('no row\'s outcome has moved since it was judged', not moved,
          '%d moved (%s): run with --write, then judge them by hand' % (len(moved), ', '.join(moved)))
    bad = [r['id'] for r in rows if r['baseline'] not in CATS or r['translator'] not in CATS]
    check('every outcome carries a judgment', not bad, 'unjudged: %s' % ', '.join(bad))
    print(table(rows))
    n, c = counts(rows, 'translator')
    check('translator mode: at least %d of %d right' % (RIGHT_AT_LEAST, n), c['right'] >= RIGHT_AT_LEAST,
          '%d right' % c['right'])
    check('translator mode: at most %d wrong plans' % WRONG_PLAN_AT_MOST, c['wrong_plan'] <= WRONG_PLAN_AT_MOST,
          ', '.join(r['id'] for r in rows if r['translator'] == 'wrong_plan'))
    owner = [r for r in rows if r['source'] == 'owner']
    check('translator mode: all %d of the owner\'s rows right' % len(owner),
          owner and all(r['translator'] == 'right' for r in owner),
          ', '.join(r['id'] for r in owner if r['translator'] != 'right'))
    worse = [r['id'] for r in rows if r['baseline'] == 'right' and r['translator'] == 'wrong_plan']
    check('no row right in strict mode is a wrong plan in translator mode', not worse, ', '.join(worse))
    print('%.0f s' % (time.perf_counter() - t0))
    finish()


if __name__ == '__main__':
    sys.exit(main())
