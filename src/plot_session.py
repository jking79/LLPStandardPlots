"""Reuse extracted selections across several standard plotting configurations."""
import copy
import json
from collections import defaultdict

from src.config import AnalysisConfig
from src.input_config import filter_known_empty_inputs


class PlotSession:
    """Plan selections, read their union, then serve each config its original view.

    Only selections requested by main's data blinding planner enter the data cache.
    Arrays are retained in memory for one analysis and released with this object.
    """

    def __init__(self):
        self.ready = False
        self.buckets = {}

    @staticmethod
    def _key(loader, is_data):
        baseline = {k: v for k, v in vars(AnalysisConfig).items()
                    if k.isupper() and not callable(v)}
        settings = [loader.tree_name, loader.luminosity, loader.analysis_mode,
                    loader.isr_pt_cut, loader.late_time_settings, loader.late_time_cut,
                    loader.input_category, is_data, baseline,
                    vars(loader.selection_manager)]
        return json.dumps(settings, sort_keys=True, default=repr)

    def load(self, loader, file_paths, event_flags, custom_cuts, is_data=False,
             custom_isr_pt_cuts=None):
        files = list(dict.fromkeys(filter_known_empty_inputs(file_paths)))
        thresholds = custom_isr_pt_cuts or [None] * len(custom_cuts)
        if len(thresholds) != len(custom_cuts):
            raise ValueError('Per-cut ISR thresholds must match the cuts')
        pairs = list(zip(custom_cuts, thresholds))
        key = self._key(loader, is_data)
        if not self.ready:
            bucket = self.buckets.setdefault(key, {
                'loader': copy.deepcopy(loader), 'is_data': is_data, 'files': {},
                'events': {}, 'custom': {},
            })
            for path in files:
                lumi = loader.file_luminosities.get(path, loader.luminosity)
                spec = bucket['files'].setdefault(path, {'events': [], 'pairs': [], 'lumi': lumi})
                if spec['lumi'] != lumi:
                    raise ValueError(f'Conflicting luminosities for {path}')
                for flag in event_flags:
                    if flag not in spec['events']:
                        spec['events'].append(flag)
                for pair in pairs:
                    if pair not in spec['pairs']:
                        spec['pairs'].append(pair)
            return {}, {}
        if key not in self.buckets:
            raise ValueError('Plotting settings changed after the shared load was planned')
        bucket = self.buckets[key]
        for path in files:
            spec = bucket['files'].get(path)
            if spec is None or any(f not in spec['events'] for f in event_flags) or any(p not in spec['pairs'] for p in pairs):
                raise ValueError(f'Unplanned plotting selection for {path}')
        loader._track_loading(event_flags, custom_cuts, is_data, len(files))
        events = {flag: {p: bucket['events'][flag][p] for p in files
                         if p in bucket['events'].get(flag, {})} for flag in event_flags}
        custom = {f'CustomRegion{i+1}': {p: bucket['custom'][pair][p] for p in files
                                       if p in bucket['custom'].get(pair, {})}
                  for i, pair in enumerate(pairs)}
        print(f'Reusing shared selections for {loader.input_category}: {len(files)} file(s)')
        return events, custom

    def preload(self):
        if self.ready:
            raise RuntimeError('This plotting session is already loaded')
        for bucket in self.buckets.values():
            loader = bucket['loader']
            # Files with identical requested selections can share one worker pool.
            # Each file appears in exactly one group within a compatible bucket.
            groups = defaultdict(list)
            for path, spec in bucket['files'].items():
                groups[(tuple(spec['events']), tuple(spec['pairs']))].append(path)
                loader.file_luminosities[path] = spec['lumi']
            for (flags, pairs), files in groups.items():
                print(f'Shared load for {loader.analysis_mode} {loader.input_category}: '
                      f'{len(files)} file(s), {len(flags)} flags, {len(pairs)} custom selections', flush=True)
                events, custom = loader.load_data_unified(
                    files, list(flags), [p[0] for p in pairs], is_data=bucket['is_data'],
                    custom_isr_pt_cuts=[p[1] for p in pairs])
                for flag, values in events.items():
                    bucket['events'].setdefault(flag, {}).update(values)
                for i, pair in enumerate(pairs):
                    bucket['custom'].setdefault(pair, {}).update(custom.get(f'CustomRegion{i+1}', {}))
        self.ready = True
