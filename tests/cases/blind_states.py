"""The prior state of each blind-set request (blind_set.csv, column state_needed), built with the harness's own
seeding (prior_states.py: seed_run, seed_batch, select, fetch_env), never by running COM.

Every state starts from the fixture layout (data\\config.xlsx = the shipped 802.3dj KR workbook Case1,
data\\thru.s4p = the synthetic THRU). Where a request names real channel files, the project holds a placeholder
folder under the same relative path, data\\public\\channels\\akinwale_3dj_01_2310, with THRU files of four lengths
(BPK 300, 500, 1200 and 1400 mm), each with three FEXT and four NEXT files named as in the IEEE public area; every
file is a synthetic Touchstone file (make_s4p.py), the THRUs of their own lengths. A few rows name files of their
own; EXTRAS adds exactly those, to that row's project only.

    ctx = blind_states.build(fx, state_needed, row_id)
    ctx.root, ctx.selection (None outside the GUI)

Moved here from the translator study of October 2026 (its blind_states.py) when the blind set joined the suite.
"""
# Copyright 2026 Todd Bermensolo
# SPDX-License-Identifier: BSD-3-Clause
import os

import fixtures
import prior_states as ps
from sicopr_assist import core
from sicopr_assist.project import Project, history_record

LABEL = 'Case1'
AK = os.path.join('public', 'channels', 'akinwale_3dj_01_2310')        # under data\
LENGTHS = (300, 500, 1200, 1400)
ROLES = ['thru1'] + ['xtalk%d_Fext' % k for k in (1, 2, 3)] + ['xtalk%d_Next' % k for k in (4, 5, 6, 7)]


def ak_name(length, role='thru1'):
    return 'Tx_NPC_250mm_32AWG_BPK_%dmm_27AWG_BPK_250mm_32AWG_NPC_Rx_%s.s4p' % (length, role)


def ak_rel(length, role='thru1'):
    """The path under the project folder, as the history records it."""
    return 'data\\' + AK.replace('/', '\\') + '\\' + ak_name(length, role)


def ak_folder(ctx):
    for L in LENGTHS:
        for role in ROLES:
            src = ctx.fx.thru_of(float(L)) if role == 'thru1' else ctx.fx.thru
            fixtures.link_or_copy(src, ctx.data(os.path.join(AK, ak_name(L, role))))


def ak_channels(length=300, xtalk=False):
    out = [(ak_rel(length), 'thru')]
    if xtalk:
        out += [(ak_rel(length, r), 'fext') for r in ROLES[1:4]] + [(ak_rel(length, r), 'next') for r in ROLES[4:]]
    return out


def run_on(ctx, length=300, xtalk=False, values=None, phrase=None):
    """One seeded run on the placeholder channel folder; values = overrides applied on top of the prior config."""
    chans = ak_channels(length, xtalk)
    if not values:
        return ps.seed_run(ctx, phrase=phrase or 'Run COM on %s with data\\config.xlsx' % chans[0][0], channels=chans)
    before = ctx.prior_wc
    return ps.seed_run(ctx, phrase=phrase or 'Re-run with ' + ' and '.join('%s = %s' % kv for kv in values.items()),
                       wc=ps.with_values(before, values), overrides=ps.overrides_of(before, values),
                       steps=ps.CHANGE_PLAN, channels=chans)


def batch_on(ctx, phrase, points, xtalk=False):
    """A finished batch on the placeholder THRU (prior_states.seed_batch, with the channels of this folder)."""
    p = ctx.project
    base = ctx.prior_wc
    chans = ak_channels(300, xtalk)
    prior = run_on(ctx, xtalk=xtalk)
    recs, rids = [], []
    for values in points:
        jvals = {ps.json_path_of(k): v for k, v in values.items()}
        wc = ps.with_values(base, values)
        if wc == base:
            recs.append({'values': jvals, 'run_id': prior, 'new': False, 'reused_from': prior, 'skipped': None})
            rids.append(prior)
            continue
        rid = ps.seed_run(ctx, wc=wc, record=False, channels=chans)
        recs.append({'values': jvals, 'run_id': rid, 'new': True, 'reused_from': None, 'skipped': None})
        rids.append(rid)
    src = ctx.data('config.xlsx')
    p.append_history(history_record(
        phrase=phrase, pattern='seeded', outcome='PLAN', status='ok',
        plan=ps.plan(('build_matrix', 'validate_config', 'run_batch', 'batch_summary'), points=recs,
                     new_runs=sum(1 for r in recs if r['new'])),
        source={'path': ctx.rel(src), 'sha256': ps.sha(src)},
        channels=[{'path': os.path.join(*c.split('\\')), 'sha256': ps.sha(os.path.join(ctx.root, *c.split('\\'))),
                   'role': r} for c, r in chans],
        run_ids=rids, points=recs, sicopr={'sha256': ps.engine.engine_sha256(), 'release': ps.engine.default_release()}))
    ctx.prior_wc = base
    return rids


