"""Opt-in, entry-aligned timing sidecars for array and ROOT plotting readers."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re

import numpy as np
from src.input_config import eos_to_xrootd, uproot_open


def resolve_path(value, bases):
    path = Path(value).expanduser()
    candidates = [path] if path.is_absolute() else [Path(b) / path for b in bases]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    raise FileNotFoundError(f"Cannot locate {value}; searched: {candidates}")


def settings_from_config(cfg, config_path):
    if not cfg:
        return None
    settings = dict(cfg)
    bases = (Path(config_path).resolve().parent, Path(__file__).resolve().parents[1])
    for key in ('manifest', 'background_manifest', 'algorithm'):
        if settings.get(key):
            settings[key] = resolve_path(settings[key], bases)
    if settings.get('background', 'error') not in ('error', 'recompute'):
        raise ValueError("late_time.background must be error or recompute")
    # Validate cut and manifest immediately, before opening any EOS files.
    TimingSidecars(settings)
    return settings


def source_key(path):
    """Match EOS URL/mount spellings, without matching unrelated files by basename."""
    value = eos_to_xrootd(str(path))
    if value.startswith('root://'):
        # Server aliases are allowed only for the same absolute EOS storage path.
        value = '/' + value.split('://', 1)[1].split('/', 1)[1].lstrip('/')
        return re.sub('/+', '/', value)
    return str(Path(value).resolve())


class TimingSidecars:
    def __init__(self, settings, category='data'):
        self.settings = settings
        self.cut = float(settings['cut'])
        if not np.isfinite(self.cut) or self.cut <= 0:
            raise ValueError('late_time.cut must be finite and positive')
        self.prefix = 'latecut_' + format(self.cut, '.6g').replace('.', 'p') + '_'
        self.category = category
        self.recompute = category == 'background' and not settings.get('background_manifest')
        if self.recompute and settings.get('background', 'error') != 'recompute':
            raise ValueError('Background timing requires background_manifest or explicit background: recompute')
        manifest_path = settings.get('background_manifest') if category == 'background' else settings.get('manifest')
        self.records = {}
        self.manifest = None
        if not self.recompute:
            if not manifest_path:
                raise ValueError(f'No timing sidecar manifest configured for {category}')
            self.manifest_path = Path(manifest_path)
            self.manifest = json.loads(self.manifest_path.read_text())
            if (self.manifest.get('format_version') != 1 or
                self.manifest.get('tree_name') != 'kuSkimTree' or
                float(self.manifest['late_time_cut']) != self.cut):
                raise ValueError('Sidecar manifest format, tree or late-time cut does not match plotting config')
            for row in self.manifest['inputs']:
                key = source_key(row['source'])
                if key in self.records:
                    raise ValueError(f'Duplicate sidecar source: {key}')
                self.records[key] = row

    @property
    def provenance(self):
        rows = sorted((key, int(row['entries']), Path(row['sidecar']).name)
                      for key, row in self.records.items())
        return {'late_time_cut': self.cut, 'sidecars_sha256': hashlib.sha256(
            json.dumps(rows, sort_keys=True).encode()).hexdigest()}

    def record(self, source):
        try:
            row = self.records[source_key(source)]
        except KeyError:
            raise ValueError(f'No {self.cut:g} timing sidecar for {source}') from None
        path = Path(row['sidecar'])
        # scp relocation: preserve the original manifest; resolve its local basename.
        candidates = [path] if path.is_absolute() else [self.manifest_path.parent / path]
        candidates.append(self.manifest_path.parent / path.name)
        for candidate in candidates:
            if candidate.is_file():
                return row, str(candidate.resolve())
        raise FileNotFoundError(f'Missing timing sidecar for {source}: {candidates}')

    def algorithm(self):
        spec = importlib.util.spec_from_file_location('_plot_late_time_algorithm', self.settings['algorithm'])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def fields(self):
        # Share the tested production implementation and its explicit output schema.
        algo = self.algorithm()
        return algo.COUNT_OUTPUTS + algo.BOOL_OUTPUTS

    def iter_chunks(self, tree, branches, source, step_size):
        """Read raw entry ranges, then replace timing branches before ANY event filtering."""
        fields = self.fields()
        branches = set(branches)
        if self.recompute:
            import awkward as ak
            algo = self.algorithm()
            branches.update(algo.INPUT_BRANCHES)
            missing = set(algo.INPUT_BRANCHES) - set(tree.keys())
            if missing:
                raise ValueError(f'Cannot reclassify background {source}: missing {sorted(missing)}')
            start = 0
            for arrays in tree.iterate(sorted(branches), library='ak', step_size=step_size):
                chunk = {}
                for name in arrays.fields:
                    if arrays[name].ndim == 1:
                        chunk[name] = ak.to_numpy(arrays[name])
                    else:
                        objects = np.empty(len(arrays), dtype=object)
                        objects[:] = [np.asarray(v) for v in ak.to_list(arrays[name])]
                        chunk[name] = objects
                values = algo.calculate(arrays, start, self.cut)
                chunk.update({name: values[self.prefix + name] for name in fields})
                start += len(arrays)
                yield chunk
            return
        row, path = self.record(source)
        with uproot_open(path) as side_file:
            side = side_file['kuSkimTree']
            if int(row['entries']) != tree.num_entries or side.num_entries != tree.num_entries:
                raise ValueError(f'Source/sidecar entry count mismatch for {source}')
            required = [self.prefix + name for name in ['source_entry'] + fields]
            missing = set(required) - set(side.keys())
            if missing:
                raise ValueError(f'Missing sidecar branches in {path}: {sorted(missing)}')
            start = 0
            for chunk in tree.iterate(sorted(branches), library='np', step_size=step_size):
                stop = start + len(chunk[next(iter(chunk))])
                values = side.arrays(required, entry_start=start, entry_stop=stop, library='np')
                if not np.array_equal(values[self.prefix + 'source_entry'], np.arange(start, stop)):
                    raise ValueError(f'Sidecar entry alignment failed for {source} at {start}')
                chunk.update({name: values[self.prefix + name] for name in fields})
                start = stop
                yield chunk

    def rdf(self, files, tree_name):
        """Build aligned TChains; validate every entry index before attaching the friend."""
        import ROOT
        chain = ROOT.TChain(tree_name)
        friend = ROOT.TChain('kuSkimTree')
        fields = self.fields()
        print(f'Validating {len(files)} source/sidecar pairs before counting ...', flush=True)
        for index, source in enumerate(files, 1):
            print(f'  [{index}/{len(files)}] {str(source).rsplit("/", 1)[-1]}', flush=True)
            row, path = self.record(source)
            with uproot_open(source) as raw, uproot_open(path) as saved:
                n = raw[tree_name].num_entries
                side = saved['kuSkimTree']
                if int(row['entries']) != n or side.num_entries != n:
                    raise ValueError(f'Source/sidecar entry count mismatch for {source}')
                required = [self.prefix + name for name in ['source_entry'] + fields]
                if set(required) - set(side.keys()):
                    raise ValueError(f'Incomplete sidecar: {path}')
                start = 0
                for arrays in side.iterate([self.prefix + 'source_entry'], library='np', step_size=100000):
                    indices = arrays[self.prefix + 'source_entry']
                    if not np.array_equal(indices, np.arange(start, start + len(indices))):
                        raise ValueError(f'Sidecar entry alignment failed for {source}')
                    start += len(indices)
            if n == 0:
                continue  # skip the SAME empty source/friend pair, retaining manifest coverage
            if not chain.Add(eos_to_xrootd(source)) or not friend.Add(path):
                raise RuntimeError(f'Cannot attach source/sidecar pair: {source}')
        if not chain.GetEntries():
            return None, (chain, friend)
        chain.AddFriend(friend, 'lateTimeSidecar')
        df = ROOT.RDataFrame(chain)
        columns = {str(c) for c in df.GetColumnNames()}
        for name in fields:
            expression = 'lateTimeSidecar.' + self.prefix + name
            df = df.Redefine(name, expression) if name in columns else df.Define(name, expression)
        return df, (chain, friend)
