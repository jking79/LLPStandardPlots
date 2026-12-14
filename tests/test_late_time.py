"""Tests of entry alignment, timing substitution, strict caches and mixed selections.

Run with python3 -m unittest discover -s tests -v (PyROOT, Uproot and Awkward required).
"""
import json
from pathlib import Path
import tempfile
import unittest
import awkward as ak
import numpy as np
import uproot
from src.late_time import TimingSidecars, settings_from_config
from src.loader import DataLoader
from src import tf_closure as tc
from src.selections import is_blinded_selection
import yaml

HERE = Path(__file__).resolve().parents[1]
ALGORITHM = str(HERE.parent / 'LLPCombine/macro/late_time_sidecar.py')


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'skim.root'
        self.side = self.base / 'side.root'
        self.manifest = self.base / 'sidecar_manifest.json'
        self.settings = {'cut': 2.25, 'manifest': str(self.manifest), 'algorithm': ALGORITHM,
                         'background': 'recompute'}
        self.n = 4
        # Only entry 0 has MET below threshold; entry 1 is prompt at 2.5 but late at 2.25.
        self.arrays = {'evtFillWgt': np.ones(4), 'selCMet': np.array([100., 200., 300., 400.]),
                       'nBaseLinePhotons': np.array([1, 1, 0, 1], dtype=np.uint32),
                       'baseLinePhoton_WTimeSig': ak.Array([[0.], [2.3], [], [3.]]),
                       'baseLinePhoton_Phi': ak.Array([[0.3], [0.3], [], [0.3]]),
                       'baseLinePhoton_isoANNScore': ak.Array([[0.99], [0.99], [], [0.99]]),
                       'baseLinePhoton_beamHaloCNNScore': ak.Array([[0.], [0.], [], [0.]])}
        for prefix in ['nblEq1','nblEq2','nblValEq1','nblValEq2']:
            for iso in ['MedIsoPhotons','TightIsoPhotons']:
                self.arrays[prefix+iso] = np.zeros(4, dtype=np.uint32)
        self.arrays.update({'Flag_MetFilters': np.ones(4, dtype=np.bool_),
                            'Flag_hemVeto': np.zeros(4, dtype=np.bool_),
                            'Trigger_PFMET120_PFMHT120_IDTight': np.ones(4, dtype=np.bool_),
                            'rjrPTS': ak.Array([[100.]]*4)})
        # Stale flags intentionally disagree; replacement must occur before filtering.
        self.arrays['nblNonpromptPhotons'] = np.zeros(4,dtype=np.uint32)
        self.arrays['passNPhoGe1SelectionLateSignal'] = np.zeros(4,dtype=np.bool_)
        with uproot.recreate(self.source) as f:
            f.mktree('kuSkimTree', self.arrays)
        self.manifest.write_text(json.dumps({'format_version':1,'tree_name':'kuSkimTree',
            'late_time_cut':2.25,'inputs':[{'source':str(self.source),'sidecar':'/old/lpc/side.root','entries':4}]}))
        self.timing = TimingSidecars(self.settings)
        self.values = self.timing.algorithm().calculate(ak.Array(self.arrays), 0, 2.25)
        self.write_side()

    def write_side(self):
        with uproot.recreate(self.side) as f:
            f.mktree('kuSkimTree', self.values)

    def test_raw_ranges_relocation_and_substitution(self):
        with uproot.open(self.source) as f:
            chunks = list(self.timing.iter_chunks(f['kuSkimTree'], ['evtFillWgt','selCMet'],str(self.source),2))
        self.assertEqual([len(c['evtFillWgt']) for c in chunks],[2,2])
        np.testing.assert_array_equal(np.concatenate([c['nblNonpromptPhotons'] for c in chunks]),[0,1,0,1])
        self.assertEqual(chunks[0]['selCMet'][0],100)

    def test_bad_alignment_and_count_rejected(self):
        self.values['latecut_2p25_source_entry'][1] = 0
        self.write_side()
        with uproot.open(self.source) as f:
            with self.assertRaisesRegex(ValueError,'alignment'):
                list(self.timing.iter_chunks(f['kuSkimTree'],['evtFillWgt'],str(self.source),2))
        next(iter(self.timing.records.values()))['entries']=3
        with uproot.open(self.source) as f:
            with self.assertRaisesRegex(ValueError,'count mismatch'):
                list(self.timing.iter_chunks(f['kuSkimTree'],['evtFillWgt'],str(self.source),2))

    def test_missing_and_wrong_cut_rejected(self):
        with self.assertRaisesRegex(ValueError,'No .* sidecar'):
            self.timing.record(self.base/'another.root')
        bad=dict(self.settings,cut=2.5)
        with self.assertRaisesRegex(ValueError,'does not match'):
            TimingSidecars(bad)

    def test_background_recompute_matches_sidecar(self):
        timing=TimingSidecars(self.settings,'background')
        with uproot.open(self.source) as f:
            chunks=list(timing.iter_chunks(f['kuSkimTree'],['evtFillWgt'],str(self.source),2))
        for name in self.timing.fields():
            np.testing.assert_array_equal(np.concatenate([c[name] for c in chunks]),self.values['latecut_2p25_'+name])
        with self.assertRaises(ValueError):
            TimingSidecars(dict(self.settings,background='error'),'background')

    def test_root_and_array_counts_agree(self):
        sel={'leg':{'late':'passNPhoGe1SelectionLateSignal == 1',
                    'prompt':'nblNonpromptPhotons == 0'}}
        counts=tc.count([str(self.source)],'kuSkimTree',sel,timing=self.timing)
        self.assertEqual(counts,{'leg':{'late':2,'prompt':2}})

    def test_strict_cache_reuse_across_focused_masks(self):
        path=self.base/'counts.json'
        sel={'leg':{'a':'nblNonpromptPhotons == 0','b':'selCMet > 150'}}
        tc.save_counts(path,{'leg':{'a':2,'b':3}},sel,[str(self.source)],self.timing.provenance)
        self.assertEqual(tc.load_counts(path,{'leg':{'a':sel['leg']['a']}},provenance=self.timing.provenance)['leg']['a'],2)
        with self.assertRaises(ValueError):
            tc.load_counts(path,{'leg':{'a':'nblNonpromptPhotons > 0'}},provenance=self.timing.provenance)
        with self.assertRaises(ValueError):
            tc.load_counts(path,sel,provenance={'late_time_cut':2.5})

    def test_empty_source_preserves_manifest_pair(self):
        empty = self.base/'empty.root'
        with uproot.recreate(empty) as f:
            f.mktree('kuSkimTree', {name: values[:0] for name,values in self.arrays.items()})
        with uproot.recreate(self.side) as f:
            f.mktree('kuSkimTree', {name: values[:0] for name,values in self.values.items()})
        self.manifest.write_text(json.dumps({'format_version':1,'tree_name':'kuSkimTree',
            'late_time_cut':2.25,'inputs':[{'source':str(empty),'sidecar':str(self.side),'entries':0}]}))
        timing=TimingSidecars(self.settings)
        counts=tc.count([str(empty)],'kuSkimTree',{'leg':{'late':'nblNonpromptPhotons > 0'}},timing=timing)
        self.assertEqual(counts,{'leg':{'late':0}})
        with uproot.open(empty) as f:
            self.assertEqual(list(timing.iter_chunks(f['kuSkimTree'],['evtFillWgt'],str(empty),2)),[])

    def test_loader_filters_after_substitution(self):
        class ProbeLoader(DataLoader):
            def _get_branches_for_mode(self): return ['evtFillWgt','selCMet','nblNonpromptPhotons']
            def _extract_values(self,data,mask,is_data,**kwargs): return {'rjr_Ms':data['selCMet'][mask]}
            def _process_extracted_data(self,values): return values
        loader=ProbeLoader()
        loader.late_time_settings=self.settings
        loader.input_category='data'
        _,custom=loader.load_data_unified([str(self.source)],[],['nblNonpromptPhotons > 0'],is_data=True)
        np.testing.assert_array_equal(custom['CustomRegion1'][str(self.source)]['rjr_Ms'],[200.,400.])

    def test_mixed_low_and_high_boundaries_and_blinding(self):
        loader=DataLoader()
        for leg,threshold in [('uncompressed',450),('compressed',400)]:
            cfg=yaml.safe_load((HERE/'config'/f'2d_dataCR_{leg}_vAdjAmp_latecut2p25.yaml').read_text())
            flags=[f for f in cfg['flags'] if f.get('name','').startswith('MixDel')]
            # Eligible events 399/400/449/450/800, plus an ineligible low event.
            sigs=[399,400,449,450,800,399]
            arrays={'evtFillWgt':np.ones(6),'passNPhoGe1SelectionLateSignal':np.ones(6),
                    'HadronicSV_dxySig':[np.array([s]) for s in sigs],
                    'HadronicSV_mass':[np.array([20])]*6,
                    'HadronicSV_passHadronicID':[np.array([1])]*5+[np.array([0])],
                    'LeptonicSV_dxySig':[np.array([])]*6,'LeptonicSV_mass':[np.array([])]*6,
                    'LeptonicSV_passElectronID':[np.array([])]*6,'LeptonicSV_passMuonID':[np.array([])]*6}
            kind='NHad' if leg=='uncompressed' else 'NSV'
            arrays['pass'+kind+'Ge1SelectionLowDxySigCR']=np.array([1,1,1,1,0,0])
            arrays['pass'+kind+'Ge1SelectionHighDxySigSR']=np.array([0,0,0,0,1,0])
            low=loader._parse_simple_cut(flags[0]['cut'],arrays)
            high=loader._parse_simple_cut(flags[1]['cut'],arrays)
            np.testing.assert_array_equal(low,[s<threshold and i<5 for i,s in enumerate(sigs)])
            np.testing.assert_array_equal(high,[s>=threshold and i<5 for i,s in enumerate(sigs)])
            self.assertFalse(is_blinded_selection(flags[0]['cut']))
            self.assertTrue(flags[1]['blind'])

if __name__=='__main__': unittest.main()