def gui(ctx, thru=None, fext=(), nxt=()):
    """The selection as the panel (api.clean_selection) hands it: config, THRU, FEXT, NEXT, and the Run tab's two
    options, both off."""
    ps.select(ctx, thru=thru, fext=fext, nxt=nxt)
    ctx.selection['options'] = {'export_mat': False, 'eye_under_mlse': False}


def gui_with_crosstalk(ctx):
    ps.xtalk_folder(ctx)
    gui(ctx, thru=os.path.join('ch', 'b300_thru1.s4p'), fext=[os.path.join('ch', n) for n in ps.XT_FEXT],
        nxt=[os.path.join('ch', n) for n in ps.XT_NEXT])


QUESTION_PHRASE = 'Run the selected config and channel.'


def question_open(ctx):
    """The GUI with a config selected and no channel file; the core has asked (row SL03) and the question is open."""
    gui(ctx)
    o = core.handle(QUESTION_PHRASE, Project(ctx.root), origin='gui', selection=ctx.selection)
    assert o['type'] == 'QUESTION' and Project(ctx.root).read_pending(), o


def thru_only(ctx):
    ak_folder(ctx)
    run_on(ctx)


def crosstalk_done(ctx):
    ak_folder(ctx)
    run_on(ctx, xtalk=True, phrase='Re-run with crosstalk.')


def one_override(ctx):
    thru_only(ctx)
    run_on(ctx, values={'DER_0': 1e-4})


def n_runs(n):
    def build(ctx):
        thru_only(ctx)
        for v in [{'DER_0': 1e-4}, {'SNR_TX': 32.5}, {'C_b': '[0.2e-4 0.2e-4]'}, {'sigma_RJ': 0.02}][:n - 1]:
            run_on(ctx, values=v)
    return build


def cb_sweep(ctx):
    ak_folder(ctx)
    batch_on(ctx, 'Re-run the setup, but sweep C_b from 0.1e-4 to 0.5e-4 in 0.5e-5 steps.',
             [{'C_b': '[%s %s]' % (v, v)} for v in ('1e-05', '1.5e-05', '2e-05', '2.5e-05', '3e-05', '3.5e-05',
                                                    '4e-05', '4.5e-05', '5e-05')])


def srj_sweep(ctx):
    ak_folder(ctx)
    batch_on(ctx, 'Sweep sigma_RJ from 0.01 to 0.03 in 0.01 steps.', [{'sigma_RJ': v} for v in (0.01, 0.02, 0.03)])


def xtalk_sweep(ctx):
    ak_folder(ctx)
    batch_on(ctx, 'Sweep f_b 100, 106.25, 112.5 with crosstalk', [{'f_b': v} for v in (100, 106.25, 112.5)],
             xtalk=True)


def picked_other(ctx):
    thru_only(ctx)
    gui(ctx, thru=os.path.join(AK, ak_name(500)))


def two_thrus(ctx):
    ak_folder(ctx)
    run_on(ctx, 300)
    run_on(ctx, 500, phrase='Re-run with %s' % ak_rel(500))


