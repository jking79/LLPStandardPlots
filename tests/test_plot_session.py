"""Shared loading must reproduce independent selections and normalization."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import awkward as ak
import numpy as np
import uproot

from src.loader import DataLoader
from src.plot_session import PlotSession
from main import _plan_data_regions


class PlotSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'skim.root')
        with uproot.recreate(self.path) as f:
            f.mktree('kuSkimTree', {
                'selCMet': np.array([100., 220., 310., 410.]),
                'evtFillWgt': np.array([1., 0.5, 2., 1.]),
                'Flag_MetFilters': np.ones(4, dtype=np.bool_),
                'Flag_hemVeto': np.zeros(4, dtype=np.bool_),
                'Trigger_PFMET120_PFMHT120_IDTight': np.ones(4, dtype=np.bool_),
                'rjrPTS': ak.Array([[100.]] * 4),
                'rjr_Ms': ak.Array([[2100.], [1800.], [2300.], [2700.]]),
                'rjr_Rs': ak.Array([[0.2], [0.1], [0.3], [0.4]]),
                'rjrIsr_PtIsr': ak.Array([[250.], [310.], [450.], [600.]]),
                'rjrIsr_RIsr': ak.Array([[0.5]] * 4),
                'rjrIsr_nSVisObjects': np.ones(4, dtype=np.int32),
            })

    def assert_maps_equal(self, left, right):
        self.assertEqual(left.keys(), right.keys())
        for region in left:
            self.assertEqual(left[region].keys(), right[region].keys())
            for path in left[region]:
                self.assertEqual(left[region][path].keys(), right[region][path].keys())
                for variable in left[region][path]:
                    np.testing.assert_array_equal(left[region][path][variable], right[region][path][variable])

    def test_union_matches_independent_and_reads_file_once(self):
        loader = DataLoader(luminosity=137.)
        requests = [(['selCMet > 200'], [None]),
                    (['selCMet > 350', 'selCMet > 200'], [None, None])]
        expected = [loader.load_data_unified([self.path], [], cuts,
                    custom_isr_pt_cuts=pts) for cuts, pts in requests]
        session = PlotSession()
        for cuts, pts in requests:
            session.load(loader, [self.path], [], cuts, custom_isr_pt_cuts=pts)
        original = DataLoader._load_one_file
        calls = []
        def record(instance, *a, **kw):
            calls.append(a[0])
            return original(instance, *a, **kw)
        with patch.object(DataLoader, '_load_one_file', record):
            session.preload()
            for (cuts, pts), reference in zip(requests, expected):
                actual = session.load(loader, [self.path], [], cuts, custom_isr_pt_cuts=pts)
                for a, b in zip(actual, reference):
                    self.assert_maps_equal(a, b)
        self.assertEqual(calls, [self.path])

    def test_isr_thresholds_remain_distinct(self):
        loader = DataLoader(analysis_mode='compressed', isr_pt_cut=300.)
        session = PlotSession()
        for pt in [300., 500.]:
            session.load(loader, [self.path], [], ['selCMet > 150'], custom_isr_pt_cuts=[pt])
        session.preload()
        for pt in [300., 500.]:
            actual = session.load(loader, [self.path], [], ['selCMet > 150'], custom_isr_pt_cuts=[pt])
            expected = loader.load_data_unified([self.path], [], ['selCMet > 150'], custom_isr_pt_cuts=[pt])
            self.assert_maps_equal(actual[1], expected[1])
        with self.assertRaisesRegex(ValueError, 'Unplanned'):
            session.load(loader, [self.path], [], ['selCMet > 150'], custom_isr_pt_cuts=[400.])

    def test_blinding_plan_only_caches_controls_for_data(self):
        loader = DataLoader()
        loader.input_category = 'data'
        sr = 'passNPhoEq1SelectionPromptTightIsoSR == 1'
        cr = 'passNPhoEq1SelectionPromptMedIsoCR == 1'
        flags, cuts, pts, _, _ = _plan_data_regions([], [sr, cr], [True, False],
                                                   [None, None], None, [cr, None], [None, None])
        session = PlotSession()
        session.load(loader, [self.path], flags, cuts, is_data=True, custom_isr_pt_cuts=pts)
        for bucket in session.buckets.values():
            for spec in bucket['files'].values():
                self.assertNotIn(sr, [pair[0] for pair in spec['pairs']])
                self.assertIn(cr, [pair[0] for pair in spec['pairs']])


if __name__ == '__main__':
    unittest.main()
