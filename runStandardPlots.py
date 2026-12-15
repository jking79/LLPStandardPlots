#!/usr/bin/env python3
"""Make the latecut2p25 standard plot families with shared dataset loading."""
import argparse
import gc
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parent
CONFIGS = {
    'BigGuy': {
        '1d': ['1d_ms_rs_crdata_vs_sig_uncompressed', '1d_met_datacr_uncompressed',
               '1d_timesig_crdata_vs_sig_uncompressed'],
        '2d': ['2d_dataCR_uncompressed', '2d_signal_uncompressed_v38'],
        'grid': ['2d_dataCR_grid_uncompressed'],
        'datamc': ['datamc_sv_promptpho_uncompressed'],
    },
    'LittleGuy': {
        '1d': ['1d_risr_ptisr_crdata_vs_sig_compressed', '1d_risr_svonly_compressed'],
        '2d': ['2d_dataCR_compressed', '2d_signal_compressed_v38'],
        'grid': ['2d_dataCR_grid_compressed'],
        'datamc': ['datamc_sv_promptpho_compressed'],
    },
}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models', nargs='+', choices=list(CONFIGS), default=list(CONFIGS))
    p.add_argument('--plots', nargs='+', choices=['1d', '2d', 'grid', 'datamc', 'all'], default=['all'],
                   help='all selects 1d, 2d and grid; add datamc explicitly for auxiliary Data/MC plots')
    p.add_argument('--workers', type=int, default=8)
    p.add_argument('--verbose', action='store_true')
    p.add_argument('--dry-run', action='store_true', help='List selected YAMLs without reading datasets')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.workers < 1:
        parser().error('--workers must be at least 1')
    if Path.cwd().resolve() != REPO:
        parser().error(f'Run this script from {REPO}')
    families = ['1d', '2d', 'grid'] if 'all' in args.plots else []
    families = list(dict.fromkeys(families + [f for f in args.plots if f != 'all']))
    jobs = {model: [(family, REPO / 'config' / f'{stem}_vAdjAmp_latecut2p25.yaml')
                    for family in families for stem in CONFIGS[model][family]]
            for model in dict.fromkeys(args.models)}
    for model, configs in jobs.items():
        print(f'{model}: {len(configs)} plot configurations')
        for family, config in configs:
            if not config.is_file():
                raise FileNotFoundError(config)
            print(f'  {family}: {config.relative_to(REPO)}')
    if args.dry_run:
        return 0

    import ROOT
    import main as standard
    import grid_plots
    from src.grid import load_grid_config
    from src.plot_session import PlotSession
    from src.plotter import Plotter2D

    ROOT.gROOT.SetBatch(True)
    original_plot_2d = Plotter2D.plot_2d
    original_argv = sys.argv

    def run(config, session, prepare=False):
        sys.argv = ['main.py', '--input-config', str(config), '--workers', str(args.workers)]
        if args.verbose:
            sys.argv.append('--verbose')
        standard.main(load_session=session, prepare_only=prepare)

    try:
        for model, configs in jobs.items():
            session = PlotSession()
            print(f'Planning shared selections for {model}', flush=True)
            for _, config in configs:
                run(config, session, prepare=True)
            session.preload()
            for family, config in configs:
                print(f'Rendering {config.name}', flush=True)
                Plotter2D.plot_2d = original_plot_2d
                if family == 'grid':
                    grid_plots._install(*load_grid_config(str(config), None))
                try:
                    run(config, session)
                finally:
                    Plotter2D.plot_2d = original_plot_2d
                    ROOT.gROOT.GetListOfCanvases().Delete()
            del session
            gc.collect()
    finally:
        sys.argv = original_argv
        Plotter2D.plot_2d = original_plot_2d
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
