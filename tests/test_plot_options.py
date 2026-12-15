"""Keep explicit plot choices distinct from omitted CLI options."""
import sys
import unittest
from unittest.mock import patch

import main
from src.input_config import apply_config_to_args


class PlotOptionTests(unittest.TestCase):
    def parse(self, *options):
        with patch.object(sys, 'argv', ['main.py', *options]):
            return main.parse_arguments()

    def test_explicit_all_overrides_ratio_yaml(self):
        args = self.parse('--plots', 'all')
        apply_config_to_args(args, {'plots': ['ratio']})
        self.assertEqual(args.plots, ['all'])

    def test_explicit_subset_overrides_yaml(self):
        args = self.parse('--plots', '1d', '2d')
        apply_config_to_args(args, {'plots': ['ratio']})
        self.assertEqual(args.plots, ['1d', '2d'])

    def test_omitted_option_uses_yaml(self):
        args = self.parse()
        apply_config_to_args(args, {'plots': ['ratio']})
        self.assertEqual(args.plots, ['ratio'])

    def test_no_yaml_defaults_to_all_before_processing(self):
        args = self.parse('--signal', 'unused.root')
        class StopBeforeLoading(Exception):
            pass
        with patch.object(main, 'parse_arguments', return_value=args), \
             patch.object(main.ModeConfig, 'get', side_effect=StopBeforeLoading):
            with self.assertRaises(StopBeforeLoading):
                main.main()
        self.assertEqual(args.plots, ['all'])


if __name__ == '__main__':
    unittest.main()
