"""Exclude only the confirmed empty adjAmp source, before scheduling any work."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.input_config import KNOWN_EMPTY_SKIMS, _expand_globs, filter_known_empty_inputs
from src.loader import DataLoader
from src import tf_closure as tc
import main

EMPTY=next(iter(KNOWN_EMPTY_SKIMS))
GOOD=EMPTY.replace('ver1','ver2')
REMOTE='root://cmseos.fnal.gov//store/user/lpcsusylep/malazaro/KUCMSSkims/skims_vAdjAmp/'


class EmptyInputTests(unittest.TestCase):
    def test_globs_drop_empty_keep_neighbor(self):
        with patch('src.input_config._expand_xrootd_glob',return_value=[REMOTE+EMPTY,REMOTE+GOOD]):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(_expand_globs([REMOTE+'MET_Run2016B*']),[REMOTE+GOOD])

    def test_v54_and_unrelated_empty_files_are_kept(self):
        old=EMPTY.replace('__fullskim_adjampres.root','__llpCombineSkim.root')
        self.assertEqual(filter_known_empty_inputs([REMOTE+GOOD,'/tmp/'+old,'/tmp/empty.root']),
                         [REMOTE+GOOD,'/tmp/'+old,'/tmp/empty.root'])

    def test_explicit_inputs_and_directories(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in [EMPTY,GOOD]: (Path(folder)/name).touch()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main.expand_input_paths([str(Path(folder)/EMPTY)]),[])
                self.assertEqual(main.expand_input_paths([folder]),[str(Path(folder)/GOOD)])
                self.assertEqual(main.expand_input_paths([REMOTE+EMPTY]),[])

    def test_loader_does_not_open_or_schedule_excluded_file(self):
        loader=DataLoader(n_workers=8)
        with patch.object(loader,'_load_one_file') as reader:
            with contextlib.redirect_stdout(io.StringIO()):
                event,custom=loader.load_data_unified([REMOTE+EMPTY],[],['selCMet > 150'],True)
        reader.assert_not_called()
        self.assertEqual(event,{})
        self.assertEqual(custom,{'CustomRegion1':{}})
        self.assertEqual(loader.loading_summary['files_processed'],0)

    def test_closure_does_not_open_excluded_file(self):
        with patch.object(tc,'ROOT') as root:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tc.count([REMOTE+EMPTY],'kuSkimTree',{'leg':{'a':'selCMet > 150'}}),{'leg':{'a':0}})
            root.RDataFrame.assert_not_called()

if __name__=='__main__':unittest.main()