STATES = {
    'nothing run yet in the project': ps.base_layout,
    'nothing run yet; the project folder holds exactly one config workbook and one .s4p': ps.base_layout,
    'nothing run yet; the THRU folder holds matching FEXT and NEXT files': ps.base_layout,   # files: EXTRAS B030
    'a config workbook is in the project': ps.base_layout,
    'any state': thru_only,                                    # a project in use, with history
    'a config workbook is in the project; network available': ps.fetch_env,
    'a thru-only run has been done with a config workbook and a THRU file': thru_only,
    'a run has been done with a config and a THRU file that has matching FEXT and NEXT files in the same folder':
        thru_only,
    'a run has been done with a config whose workbook has more than one package block (package A and package B)':
        thru_only,
    'a run has been done; the THRU folder holds several THRU files of different lengths': thru_only,
    'a run has been done; the THRU folder holds channels of several lengths': thru_only,
    'a run with crosstalk (THRU plus FEXT and NEXT files) has been done': crosstalk_done,
    'a run has been done and at least one parameter was overridden since the source workbook': one_override,
    'two or more runs with different THRU files have been done': two_thrus,
    'at least four runs exist': n_runs(4),
    'at least five runs exist': n_runs(5),
    'several runs or a sweep have been done in the project': cb_sweep,
    'a sweep of C_b has been done': cb_sweep,
    'a sweep of sigma_RJ has been done': srj_sweep,
    'a sweep with crosstalk has been done': xtalk_sweep,
    'the GUI is open with a config chosen in the Config tab and a THRU (and possibly FEXT/NEXT) picked in the Run tab':
        gui_with_crosstalk,
    'a run has been done; the engineer has since picked a different THRU in the Run tab': picked_other,
    'the tool has just asked a QUESTION and is waiting for the answer': question_open,
}


def _cfg(other):
    return lambda ctx, dst: fixtures.link_or_copy(ctx.fx.configs[other], ctx.data(dst))


def _thru(length=None):
    return lambda ctx, dst: fixtures.link_or_copy(ctx.fx.thru_of(float(length)) if length else ctx.fx.thru,
                                                  ctx.data(dst))


def _root(make):
    """The same, at the project folder rather than under data\\."""
    return lambda ctx, dst: make(ctx, os.path.join('..', dst))


EXTRAS = {
    'B001': [(_cfg('Case3'), r'public\configs\com_workbooks_1368case\config_com_dj_200G_CAKR_178_PKGB_06_2_2025__Case3.xlsx'),
             ('ak', None)],
    'B014': [(_cfg('Case1'), r'configs\updated\config_com_dj_200G_CAKR_178_PKGA_06_2_2025__Case1.xlsx')],
    'B027': [(_thru(300), 'thru_300mm.s4p'), (_cfg('Case1'), 'config_kr.xlsx')],
    'B028': [(_thru(), 'Tx_Rx_thru1.s4p'), (_cfg('Case1'), r'configs\kr_case1.xlsx')],
    'B029': [(_root(_thru()), 'thru.s4p'), (_root(_cfg('Case1')), 'config.xlsx')],
    'B030': [(_cfg('Case1'), 'config_com_dj_200G_CAKR_178_PKGA_06_2_2025__Case1.xlsx'),
             (_thru(1000), r'ch\bp_1000mm_thru.s4p'), (_thru(), r'ch\bp_1000mm_fext1.s4p'),
             (_thru(), r'ch\bp_1000mm_fext2.s4p'), (_thru(), r'ch\bp_1000mm_next1.s4p')],
    'B081': [(_thru(), r'ch\fext_a1.s4p')],
    'B082': [(_thru(), 'fext1.s4p'), (_thru(), 'next1.s4p'), (_thru(), 'next2.s4p')],
    'B086': [(_thru(1500), 'thru_long.s4p')],
    'B088': [(_thru(500), 'thru_500mm.s4p')],
    'B120': [(_cfg('Case1'), 'cfg_c2m.xlsx')],
}


def build(fx, state, rid):
    ctx = ps.Ctx(fx, LABEL)
    STATES[state](ctx)
    for make, dst in EXTRAS.get(rid, []):
        if make == 'ak':
            ak_folder(ctx)
        else:
            dst = os.path.join(*dst.split('\\'))           # written with backslashes; a separator on every system
            os.makedirs(os.path.dirname(os.path.normpath(ctx.data(dst))), exist_ok=True)
            make(ctx, dst)
    return ctx
