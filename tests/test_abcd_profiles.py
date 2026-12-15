"""Profile provenance and native ROOT asymmetric yield/ratio bands."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import ROOT
from src import tf_closure as tc

ROOT.gROOT.SetBatch(True)
CL = 0.6826894921370859


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.card = self.base/'card.txt'
        self.card.write_text('matching card')
        self.profile = self.base/'intervals.json'
        self.bin = SimpleNamespace(name='target')
        self.leg = SimpleNamespace(abcd_profile_intervals=self.profile,
            abcd_profile_channels=(), mask_name='all_validation',
            masked_fit_result=self.base/'fitDiagnostics_masked_all_validation.root',
            abcd=[SimpleNamespace(target_bins=[self.bin])])
        self.item = {'status':'ok', 'prediction':10., 'lower':7., 'upper':15.,
            'error_lo':3., 'error_hi':5., 'confidence_level':CL, 'delta_nll_cutoff':.5,
            'conditional_endpoints':{'lower':{'delta_nll':.5}, 'upper':{'delta_nll':.5}}}
        self.doc = {'schema':'llpcombine-masked-abcd-profile-v1', 'status':'ok',
            'method':'profile_likelihood', 'target_observations_used':False, 'signal_strength':0.,
            'request':{'mask':'all_validation', 'masked_channels':['target'], 'confidence_level':CL,
                       'provenance':{'card_sha256':hashlib.sha256(self.card.read_bytes()).hexdigest()}},
            'intervals':{'target':self.item}}

    def read(self):
        self.profile.write_text(json.dumps(self.doc))
        return tc.read_abcd_profile_intervals(self.leg,[self.bin])

    def test_valid_interval_and_legacy_fallback(self):
        self.assertEqual(self.read()['target']['error_hi'],5.)
        self.leg.abcd_profile_intervals=None
        self.assertEqual(tc.read_abcd_profile_intervals(self.leg,[self.bin]),{})
        self.assertEqual(tc.prediction_errors({'error':4.}),(4.,4.))

    def test_wrong_card_or_mask_cannot_supply_intervals(self):
        self.card.write_text('changed card')
        with self.assertRaisesRegex(ValueError,'provenance'):
            self.read()
        self.doc['request']['provenance']['card_sha256']=hashlib.sha256(self.card.read_bytes()).hexdigest()
        self.doc['request']['mask']='other_mask'
        with self.assertRaisesRegex(ValueError,'mask'):
            self.read()

    def test_nested_robust_fit_can_use_explicit_card_without_relaxing_hash_check(self):
        nested=self.base/'band_stability_all_validation/toys_10000/seed_12345'
        nested.mkdir(parents=True)
        self.leg.masked_fit_result=nested/'fitDiagnostics_masked_all_validation_bands_t10000_s12345.root'
        with self.assertRaisesRegex(ValueError,'masked_fit_datacard'):
            self.read()
        self.leg.masked_fit_datacard=self.card
        self.assertEqual(self.read()['target']['error_lo'],3.)
        self.card.write_text('different card')
        with self.assertRaisesRegex(ValueError,'provenance'):
            self.read()

    def test_target_data_use_or_unmasked_target_is_rejected(self):
        self.doc['target_observations_used']=True
        with self.assertRaisesRegex(ValueError,'excluding target'):
            self.read()
        self.doc['target_observations_used']=False
        self.doc['request']['masked_channels']=[]
        with self.assertRaisesRegex(ValueError,'hold out'):
            self.read()

    def test_missing_or_unchecked_interval_fails(self):
        self.doc['intervals']={}
        with self.assertRaisesRegex(ValueError,'Missing valid'):
            self.read()
        self.doc['intervals']={'target':self.item}
        self.item['conditional_endpoints']['upper']['delta_nll']=.8
        with self.assertRaisesRegex(ValueError,'endpoint checks'):
            self.read()

    def test_interval_order_and_central_prediction_are_checked(self):
        self.item['upper']=8.
        with self.assertRaisesRegex(ValueError,'ordering'):
            self.read()
        with self.assertRaisesRegex(ValueError,'central prediction'):
            tc.apply_abcd_profile({'prediction':11.,'error':1e8},self.item)

    def test_native_graphs_use_asymmetric_errors_in_yield_and_ratio(self):
        class CaptureDrawer(tc.Drawer):
            def __init__(self):
                super().__init__(None,[])
                self.graphs=[]
                self.frames=[]
            def header(self,*args,**kwargs):
                pass
            def graph(self,*args,**kwargs):
                graph=super().graph(*args,**kwargs)
                self.graphs.append(graph)
                return graph
            def frame(self,*args,**kwargs):
                frame=super().frame(*args,**kwargs)
                self.frames.append(frame)
                return frame
            def save(self,*args):
                pass
        drawer=CaptureDrawer()
        prediction=tc.apply_abcd_profile({'prediction':10.,'error':1e8},self.item)
        row=dict(prediction,label='VR',observed=12)
        tc._draw_yield_comparison(drawer,'profile_test','test',[row],[],self.base/'plot')
        yield_band,ratio_band=drawer.graphs[0],drawer.graphs[2]
        self.assertAlmostEqual(yield_band.GetErrorYlow(0),3.)
        self.assertAlmostEqual(yield_band.GetErrorYhigh(0),5.)
        self.assertAlmostEqual(ratio_band.GetErrorYlow(0),.3)
        self.assertAlmostEqual(ratio_band.GetErrorYhigh(0),.5)
        self.assertLess(drawer.frames[0].GetMaximum(),100.)
        drawer._keep[0].Close()


if __name__=='__main__':
    unittest.main()
