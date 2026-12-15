"""Shape-transfer (TF) closure in the validation regions, data only.

The shape-transfer background estimate predicts each signal-region (SR) kinematic bin as
the control-region (CR) yield of that bin times one normalization taken from the anchor bin.
That is valid if the kinematic shape does not depend on the object-level variable that
separates CR from SR (SV d_xy significance, photon isolation). The LLPCombine validation
configs define, for every shape-transfer channel pair, an unblinded CR and pseudo-SR built the
same way as the real ones; this module counts the data in their bins and compares the shapes.
When configured with masked FitDiagnostics outputs, it also plots held-out post-fit yields,
delayed-photon ABCD composition, and anchor-normalized transfer closure.

Inputs, per analysis leg:
  * the validation FitConfig: `shape_transfer_fit.channel_association` gives the CR -> SR
    channel pairs (entries with a fixed transfer factor, e.g. beam halo, are skipped) and
    `shape_transfer_fit.bin_association` their bins, positionally matched;
  * the validation AnalysisConfig: the cut strings of each bin, ANDed as LLPCombine's
    bfi.py does and evaluated verbatim with RDataFrame (as BuildFitInput.cpp does).

Outputs, per leg:
  * one plot per pair: normalized CR and pseudo-SR shapes, and their ratio, with the
    chi2 homogeneity test of the two count histograms (TH1::Chi2Test "UU");
  * a summary plot with the ratio panels of every pair side by side;
  * a cross-category plot: the normalized CR shapes of every pair on one common grid
    (each channel's selection is the part of its bin cuts common to all its bins, i.e. its
    object selection and kinematic preselection without the bin boundaries);
  * a text table with the counts, the shape ratios and the anchor-normalized closure
    (SR_i / CR_i) / (SR_anchor / CR_anchor).
"""
import ctypes
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from collections import OrderedDict

import ROOT
import yaml

from src.grid import _flatten, cut_bounds, resolve_master_config
from src.input_config import eos_to_xrootd, filter_known_empty_inputs
from src.selections import is_blinded_selection

INF = float('inf')

# Kinematic variables of each leg: (branch, expression in the cut strings, display scale,
# axis title, label decimals). Uncompressed bins are unrolled as R_S groups of M_S bins.
_VARS = {
    'rjr_Ms':      ('rjr_Ms[0]',   1e-3, 'M_{S} [TeV]', 1),
    'rjr_Rs':      ('rjr_Rs[0]',   1.0,  'R_{S}',       2),
    'rjrIsr_RIsr': ('rjrIsr_RIsr', 1.0,  'R_{ISR}',     2),
}
LEG_VARS = {
    'uncompressed': {'group': 'rjr_Rs', 'inner': 'rjr_Ms'},
    'compressed':   {'group': None,     'inner': 'rjrIsr_RIsr'},
}

# Old cross-category figure (thesis fig. 16): marker / color per category
MARKERS = [20, 22, 47, 21, 23, 33, 34]
# CMS-recommended categorical palette (M. Petroff, arXiv:2107.02270, 6 colors, in its order):
# all pairs stay separated under protan/deutan/tritan simulation (OKLab dE >= 11.5 for the
# first five), unlike the old blue/red/violet/green/orange set (red-green 7.5 for deutans).
PETROFF6 = ["#5790fc", "#f89c20", "#e42536", "#964a8b", "#9c9ca1", "#7a21dd"]
COLORS = [ROOT.TColor.GetColor(h) for h in PETROFF6]
OPEN_MARKER = {20: 24, 21: 25, 22: 26, 23: 32, 47: 46, 33: 27, 34: 28}   # empty bins
CR_STYLE = (20, ROOT.kBlack)
SR_STYLE = (21, ROOT.TColor.GetColor("#e42536"))   # Petroff red

_CPP_WORDS = {'ROOT', 'VecOps', 'Any', 'All', 'abs', 'fabs', 'true', 'false', 'and', 'or', 'not'}


def and_cuts(cuts):
    """AND a list of cut strings, each parenthesized (LLPCombine bfi.py Bin.combined)."""
    cuts = list(cuts)
    return " && ".join(f"({c})" for c in cuts) if cuts else "1"


# --------------------------------------------------------------------------- #
# Config                                                                       #
# --------------------------------------------------------------------------- #

@dataclass
class Bin:
    name: str
    cuts: list
    cut: str = ''
    bounds: dict = field(default_factory=dict)   # var -> (lo, hi) in branch units

    def __post_init__(self):
        self.cut = and_cuts(self.cuts)
        self.bounds = {v: cut_bounds(self.cut, v) for v in _VARS}


@dataclass
class Pair:
    cr: str
    sr: str
    cr_bins: list
    sr_bins: list
    label: str
    cr_label: str
    sr_label: str
    summary_label: str = ''

    def __post_init__(self):
        self.summary_label = self.summary_label or self.label

    @staticmethod
    def common_cuts(bins):
        """Cuts common to every bin: the channel's selection without the bin boundaries."""
        return [c for c in bins[0].cuts if all(c in b.cuts for b in bins[1:])]


@dataclass
class ABCDClosure:
    target: str
    target_bins: list
    control_channels: list
    control_bins: dict
    target_processes: list
    beam_halo_channel: str = ''
    beam_halo_bins: list = field(default_factory=list)


@dataclass
class Leg:
    name: str
    analysis_type: str
    pairs: list
    cross_edges: dict          # var -> lower edges (last bin open), branch units; may be empty
    analysis_config: Path
    fit_config: Path
    abcd: list = field(default_factory=list)
    masked_fit_result: Path = None
    simultaneous_fit_result: Path = None
    mask_name: str = 'all_validation'
    masked_products: tuple = ('heldout_yields', 'delayed_photon_abcd')
    abcd_profile_intervals: Path = None
    abcd_profile_channels: tuple = ()
    masked_fit_datacard: Path = None

    @property
    def vars(self):
        return LEG_VARS[self.analysis_type]


def _default_labels(cr_channel, cr_bins):
    cut = cr_bins[0].cut
    if 'DxySig' in cut:
        return "low S_{xy} (CR)", "mid S_{xy} (VR)"
    if 'MedIso' in cut:
        return "medium iso (CR)", "tight iso (VR)"
    return "CR", "VR"


def load_leg(spec, base_dirs):
    """One leg of the input config -> Leg (pairs read from the LLPCombine validation configs)."""
    analysis_type = spec.get('analysis_type', 'uncompressed')
    if analysis_type not in LEG_VARS:
        raise ValueError(f"leg {spec.get('name')}: analysis_type must be one of {list(LEG_VARS)}")
    acfg_path = resolve_master_config(spec['analysis_config'], base_dirs)
    fcfg_path = resolve_master_config(spec['fit_config'], base_dirs)
    with open(acfg_path) as f:
        acfg = yaml.safe_load(f)
    with open(fcfg_path) as f:
        fcfg = yaml.safe_load(f)

    st = fcfg.get('shape_transfer_fit') or {}
    bin_ass, ch_ass = st.get('bin_association') or {}, st.get('channel_association') or {}
    abins = acfg.get('bins') or {}
    chan_opts = spec.get('channels') or {}

    def bins_of(channel):
        if channel not in bin_ass:
            raise KeyError(f"{fcfg_path.name}: channel '{channel}' has no bin_association")
        out = []
        for b in bin_ass[channel]:
            if b not in abins:
                raise KeyError(f"{acfg_path.name}: bin '{b}' (channel {channel}) not in bins:")
            out.append(Bin(b, list(_flatten(abins[b].get('cuts', [])))))
        return out

    pairs = []
    for cr, srs in ch_ass.items():
        if not isinstance(srs, list):
            print(f"  [{spec['name']}] skipping {cr} -> {list(srs)}: fixed transfer factor, "
                  f"not a shape transfer")
            continue
        for sr in srs:
            cr_bins, sr_bins = bins_of(cr), bins_of(sr)
            if len(cr_bins) != len(sr_bins):
                raise ValueError(f"{cr} -> {sr}: {len(cr_bins)} CR bins but {len(sr_bins)} SR bins")
            for a, b in zip(cr_bins, sr_bins):
                if a.bounds != b.bounds:
                    raise ValueError(f"{cr} -> {sr}: bins {a.name} and {b.name} differ in "
                                     f"kinematic bounds {a.bounds} vs {b.bounds}")
            opts = chan_opts.get(cr) or {}
            d_cr, d_sr = _default_labels(cr, cr_bins)
            pairs.append(Pair(cr, sr, cr_bins, sr_bins, label=opts.get('label', cr),
                              cr_label=opts.get('cr_label', d_cr),
                              sr_label=opts.get('sr_label', d_sr),
                              summary_label=opts.get('summary_label', '')))
    unknown = set(chan_opts) - {p.cr for p in pairs}
    if unknown:
        raise ValueError(f"leg {spec['name']}: channels {sorted(unknown)} are not shape-transfer "
                         f"CR channels of {fcfg_path.name}")
    order = list(chan_opts)
    pairs.sort(key=lambda p: order.index(p.cr) if p.cr in order else len(order))

    abcd_cfg = fcfg.get('ABCD_fit') or {}
    abcd_bin_ass = abcd_cfg.get('bin_association') or {}
    abcd_ch_ass = abcd_cfg.get('channel_association') or {}

    def bins_from_association(channel, associations, kind):
        if channel not in associations:
            raise KeyError(f"{fcfg_path.name}: {kind} channel '{channel}' has no bin_association")
        out = []
        for b in associations[channel]:
            if b not in abins:
                raise KeyError(f"{acfg_path.name}: bin '{b}' (channel {channel}) not in bins")
            out.append(Bin(b, list(_flatten(abins[b].get('cuts', [])))))
        return out

    abcd = []
    for target, process_map in abcd_ch_ass.items():
        if not isinstance(process_map, dict) or not process_map:
            continue
        target_bins = bins_from_association(target, abcd_bin_ass, 'ABCD target')
        controls = []
        for control_list in process_map.values():
            if isinstance(control_list, (list, tuple)):
                for control in control_list:
                    if control not in controls:
                        controls.append(control)
        control_bins = {
            control: bins_from_association(control, abcd_bin_ass, 'ABCD control')
            for control in controls
        }
        beam_halo_channel = ''
        for source, targets in ch_ass.items():
            if isinstance(targets, dict) and target in targets:
                beam_halo_channel = source
                break
        beam_halo_bins = (
            bins_from_association(beam_halo_channel, bin_ass, 'fixed-transfer control')
            if beam_halo_channel else []
        )
        abcd.append(ABCDClosure(
            target=target,
            target_bins=target_bins,
            control_channels=controls,
            control_bins=control_bins,
            target_processes=list(process_map),
            beam_halo_channel=beam_halo_channel,
            beam_halo_bins=beam_halo_bins,
        ))

    def optional_path(key):
        value = spec.get(key)
        return resolve_master_config(value, base_dirs) if value else None

    masked_products = tuple(spec.get('masked_products', ('heldout_yields', 'delayed_photon_abcd')))
    allowed_masked_products = {'heldout_yields', 'delayed_photon_abcd'}
    unknown_masked_products = set(masked_products) - allowed_masked_products
    if unknown_masked_products:
        raise ValueError(f"leg {spec['name']}: unknown masked_products {sorted(unknown_masked_products)}; "
                         f"choose from {sorted(allowed_masked_products)}")
    if masked_products and not spec.get('masked_fit_result'):
        raise ValueError(f"leg {spec['name']}: masked_products requires masked_fit_result")

    edges = {k: [float(x) for x in v] for k, v in
             ((spec.get('cross_category') or {}).get('edges') or {}).items()}
    lv = LEG_VARS[analysis_type]
    need = [v for v in (lv['group'], lv['inner']) if v]
    if edges and sorted(edges) != sorted(need):
        raise ValueError(f"leg {spec['name']}: cross_category.edges needs exactly {need}")
    return Leg(
        spec['name'], analysis_type, pairs, edges, acfg_path, fcfg_path,
        abcd=abcd,
        masked_fit_result=optional_path('masked_fit_result'),
        simultaneous_fit_result=optional_path('simultaneous_fit_result'),
        mask_name=spec.get('mask_name', 'all_validation'),
        masked_products=masked_products,
        abcd_profile_intervals=optional_path('abcd_profile_intervals'),
        abcd_profile_channels=tuple(spec.get('abcd_profile_channels', ())),
        masked_fit_datacard=optional_path('masked_fit_datacard'),
    )


# --------------------------------------------------------------------------- #
# Layout: unrolled bins                                                        #
# --------------------------------------------------------------------------- #

def _fmt(v, var):
    if v == INF:
        return "#infty"
    _, scale, _, dec = _VARS[var]
    return f"{v * scale:.{dec}f}".rstrip('0').rstrip('.') if dec > 1 else f"{v * scale:.{dec}f}"


def interval_label(var, lo, hi):
    return f"[{_fmt(lo, var)},{_fmt(hi, var)}]"


def layout(bounds_list, leg_vars):
    """Display order of bins and their groups.

    bounds_list: per bin {var: (lo, hi)}. Returns (order, groups): order is the bin indices
    sorted by (group lo, inner lo); groups is [(group label or None, [display positions])].
    """
    g, i = leg_vars['group'], leg_vars['inner']
    key = (lambda k: (bounds_list[k][g][0] if g else 0, bounds_list[k][i][0]))
    order = sorted(range(len(bounds_list)), key=key)
    groups = []
    for pos, k in enumerate(order):
        glab = None
        if g:
            lo, hi = bounds_list[k][g]
            glab = f"{_VARS[g][2]} #in {interval_label(g, lo, hi)}"
        if not groups or groups[-1][0] != glab:
            groups.append((glab, []))
        groups[-1][1].append(pos)
    return order, groups


def cross_cells(leg):
    """[(cell name, cut, bounds)] of the leg's cross-category grid."""
    lv = leg.vars
    def intervals(var):
        e = leg.cross_edges[var]
        return list(zip(e, e[1:] + [INF]))
    gi = intervals(lv['group']) if lv['group'] else [None]
    cells = []
    for a, gint in enumerate(gi):
        for b, iint in enumerate(intervals(lv['inner'])):
            bounds, cuts = {}, []
            for var, iv in ((lv['group'], gint), (lv['inner'], iint)):
                if var is None:
                    continue
                expr = _VARS[var][0]
                bounds[var] = iv
                cuts.append(f"{expr} >= {iv[0]:g}")
                if iv[1] != INF:
                    cuts.append(f"{expr} < {iv[1]:g}")
            cells.append((f"cell{b}{a}", " && ".join(cuts), bounds))
    return cells


# --------------------------------------------------------------------------- #
# Counting                                                                     #
# --------------------------------------------------------------------------- #

def selections(legs):
    """{leg: {key: cut}} of everything to count.

    Keys: '<bin>' and 'xcat/<channel>/<cell>' (cross-category grid, CR and SR channels).
    If the delayed-photon ABCD product is selected, include its extra control and target bins too.
    """
    out = {}
    for leg in legs:
        sel = {}

        def add_bin(b):
            previous = sel.get(b.name)
            if previous is not None and previous != b.cut:
                raise ValueError(f"selection bin {b.name} has conflicting cut definitions")
            sel[b.name] = b.cut

        for p in leg.pairs:
            for b in p.cr_bins + p.sr_bins:
                add_bin(b)
            if leg.cross_edges:
                for ch, bins in ((p.cr, p.cr_bins), (p.sr, p.sr_bins)):
                    base = and_cuts(Pair.common_cuts(bins))
                    for cname, ccut, _ in cross_cells(leg):
                        sel[f"xcat/{ch}/{cname}"] = f"{base} && ({ccut})"
        if leg.masked_fit_result and 'delayed_photon_abcd' in leg.masked_products:
            for fit in leg.abcd:
                for b in fit.target_bins:
                    add_bin(b)
                for bins in fit.control_bins.values():
                    for b in bins:
                        add_bin(b)
                for b in fit.beam_halo_bins:
                    add_bin(b)
        out[leg.name] = sel
    return out


def optional_abcd_count_keys(leg):
    """ABCD data selections absent from older tf_closure_counts.json files."""
    if not leg.masked_fit_result or 'delayed_photon_abcd' not in leg.masked_products:
        return set()
    return {
        b.name
        for fit in leg.abcd
        for bins in [fit.target_bins, *fit.control_bins.values(), fit.beam_halo_bins]
        for b in bins
    }


def check_blinding(sel):
    bad = [k for leg in sel.values() for k, c in leg.items() if is_blinded_selection(c)]
    if bad:
        raise RuntimeError("refusing to count data in blinded selections:\n  " + "\n  ".join(bad))


def check_branches(first_file, tree_name, sel):
    """Fail early, listing every branch the cuts need that the tree lacks."""
    first_file = eos_to_xrootd(first_file)
    f = ROOT.TFile.Open(first_file)
    if not f or f.IsZombie():
        kind = "XRootD" if str(first_file).startswith("root://") else "ROOT"
        raise OSError(f"{kind} could not open input {first_file}; check the URL and connectivity")
    t = f.Get(tree_name)
    if not t:
        raise KeyError(f"no tree '{tree_name}' in {first_file}")
    have = {b.GetName() for b in t.GetListOfBranches()}
    f.Close()
    missing = {}
    for leg, cuts in sel.items():
        for key, cut in cuts.items():
            for tok in set(re.findall(r'(?<![\w:.])[A-Za-z_]\w*', cut)) - _CPP_WORDS - have:
                missing.setdefault(tok, set()).add(f"{leg}:{key}")
    if missing:
        lines = [f"{b}  (used by {', '.join(sorted(u)[:3])}{', ...' if len(u) > 3 else ''})"
                 for b, u in sorted(missing.items())]
        raise KeyError(f"branches missing from {first_file}:\n  " + "\n  ".join(lines))


def count(files, tree_name, sel, workers=1, timing=None):
    """One RDataFrame event loop: {leg: {key: data events passing}}."""
    files = [eos_to_xrootd(path) for path in filter_known_empty_inputs(files)]
    if not files:
        return {leg: {key: 0 for key in cuts} for leg, cuts in sel.items()}
    if workers and workers > 1:
        ROOT.EnableImplicitMT(int(workers))
    vec = ROOT.std.vector('string')()
    for f in files:
        vec.push_back(str(f))
    if timing:
        df, keepalive = timing.rdf(files, tree_name)
        if df is None:
            return {leg: {key: 0 for key in cuts} for leg, cuts in sel.items()}
    else:
        df = ROOT.RDataFrame(tree_name, vec)
    handles = {leg: {k: df.Filter(c).Count() for k, c in cuts.items()} for leg, cuts in sel.items()}
    flat = [h for cuts in handles.values() for h in cuts.values()]
    print(f"Counting {len(flat)} selections over {len(files)} data files "
          f"({workers or 1} thread(s)) ...")
    ROOT.RDF.RunGraphs(flat)
    return {leg: {k: int(h.GetValue()) for k, h in cuts.items()} for leg, cuts in handles.items()}


def save_counts(path, counts, sel, files, provenance=None):
    with open(path, 'w') as f:
        json.dump({'schema_version': 2, 'counts': counts, 'cuts': sel,
                   'n_files': len(files), 'provenance': provenance}, f, indent=1)


def load_counts(path, sel, optional=None, provenance=None):
    optional = optional or {}
    with open(path) as f:
        stored = json.load(f)
    if provenance is not None:
        matching_cuts = all(stored.get('cuts', {}).get(leg, {}).get(key) == cut
                            for leg, cuts in sel.items() for key, cut in cuts.items())
        if stored.get('provenance') != provenance or not matching_cuts:
            raise ValueError(f'{path}: counts do not match timing sidecars/current selections; rerun without --counts')
    for leg, cuts in sel.items():
        old = stored['cuts'].get(leg, {})
        have = stored['counts'].get(leg, {})
        missing = [k for k in cuts if k not in have]
        optional_missing = [k for k in missing if k in optional.get(leg, set())]
        hard = [k for k in missing if not k.startswith('xcat/') and k not in optional.get(leg, set())]
        if hard:
            raise KeyError(f"{path}: no counts for {leg}: {hard[:5]}{' ...' if len(hard) > 5 else ''}"
                           f" (rerun without --counts)")
        if optional_missing:
            print(f"Warning: {path} lacks {len(optional_missing)} ABCD control/target counts for {leg}; "
                  "the ABCD closure plot will be skipped. Rerun without --counts to add them.")
        if missing:
            xmissing = [k for k in missing if k.startswith('xcat/')]
            if xmissing:
                print(f"Warning: {path} lacks {len(xmissing)} cross-category cell(s) of {leg} "
                      f"(e.g. {xmissing[0]}); the plots that need them are drawn without them")
        changed = [k for k, c in cuts.items() if k in old and old[k] != c]
        if changed:
            print(f"Warning: {len(changed)} cut(s) of {leg} changed since {path} was written "
                  f"(e.g. {changed[0]}); its counts are for the old cuts")
    return stored['counts']


# --------------------------------------------------------------------------- #
# Statistics                                                                   #
# --------------------------------------------------------------------------- #

def poisson_interval(n, cl=0.682689):
    """Garwood central interval (lo, hi) of a count n."""
    a = 1.0 - cl
    lo = 0.0 if n == 0 else ROOT.Math.gamma_quantile(a / 2, n, 1.0)
    hi = ROOT.Math.gamma_quantile_c(a / 2, n + 1, 1.0)
    return lo, hi


def shape_test(cr, sr):
    """Chi2 homogeneity test of two count vectors -> (chi2, ndf, p); None if either is empty."""
    if sum(cr) == 0 or sum(sr) == 0:
        return None
    h1 = ROOT.TH1D("_t1", "", len(cr), 0, len(cr))
    h2 = ROOT.TH1D("_t2", "", len(sr), 0, len(sr))
    for i, (a, b) in enumerate(zip(cr, sr)):
        h1.SetBinContent(i + 1, a)
        h2.SetBinContent(i + 1, b)
    chi2, ndf, igood = ctypes.c_double(0), ctypes.c_int(0), ctypes.c_int(0)
    p = h1.Chi2TestX(h2, chi2, ndf, igood, "UU")
    h1.Delete()
    h2.Delete()
    return chi2.value, ndf.value, p


def shape_ratio(cr, sr):
    """Per-bin (SR/N_SR) / (CR/N_CR) -> (ratio, err_lo, err_hi, empty) or None where CR is 0.

    Uncertainties are statistical, CR and SR in quadrature. An empty SR bin gives ratio 0 with
    the Garwood 68% upper limit of its count as upper error, and empty=True."""
    ncr, nsr = sum(cr), sum(sr)
    out = []
    for a, b in zip(cr, sr):
        if a == 0 or ncr == 0 or nsr == 0:
            out.append(None)
            continue
        if b == 0:
            out.append((0.0, 0.0, (poisson_interval(0)[1] / nsr) / (a / ncr), True))
            continue
        r = (b / nsr) / (a / ncr)
        e = r * math.sqrt(1.0 / a + 1.0 / b)
        out.append((r, min(e, r), e, False))
    return out


# --------------------------------------------------------------------------- #
# Drawing                                                                      #
# --------------------------------------------------------------------------- #

class Drawer:
    def __init__(self, style, formats, prelim="Preliminary", root_file=None):
        """root_file: path of a ROOT file that receives every canvas, in one directory per
        leg, so the aesthetics can be changed later without rerunning over the data."""
        self.style = style
        self.formats = [f for f in formats if f != 'root']
        self.prelim = prelim
        self._keep = []
        self.tfile = None
        if root_file:
            Path(root_file).parent.mkdir(parents=True, exist_ok=True)
            self.tfile = ROOT.TFile.Open(str(root_file), "RECREATE")

    def keep(self, obj):
        self._keep.append(obj)
        return obj

    def save(self, canvas, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        for fmt in self.formats:
            canvas.SaveAs(str(path.with_suffix(f".{fmt}")))
        if self.tfile:
            leg = path.parent.name
            d = self.tfile.GetDirectory(leg) or self.tfile.mkdir(leg)
            d.cd()
            canvas.SetName(path.name)
            canvas.Write(path.name, ROOT.TObject.kOverwrite)
        self._keep.clear()

    def close(self):
        if self.tfile:
            print(f"Canvases written to {self.tfile.GetName()}")
            self.tfile.Close()
            self.tfile = None

    def header(self, pad, size_mult=1.0, y=None):
        pad.cd()
        y = 1 - pad.GetTopMargin() + 0.015 if y is None else y
        x0, x1 = pad.GetLeftMargin(), 1 - pad.GetRightMargin()
        size = self.style.cms_text_size * size_mult
        prelim_x = x0 + self.style._ndc_text_width("CMS", 61, size) + 0.25 * size * pad.GetWh() / pad.GetWw()
        self.style.draw_cms_labels(cms_x=x0, cms_y=y, prelim_str=self.prelim, prelim_x=prelim_x,
                                   lumi_x=x1, lumi_y=y, cms_text_size_mult=size_mult)

    def frame(self, name, nbins, ymin, ymax, ytitle, labels=None, label_size=0.04):
        h = self.keep(ROOT.TH1D(name, "", nbins, 0, nbins))
        h.SetStats(0)
        h.SetMinimum(ymin)
        h.SetMaximum(ymax)
        h.GetYaxis().SetTitle(ytitle)
        h.GetXaxis().CenterTitle()
        h.GetYaxis().CenterTitle()
        if labels:
            for i, lab in enumerate(labels):
                h.GetXaxis().SetBinLabel(i + 1, lab)
            h.GetXaxis().SetLabelSize(label_size)
            h.GetXaxis().LabelsOption("h")
        return h

    def graph(self, xs, ys, exl, exh, eyl, eyh, marker, color, size=1.4):
        n = len(xs)
        g = self.keep(ROOT.TGraphAsymmErrors(n))
        for i in range(n):
            g.SetPoint(i, xs[i], ys[i])
            g.SetPointError(i, exl[i], exh[i], eyl[i], eyh[i])
        g.SetMarkerStyle(marker)
        g.SetMarkerColor(color)
        g.SetLineColor(color)
        g.SetLineWidth(2)
        g.SetMarkerSize(size)
        return g

    def points(self, pts, marker, color, size=1.4):
        """pts: [(x, y, ey_lo, ey_hi)] -> TGraphAsymmErrors (None if empty)."""
        if not pts:
            return None
        xs, ys, eyl, eyh = zip(*pts)
        z = [0.0] * len(xs)
        return self.graph(xs, ys, z, z, eyl, eyh, marker, color, size)

    def normalized_graph(self, counts, positions, offset, marker, color, log):
        """Unit-normalized shape with Garwood errors -> (filled graph, empty-bin graph).

        Empty bins are drawn as open markers at 0 with the 68% upper limit (linear scale
        only; on a log scale they are left out)."""
        tot = sum(counts)
        full, empty = [], []
        for n, pos in zip(counts, positions):
            if tot == 0:
                continue
            lo, hi = poisson_interval(n)
            if n == 0:
                if not log:
                    empty.append((pos + 0.5 + offset, 0.0, 0.0, hi / tot))
                continue
            full.append((pos + 0.5 + offset, n / tot, (n - lo) / tot, (hi - n) / tot))
        return (self.points(full, marker, color),
                self.points(empty, OPEN_MARKER.get(marker, marker), color))

    def ratio_graphs(self, ratios, x_of, size=1.2):
        """(filled, open) graphs of shape_ratio output; x_of(i) gives the x of entry i."""
        full = [(x_of(i), r[0], r[1], r[2]) for i, r in enumerate(ratios) if r and not r[3]]
        empty = [(x_of(i), r[0], r[1], r[2]) for i, r in enumerate(ratios) if r and r[3]]
        return (self.points(full, 20, ROOT.kBlack, size),
                self.points(empty, 24, ROOT.kBlack, size))

    def group_decorations(self, pad, frame, groups, ymin, ymax, log, label_y_frac=0.93,
                          text_size=0.045, inner_lines=True):
        """Solid separators between groups, dotted ones between bins, group labels on top."""
        pad.cd()
        def y_at(frac):
            if log:
                return 10 ** (math.log10(ymin) + frac * (math.log10(ymax) - math.log10(ymin)))
            return ymin + frac * (ymax - ymin)
        nb = frame.GetNbinsX()
        for gi, (glab, positions) in enumerate(groups):
            start, end = positions[0], positions[-1] + 1
            if gi > 0:
                ln = self.keep(ROOT.TLine(start, ymin, start, ymax))
                ln.SetLineWidth(2)
                ln.Draw()
            if inner_lines:
                for x in range(start + 1, end):
                    ln = self.keep(ROOT.TLine(x, ymin, x, ymax))
                    ln.SetLineStyle(3)
                    ln.Draw()
            if glab:
                t = self.keep(ROOT.TLatex(0.5 * (start + end), y_at(label_y_frac), glab))
                t.SetTextAlign(22)
                t.SetTextFont(42)
                t.SetTextSize(text_size)
                t.Draw()
        del nb


def _ylimits(values, log, headroom_lin=1.6, data_frac_log=0.62):
    """Axis range; on log scales the data fill the lower data_frac_log of the decades."""
    vals = [v for v in values if v > 0]
    if not vals:
        return (1e-3, 1.0) if log else (0.0, 1.0)
    if log:
        lo = 10 ** (math.floor(math.log10(min(vals)) - 0.25))
        span = math.log10(max(vals)) - math.log10(lo)
        return lo, 10 ** (math.log10(lo) + span / data_frac_log)
    return 0.0, max(vals) * headroom_lin


def _ratio_max(ratios, floor, cap, headroom=1.15):
    """Ratio-axis maximum from the central values (+1 sigma), between floor and cap."""
    vals = [r[0] + (0 if r[3] else r[2]) for r in ratios if r]
    return min(max([floor] + [v * headroom for v in vals]), cap)


def plot_pair(drawer, leg, pair, cr_counts, sr_counts, outpath):
    """Normalized CR vs pseudo-SR shapes with their ratio panel."""
    lv = leg.vars
    order, groups = layout([b.bounds for b in pair.cr_bins], lv)
    cr = [cr_counts[k] for k in order]
    sr = [sr_counts[k] for k in order]
    bins = [pair.cr_bins[k] for k in order]
    nb = len(bins)
    labels = [interval_label(lv['inner'], *b.bounds[lv['inner']]) for b in bins]

    c = drawer.keep(ROOT.TCanvas(f"c_{pair.cr}", "", 1100, 760))
    top = drawer.keep(ROOT.TPad("top", "", 0, 0.3, 1, 1))
    bot = drawer.keep(ROOT.TPad("bot", "", 0, 0, 1, 0.3))
    for p in (top, bot):
        p.SetLeftMargin(0.1)
        p.SetRightMargin(0.25)  # legend column on the right
    top.SetTopMargin(0.09)
    top.SetBottomMargin(0.02)
    bot.SetTopMargin(0.03)
    bot.SetBottomMargin(0.36)
    top.Draw()
    bot.Draw()

    fracs = [n / sum(cr) for n in cr if sum(cr)] + [n / sum(sr) for n in sr if sum(sr)]
    log = bool(fracs) and max(fracs) / max(min([f for f in fracs if f > 0] or [1]), 1e-9) > 30
    ymin, ymax = _ylimits(fracs, log, headroom_lin=1.3, data_frac_log=0.8)
    if not log:   # room for the error bars, up to 2.5x the largest point (fractions <= 1)
        tops = [poisson_interval(n)[1] / sum(v) for v in (cr, sr) if sum(v) for n in v if n]
        ymax = max(ymax, min(max(tops or [0]), 2.5 * max(fracs or [0]), 1.0) * 1.2)

    top.cd()
    top.SetLogy(log)
    fr = drawer.frame(f"fr_{pair.cr}", nb, ymin, ymax, "normalized events")
    fr.GetXaxis().SetLabelSize(0)
    fr.GetYaxis().SetTitleSize(0.055)
    fr.GetYaxis().SetLabelSize(0.05)
    fr.GetYaxis().SetTitleOffset(0.85)
    fr.GetYaxis().ChangeLabel(1, -1, 0)    # lowest label: would clash with the ratio panel
    fr.Draw("AXIS")
    positions = list(range(nb))
    g_cr = drawer.normalized_graph(cr, positions, -0.12, *CR_STYLE, log)
    g_sr = drawer.normalized_graph(sr, positions, +0.12, *SR_STYLE, log)
    drawer.group_decorations(top, fr, groups, ymin, ymax, log, label_y_frac=0.93, text_size=0.05)
    for g in g_cr + g_sr:
        if g:
            g.Draw("P SAME")
    test = shape_test(cr, sr)
    # legend column right of the frame: channel, the two entries, then the chi2 test
    xl = 1 - top.GetRightMargin() + 0.015
    leg_box = drawer.keep(ROOT.TLegend(xl, 0.5, 0.995, 0.91))
    leg_box.SetBorderSize(0)
    leg_box.SetFillStyle(0)
    leg_box.SetTextSize(0.044)
    leg_box.SetHeader(pair.label)
    for (g, g0), lab, n in ((g_cr, pair.cr_label, sum(cr)), (g_sr, pair.sr_label, sum(sr))):
        if g or g0:
            leg_box.AddEntry(g or g0, f"#splitline{{{lab}}}{{N = {n}}}", "pe")
    leg_box.Draw()
    if test:
        for y, txt in ((0.42, f"#chi^{{2}}/ndf = {test[0]:.1f}/{test[1]}"), (0.35, f"p-value = {test[2]:.2f}")):
            t = drawer.keep(ROOT.TLatex(xl + 0.01, y, txt))
            t.SetNDC()
            t.SetTextFont(42)
            t.SetTextSize(0.044)
            t.Draw()
    top.RedrawAxis()
    drawer.header(top, size_mult=1.2)

    bot.cd()
    ratios = shape_ratio(cr, sr)
    # integer maximum with fixed divisions, so the top tick sits on the frame edge and its
    # label (hidden: it would clash with the panel above) is the only one lost
    rmax = math.ceil(_ratio_max(ratios, floor=2.0, cap=4.0) - 1e-9)
    rf = drawer.frame(f"rf_{pair.cr}", nb, 0.0, rmax, "VR / CR", labels, label_size=0.13)
    rf.GetYaxis().SetNdivisions(500 + (4 if rmax == 2 else rmax), False)
    rf.GetYaxis().ChangeLabel(-1, -1, 0)
    rf.GetYaxis().SetTitleSize(0.12)
    rf.GetYaxis().SetLabelSize(0.11)
    rf.GetYaxis().SetTitleOffset(0.37)
    rf.GetXaxis().SetTitle(_VARS[lv['inner']][2])
    rf.GetXaxis().SetTitleSize(0.13)
    rf.GetXaxis().SetTitleOffset(1.2)
    rf.Draw("AXIS")
    one = drawer.keep(ROOT.TLine(0, 1, nb, 1))
    one.SetLineStyle(2)
    one.Draw()
    drawer.group_decorations(bot, rf, groups, 0.0, rmax, False, inner_lines=False, label_y_frac=2)
    for g in drawer.ratio_graphs(ratios, lambda i: i + 0.5):
        if g:
            g.Draw("P SAME")
    bot.RedrawAxis()
    drawer.save(c, outpath)
    return order, test


def plot_summary(drawer, leg, results, outpath):
    """Every pair's VR/CR shape ratio, side by side."""
    lv = leg.vars
    labels, groups, pts = [], [], []
    for pair, cr, sr, order, test in results:
        start = len(labels)
        for k in order:
            b = pair.cr_bins[k].bounds
            lab = interval_label(lv['inner'], *b[lv['inner']])
            if lv['group']:
                lab = f"{lab} #times {interval_label(lv['group'], *b[lv['group']])}"
            labels.append(lab)
        ratios = shape_ratio([cr[k] for k in order], [sr[k] for k in order])
        pts += [(start + i + 0.5, r) for i, r in enumerate(ratios)]
        ptxt = f"p = {test[2]:.2f}" if test else "no data"
        groups.append((f"#splitline{{{pair.summary_label}}}{{{ptxt}}}", list(range(start, len(labels)))))
    nb = len(labels)
    c = drawer.keep(ROOT.TCanvas(f"c_summary_{leg.name}", "", 1400, 820))
    c.SetLeftMargin(0.13 if lv['group'] else 0.09)   # room for the first slanted label
    c.SetRightMargin(0.02)
    c.SetTopMargin(0.08)
    c.SetBottomMargin(0.345 if lv['group'] else 0.16)
    ymax = _ratio_max([r for _, r in pts], floor=2.5, cap=4.0, headroom=1.45)
    fr = drawer.frame(f"fr_summary_{leg.name}", nb, 0.0, ymax, "VR / CR (normalized shapes)",
                      labels, label_size=0.034 if lv['group'] else 0.045)
    if lv['group']:
        fr.GetXaxis().SetLabelSize(0)     # slanted labels drawn below instead
    else:
        fr.GetXaxis().SetTitle(_VARS[lv['inner']][2])
    fr.GetYaxis().SetTitleOffset(0.75 if lv['group'] else 0.7)
    fr.GetXaxis().SetTitleOffset(1.1)
    fr.Draw("AXIS")
    one = drawer.keep(ROOT.TLine(0, 1, nb, 1))
    one.SetLineStyle(2)
    one.Draw()
    drawer.group_decorations(c, fr, groups, 0.0, ymax, False, label_y_frac=0.9, text_size=0.032)
    for g in drawer.ratio_graphs([r for _, r in pts], lambda i: pts[i][0]):
        if g:
            g.Draw("P SAME")
    if lv['group']:
        # 45-degree bin labels, each ending under its bin centre
        x0, w = c.GetLeftMargin(), 1 - c.GetLeftMargin() - c.GetRightMargin()
        for i, lab in enumerate(labels):
            t = drawer.keep(ROOT.TLatex(x0 + w * (i + 0.5) / nb, c.GetBottomMargin() - 0.02, lab))
            t.SetNDC()
            t.SetTextAngle(45)
            t.SetTextAlign(33)
            t.SetTextFont(42)
            t.SetTextSize(0.034)
            t.Draw()
        xt = drawer.keep(ROOT.TLatex(x0 + 0.5 * w, 0.02,
                                     f"{_VARS[lv['inner']][2]} #times {_VARS[lv['group']][2]}"))
        xt.SetNDC()
        xt.SetTextAlign(21)
        xt.SetTextFont(42)
        xt.SetTextSize(0.045)
        xt.Draw()
    c.RedrawAxis()
    drawer.header(c)
    drawer.save(c, outpath)


def plot_cross_category(drawer, leg, xcr, xsr, outpath):
    """Normalized CR shapes of every pair on the common grid (thesis fig. 16 layout) and,
    when the VR cells are counted (xsr), each channel's VR/CR ratio in a panel below."""
    lv = leg.vars
    cells = cross_cells(leg)
    order, groups = layout([b for _, _, b in cells], lv)
    labels = [interval_label(lv['inner'], *cells[k][2][lv['inner']]) for k in order]
    nb = len(cells)
    n = len(leg.pairs)
    offs = [0.0 if n == 1 else -0.36 + 0.72 * i / (n - 1) for i in range(n)]
    style = [(MARKERS[i % len(MARKERS)], COLORS[i % len(COLORS)]) for i in range(n)]
    ratio = bool(xsr)

    c = drawer.keep(ROOT.TCanvas(f"c_xcat_{leg.name}", "", 1300 if ratio else 1200, 800 if ratio else 600))
    if ratio:
        top = drawer.keep(ROOT.TPad("top", "", 0, 0.32, 1, 1))
        bot = drawer.keep(ROOT.TPad("bot", "", 0, 0, 1, 0.32))
        top.SetBottomMargin(0.02)
        bot.SetTopMargin(0.03)
        bot.SetBottomMargin(0.36)
        pads = (top, bot)
    else:
        top = c
        top.SetBottomMargin(0.17)
        pads = (top,)
    for pd in pads:
        pd.SetLeftMargin(0.10)
        pd.SetRightMargin(0.25 if ratio else 0.2)
    top.SetTopMargin(0.08)
    for pd in pads:
        if pd is not c:
            c.cd()
            pd.Draw()

    top.cd()
    top.SetLogy()
    fracs = []
    for p in leg.pairs:
        tot = sum(xcr[p.cr])
        fracs += [v / tot for v in xcr[p.cr] if tot]
    ymin, ymax = _ylimits(fracs, True, data_frac_log=0.82)
    fr = drawer.frame(f"fr_xcat_{leg.name}", nb, ymin, ymax, "normalized events (CR)", labels,
                      label_size=0.045)
    if ratio:
        fr.GetXaxis().SetLabelSize(0)
        fr.GetYaxis().SetTitleSize(0.055)
        fr.GetYaxis().SetLabelSize(0.05)
        fr.GetYaxis().SetTitleOffset(0.8)
        fr.GetYaxis().ChangeLabel(1, -1, 0)
    else:
        fr.GetXaxis().SetTitle(_VARS[lv['inner']][2])
        fr.GetXaxis().SetTitleOffset(1.05)
        fr.GetYaxis().SetTitleOffset(0.8)
    fr.Draw("AXIS")
    drawer.group_decorations(top, fr, groups, ymin, ymax, True, label_y_frac=0.94,
                             text_size=0.05 if ratio else 0.045)
    xl = 1 - top.GetRightMargin() + 0.012
    lg = drawer.keep(ROOT.TLegend(xl, max(0.92 - (0.15 if ratio else 0.075) * n, 0.04), 0.995, 0.92))
    lg.SetBorderSize(0)
    lg.SetFillStyle(0)
    lg.SetTextSize(0.04 if ratio else 0.035)
    for i, p in enumerate(leg.pairs):
        g, _ = drawer.normalized_graph([xcr[p.cr][k] for k in order], range(nb), offs[i],
                                       *style[i], True)
        if g:
            g.Draw("P SAME")
            text = p.label
            if ratio:
                test = shape_test(xcr[p.cr], xsr[p.cr])
                text = f"#splitline{{{p.label}}}{{#scale[0.85]{{VR vs CR: p = {test[2]:.2f}}}}}" if test else text
            lg.AddEntry(g, text, "p")
    lg.Draw()
    top.RedrawAxis()
    drawer.header(top, size_mult=1.15 if ratio else 1.0)

    if ratio:
        bot.cd()
        rats = {p.cr: shape_ratio([xcr[p.cr][k] for k in order], [xsr[p.cr][k] for k in order])
                for p in leg.pairs}
        rmax = math.ceil(_ratio_max([r for v in rats.values() for r in v], floor=2.0, cap=4.0) - 1e-9)
        rf = drawer.frame(f"rf_xcat_{leg.name}", nb, 0.0, rmax, "VR / CR", labels, label_size=0.11)
        rf.GetYaxis().SetNdivisions(500 + (4 if rmax == 2 else rmax), False)
        rf.GetYaxis().ChangeLabel(-1, -1, 0)
        rf.GetYaxis().SetTitleSize(0.11)
        rf.GetYaxis().SetLabelSize(0.1)
        rf.GetYaxis().SetTitleOffset(0.37)
        rf.GetXaxis().SetTitle(_VARS[lv['inner']][2])
        rf.GetXaxis().SetTitleSize(0.12)
        rf.GetXaxis().SetTitleOffset(1.25)
        rf.Draw("AXIS")
        one = drawer.keep(ROOT.TLine(0, 1, nb, 1))
        one.SetLineStyle(2)
        one.Draw()
        drawer.group_decorations(bot, rf, groups, 0.0, rmax, False, label_y_frac=2)
        for i, p in enumerate(leg.pairs):
            full = [(k + 0.5 + offs[i], r[0], r[1], r[2]) for k, r in enumerate(rats[p.cr]) if r and not r[3]]
            empty = [(k + 0.5 + offs[i], r[0], r[1], r[2]) for k, r in enumerate(rats[p.cr]) if r and r[3]]
            for pts, mk in ((full, style[i][0]), (empty, OPEN_MARKER.get(style[i][0], style[i][0]))):
                g = drawer.points(pts, mk, style[i][1], 1.2)
                if g:
                    g.Draw("P SAME")
        bot.RedrawAxis()
    drawer.save(c, outpath)


def write_table(leg, results, xcounts, path):
    lines = [f"# Shape-transfer closure, {leg.name} leg, data",
             f"# analysis config: {leg.analysis_config}", f"# fit config:      {leg.fit_config}", ""]
    for pair, cr, sr, order, test in results:
        lines.append(f"{pair.cr} -> {pair.sr}   [{pair.label}]")
        if test:
            lines.append(f"  chi2/ndf = {test[0]:.2f}/{test[1]}, p = {test[2]:.3f}")
        a_cr, a_sr = cr[0], sr[0]   # anchor: first bin of bin_association
        lines.append(f"  {'CR bin':<40} {'SR bin':<40} {'N_CR':>8} {'N_SR':>8} "
                     f"{'shape ratio':>16} {'SR/pred':>16}")
        ratios = shape_ratio(cr, sr)
        for k in order:
            r = ratios[k]
            rs = ("-" if not r else f"0 (< {r[2]:.3f})" if r[3] else
                  f"{r[0]:.3f} -{r[1]:.3f} +{r[2]:.3f}")
            if k == 0:
                cl = "anchor"
            elif cr[k] and a_cr and a_sr:
                pred = cr[k] * a_sr / a_cr
                rel = math.sqrt((1 / sr[k] if sr[k] else 0) + 1 / cr[k] + 1 / a_cr + 1 / a_sr)
                cl = f"{sr[k] / pred:.3f} +- {sr[k] / pred * rel:.3f}" if sr[k] else f"0 (pred {pred:.2f})"
            else:
                cl = "-"
            lines.append(f"  {pair.cr_bins[k].name:<40} {pair.sr_bins[k].name:<40} "
                         f"{cr[k]:>8} {sr[k]:>8} {rs:>16} {cl:>16}")
        lines.append("")
    if xcounts:
        lines.append("Cross-category grid (CR and VR channels, each channel's selection without bin cuts)")
        for name, cut, _ in cross_cells(leg):
            lines.append(f"  {name}: {cut}")
        for ch, v in xcounts.items():
            lines.append(f"  {ch:<40} " + " ".join(f"{n:>7}" for n in v))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _bin_display_label(bin_, leg):
    lv = leg.vars
    inner = interval_label(lv['inner'], *bin_.bounds[lv['inner']])
    if lv['group']:
        group = interval_label(lv['group'], *bin_.bounds[lv['group']])
        return f"{inner} #times {group}"
    return inner


def _fit_hist_value(hist):
    """Sum a FitDiagnostics histogram's yield and bin errors."""
    if not hist or not hist.InheritsFrom('TH1'):
        raise KeyError("FitDiagnostics histogram is missing or is not a TH1")
    value = sum(float(hist.GetBinContent(i)) for i in range(1, hist.GetNbinsX() + 1))
    variance = sum(float(hist.GetBinError(i)) ** 2 for i in range(1, hist.GetNbinsX() + 1))
    return value, math.sqrt(max(variance, 0.0))


def _resolve_fit_channel(shapes, bin_name):
    names = [key.GetName() for key in shapes.GetListOfKeys()
             if key.GetClassName().startswith('TDirectory')]
    if bin_name in names:
        return bin_name
    matches = [name for name in names if name.endswith('_' + bin_name)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise KeyError(f"FitDiagnostics shapes_fit_b has no channel for {bin_name}")
    raise KeyError(f"FitDiagnostics channel {bin_name} is ambiguous: {matches}")


def read_fit_predictions(path, bins, components=()):
    """Read post-fit background yields/errors and optional process components from ROOT."""
    path = eos_to_xrootd(path)
    f = ROOT.TFile.Open(str(path))
    if not f or f.IsZombie():
        raise OSError(f"cannot open masked FitDiagnostics file {path}")
    shapes = f.Get('shapes_fit_b')
    if not shapes:
        f.Close()
        raise KeyError(f"{path}: no shapes_fit_b directory")
    out = {}
    try:
        for bin_ in bins:
            name = _resolve_fit_channel(shapes, bin_.name)
            channel = shapes.Get(name)
            total, error = _fit_hist_value(channel.Get('total_background'))
            process_yields = {}
            for proc in components:
                proc_hist = channel.Get(proc)
                if not proc_hist:
                    raise KeyError(f"{path}: missing process {proc} in shapes_fit_b/{name}")
                process_yields[proc] = _fit_hist_value(proc_hist)[0]
            out[bin_.name] = {
                'prediction': total,
                'error': error,
                'components': process_yields,
            }
    finally:
        f.Close()
    return out


def read_abcd_profile_intervals(leg, bins):
    """Load optional asymmetric intervals bound to this masked card and mask."""
    if not leg.abcd_profile_intervals:
        return {}
    doc = json.loads(Path(leg.abcd_profile_intervals).read_text())
    if doc.get('schema') != 'llpcombine-masked-abcd-profile-v1' or doc.get('status') != 'ok':
        raise ValueError('Invalid or incomplete ABCD profile interval file')
    if doc.get('method') != 'profile_likelihood' or doc.get('target_observations_used') is not False:
        raise ValueError('ABCD intervals must be profile likelihoods excluding target observations')
    if doc.get('signal_strength') != 0:
        raise ValueError('ABCD closure profiles must be background-only (r=0)')
    request = doc.get('request', {})
    if request.get('mask') != leg.mask_name:
        raise ValueError('ABCD interval mask does not match the configured masked fit')
    explicit_card = getattr(leg, 'masked_fit_datacard', None)
    cards = [Path(explicit_card)] if explicit_card else list(Path(leg.masked_fit_result).parent.glob('*.txt'))
    if len(cards) != 1:
        raise ValueError('ABCD interval verification needs one matching datacard beside the masked ROOT file '
                         'or an explicit masked_fit_datacard path')
    digest = hashlib.sha256(cards[0].read_bytes()).hexdigest()
    if request.get('provenance', {}).get('card_sha256') != digest:
        raise ValueError('ABCD interval provenance is stale or belongs to a different card')
    available_bins = {bin_.name for fit in leg.abcd for bin_ in fit.target_bins}
    selected = set(leg.abcd_profile_channels) if leg.abcd_profile_channels else available_bins
    if not selected.issubset(available_bins):
        raise ValueError('abcd_profile_channels contains an unknown ABCD target')
    masked = set(request.get('masked_channels', []))
    if not available_bins.issubset(masked):
        raise ValueError('ABCD interval likelihood did not hold out every ABCD target')
    intervals = doc.get('intervals', {})
    out = {}
    for bin_ in bins:
        if bin_.name not in selected:
            continue
        item = intervals.get(bin_.name)
        if not item or item.get('status') != 'ok':
            raise ValueError(f'Missing valid profile interval for {bin_.name}')
        values = [item.get(key) for key in ['prediction', 'lower', 'upper', 'error_lo', 'error_hi']]
        if any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in values):
            raise ValueError(f'Nonfinite ABCD interval: {bin_.name}')
        pred, low, high, elo, ehi = values
        if not 0 <= low <= pred <= high or elo < 0 or ehi < 0:
            raise ValueError(f'Invalid ABCD interval ordering: {bin_.name}')
        if not math.isclose(pred-low, elo, rel_tol=1e-6, abs_tol=1e-8) or not math.isclose(
                high-pred, ehi, rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError(f'Inconsistent asymmetric errors: {bin_.name}')
        cl = item.get('confidence_level', 0)
        if not isinstance(cl, (int, float)) or not 0 < cl < 1 or not math.isclose(
                cl, request.get('confidence_level', 0), rel_tol=1e-8):
            raise ValueError(f'Invalid confidence level for {bin_.name}')
        cutoff = item.get('delta_nll_cutoff', 0)
        endpoints = item.get('conditional_endpoints', {})
        if cutoff <= 0 or any(not math.isclose(endpoints.get(side, {}).get('delta_nll', -1),
                cutoff, rel_tol=1e-5, abs_tol=1e-6) for side in ['lower', 'upper']):
            raise ValueError(f'Profile endpoint checks failed for {bin_.name}')
        out[bin_.name] = item
    return out


def apply_abcd_profile(prediction, interval):
    if not math.isclose(prediction['prediction'], interval['prediction'], rel_tol=1e-4, abs_tol=1e-6):
        raise ValueError('Profile maximum does not match the masked-fit central prediction')
    return dict(prediction, prediction=interval['prediction'],
                error_lo=interval['error_lo'], error_hi=interval['error_hi'],
                interval_method='profile_likelihood', confidence_level=interval['confidence_level'])


def prediction_errors(row):
    return row.get('error_lo', row.get('error', 0.)), row.get('error_hi', row.get('error', 0.))


def calculate_kappa(pair, counts):
    """Anchor-normalized VR/CR transfer ratios and their shared-anchor covariance."""
    a_cr = counts[pair.cr_bins[0].name]
    a_vr = counts[pair.sr_bins[0].name]
    if a_cr <= 0 or a_vr <= 0:
        return ([{'cr_bin': cr_bin, 'vr_bin': vr_bin, 'value': None,
                  'error_lo': None, 'error_hi': None, 'log_variance': None}
                 for cr_bin, vr_bin in zip(pair.cr_bins[1:], pair.sr_bins[1:])], [], [])
    anchor_log_variance = 1.0 / a_cr + 1.0 / a_vr
    records = []
    for cr_bin, vr_bin in zip(pair.cr_bins[1:], pair.sr_bins[1:]):
        ncr, nvr = counts[cr_bin.name], counts[vr_bin.name]
        if ncr <= 0:
            records.append({'cr_bin': cr_bin, 'vr_bin': vr_bin, 'value': None,
                            'error_lo': None, 'error_hi': None, 'log_variance': None})
            continue
        value = (nvr / ncr) / (a_vr / a_cr)
        if nvr == 0:
            upper = (poisson_interval(0)[1] / ncr) / (a_vr / a_cr)
            records.append({'cr_bin': cr_bin, 'vr_bin': vr_bin, 'value': value,
                            'error_lo': 0.0, 'error_hi': upper, 'log_variance': None})
            continue
        log_variance = 1.0 / ncr + 1.0 / nvr + anchor_log_variance
        records.append({'cr_bin': cr_bin, 'vr_bin': vr_bin, 'value': value,
                        'error_lo': value * math.sqrt(log_variance),
                        'error_hi': value * math.sqrt(log_variance),
                        'log_variance': log_variance})
    valid = [r for r in records if r['value'] is not None]
    covariance = []
    for i, left in enumerate(valid):
        row = []
        for j, right in enumerate(valid):
            if left['value'] == 0 or right['value'] == 0:
                row.append(0.0)
            else:
                log_cov = anchor_log_variance
                if i == j:
                    log_cov += left['log_variance'] - anchor_log_variance
                row.append(left['value'] * right['value'] * log_cov)
        covariance.append(row)
    return records, valid, covariance


def _draw_covariance_graph(drawer, name, title, rows, groups, outpath):
    points, labels = [], []
    for row in rows:
        labels.append(row['label'])
        points.append(row['point'])
    n = len(labels)
    if not n:
        return
    finite = [p for p in points if p is not None]
    ymax = max([1.5] + [p[0] + p[2] for p in finite]) * 1.15
    ymin = max(0.0, min([0.5] + [p[0] - p[1] for p in finite]) - 0.15)
    c = drawer.keep(ROOT.TCanvas(f"c_{name}_{leg_safe(title)}", "", 1350, 760))
    c.SetLeftMargin(0.10)
    c.SetRightMargin(0.03)
    c.SetTopMargin(0.09)
    c.SetBottomMargin(0.27)
    frame = drawer.frame(f"fr_{name}_{leg_safe(title)}", n, ymin, ymax,
                         "#kappa_{i} = (N_{VR,i}/N_{CR,i})/(N_{VR,a}/N_{CR,a})",
                         labels, label_size=min(0.045, 0.60 / max(n, 1)))
    frame.GetXaxis().LabelsOption("v")
    frame.GetYaxis().SetTitleSize(0.045)
    frame.GetYaxis().SetTitleOffset(1.0)
    frame.Draw("AXIS")
    one = drawer.keep(ROOT.TLine(0, 1, n, 1))
    one.SetLineStyle(2)
    one.Draw()
    drawer.group_decorations(c, frame, groups, ymin, ymax, False,
                             label_y_frac=0.92, text_size=0.035)
    g = drawer.points([(i + 0.5, p[0], p[1], p[2])
                       for i, p in enumerate(points) if p is not None],
                      20, ROOT.kBlack, 1.25)
    if g:
        g.Draw("P SAME")
    c.RedrawAxis()
    drawer.header(c)
    drawer.save(c, outpath)


def leg_safe(text):
    return re.sub(r'[^A-Za-z0-9_]+', '_', str(text))


def make_kappa_closure(leg, counts, drawer, outdir):
    rows, groups, covariance_by_pair, table = [], [], {}, [
        f"# Anchor-normalized shape-transfer closure, {leg.name}",
        "# Errors use the delta method; empty VR bins use a Garwood upper limit.",
        "# Bins in a pair share anchor uncertainty; see the covariance matrix JSON.", "",
    ]
    for pair in leg.pairs:
        pair_records, valid, covariance = calculate_kappa(pair, counts)
        start = len(rows)
        pair_label = pair.summary_label
        cov_idx = 0
        pair_entries = []
        for record in pair_records:
            vr_bin = record['vr_bin']
            value = record['value']
            err_lo, err_hi = record['error_lo'], record['error_hi']
            label = _bin_display_label(vr_bin, leg)
            point = (value, err_lo, err_hi) if value is not None else None
            rows.append({'label': label, 'point': point})
            pair_entries.append({
                'cr_bin': record['cr_bin'].name,
                'vr_bin': vr_bin.name,
                'kappa': value,
                'marginal_error_low': err_lo,
                'marginal_error_high': err_hi,
                'covariance_index': cov_idx if value is not None else None,
            })
            if value is not None:
                cov_idx += 1
            table.append(f"{pair.cr} -> {pair.sr} | {record['cr_bin'].name} -> {vr_bin.name} | "
                         f"kappa={value:.6g} -{err_lo:.6g}/+{err_hi:.6g}" if value is not None else
                         f"{pair.cr} -> {pair.sr} | {record['cr_bin'].name} -> {vr_bin.name} | "
                         "undefined (zero CR or anchor count)")
        if len(rows) > start:
            groups.append((pair_label, list(range(start, len(rows)))))
        covariance_by_pair[pair.cr] = {
            'bins': [entry for entry in pair_entries if entry['kappa'] is not None],
            'covariance': covariance,
            'all_bins': pair_entries,
        }
        table.append("")
    _draw_covariance_graph(drawer, f"kappa_{leg.name}", leg.name, rows, groups,
                           outdir / "kappa_closure")
    (outdir / "kappa_closure_table.txt").write_text("\n".join(table) + "\n")
    (outdir / "kappa_closure_covariance.json").write_text(
        json.dumps({'leg': leg.name, 'pairs': covariance_by_pair}, indent=2) + "\n"
    )


def _draw_yield_comparison(drawer, name, title, rows, groups, outpath, ylabel="Observed / predicted"):
    n = len(rows)
    if not n:
        return
    uses_profiles = any(row.get('interval_method') == 'profile_likelihood' for row in rows)
    topmax = max([1.0] + [r['observed'] + poisson_interval(r['observed'])[1] - r['observed']
                          for r in rows])
    topmax = max(topmax, max([r['prediction'] + prediction_errors(r)[1]
                              for r in rows if r.get('prediction') is not None] or [0.0])) * (1.7 if uses_profiles else 1.45)
    canvas = drawer.keep(ROOT.TCanvas(f"c_{name}", "", 1450, 850))
    top = drawer.keep(ROOT.TPad(f"top_{name}", "", 0, 0.31, 1, 1))
    bot = drawer.keep(ROOT.TPad(f"bot_{name}", "", 0, 0, 1, 0.31))
    top.SetLeftMargin(0.10)
    top.SetRightMargin(0.03)
    top.SetTopMargin(0.11)
    top.SetBottomMargin(0.03)
    bot.SetLeftMargin(0.10)
    bot.SetRightMargin(0.03)
    bot.SetTopMargin(0.03)
    bot.SetBottomMargin(0.40)
    top.Draw()
    bot.Draw()

    labels = [r['label'] for r in rows]
    top.cd()
    frame = drawer.frame(f"fr_top_{name}", n, 0, topmax, "Events", labels,
                         label_size=min(0.045, 0.65 / max(n, 1)))
    frame.GetXaxis().SetLabelSize(0)
    frame.GetYaxis().SetTitleSize(0.05)
    frame.Draw("AXIS")
    drawer.group_decorations(top, frame, groups, 0, topmax, False,
                             label_y_frac=0.80 if uses_profiles else 0.94, text_size=0.035)

    xdata, ydata, dlo, dhi = [], [], [], []
    xpred, ypred, perr_lo, perr_hi = [], [], [], []
    xsim, ysim, serr = [], [], []
    components = OrderedDict()
    for i, row in enumerate(rows):
        x = i + 0.5
        count = row['observed']
        lo, hi = poisson_interval(count)
        xdata.append(x); ydata.append(count); dlo.append(count - lo); dhi.append(hi - count)
        if row.get('prediction') is not None:
            elo, ehi = prediction_errors(row)
            xpred.append(x); ypred.append(row['prediction']); perr_lo.append(elo); perr_hi.append(ehi)
        if row.get('simultaneous') is not None:
            xsim.append(x); ysim.append(row['simultaneous']); serr.append(row.get('simultaneous_error', 0.0))
        for label, value in row.get('components', {}).items():
            components.setdefault(label, []).append((x, value))

    prediction_graph = None
    if xpred:
        # Give each per-bin uncertainty box a visible width; zero x errors make E2
        # collapse to a line in ROOT and hide the prediction band.
        half_bin = 0.34
        prediction_graph = drawer.graph(xpred, ypred, [half_bin] * len(xpred), [half_bin] * len(xpred),
                                        perr_lo, perr_hi, 25, ROOT.kAzure + 2, 1.1)
        prediction_graph.SetFillColorAlpha(ROOT.kAzure - 9, 0.34)
        prediction_graph.SetFillStyle(1001)
        prediction_graph.Draw("E2 SAME")
        prediction_graph.Draw("P SAME")
    data_graph = drawer.graph(xdata, ydata, [0.0] * len(xdata), [0.0] * len(xdata),
                              dlo, dhi, 20, ROOT.kBlack, 1.25)
    data_graph.Draw("P SAME")
    simultaneous_graph = None
    if xsim:
        simultaneous_graph = drawer.graph(xsim, ysim, [0.0] * len(xsim), [0.0] * len(xsim),
                                          serr, serr, 24, ROOT.kMagenta + 1, 1.1)
        simultaneous_graph.Draw("P SAME")
    component_graphs = {}
    for label, values in components.items():
        if not values:
            continue
        color, marker = ((ROOT.kOrange + 7, 22) if "prompt" in label.lower()
                         else (ROOT.kGreen + 2, 23))
        offset = 0.11 if "prompt" in label.lower() else -0.11
        g = drawer.points([(x + offset, value, 0.0, 0.0) for x, value in values], marker, color, 1.0)
        if g:
            g.Draw("P SAME")
            component_graphs[label] = g

    legend = drawer.keep(ROOT.TLegend(0.12, 0.77, 0.56, 0.90))
    legend.SetBorderSize(0)
    legend.SetFillStyle(0)
    legend.SetTextSize(0.032)
    legend.SetNColumns(2)
    legend.AddEntry(data_graph, "Observed", "pe")
    if prediction_graph:
        predicted = [row for row in rows if row.get('prediction') is not None]
        profiled = [row for row in predicted if row.get('interval_method') == 'profile_likelihood']
        if len(profiled) == len(predicted):
            label = f"Masked BG ({100*profiled[0]['confidence_level']:.0f}% profile)"
        elif profiled:
            label = 'Masked BG (mixed intervals)'
        else:
            label = 'Masked-fit background'
        legend.AddEntry(prediction_graph, label, "fpe")
    if simultaneous_graph:
        legend.AddEntry(simultaneous_graph, "Simultaneous-fit diagnostic", "pe")
    for label, graph in component_graphs.items():
        legend.AddEntry(graph, label, "p")
    legend.Draw()
    drawer.header(top)
    top.RedrawAxis()

    bot.cd()
    ratio_values = [r['observed'] / r['prediction'] for r in rows
                    if r.get('prediction') is not None and r['prediction'] > 0]
    ratio_errors = [(poisson_interval(r['observed'])[1] - r['observed']) / r['prediction']
                    for r in rows if r.get('prediction') is not None and r['prediction'] > 0]
    rmax = min(5.0, max([2.0] + [v + e for v, e in zip(ratio_values, ratio_errors)]) * 1.2)
    rframe = drawer.frame(f"fr_bot_{name}", n, 0, rmax, ylabel, labels,
                         label_size=min(0.060, 0.85 / max(n, 1)))
    rframe.GetXaxis().LabelsOption("v")
    rframe.GetYaxis().SetTitleSize(0.10)
    rframe.GetYaxis().SetLabelSize(0.085)
    rframe.GetYaxis().SetTitleOffset(0.48)
    rframe.GetXaxis().SetTitleSize(0.11)
    rframe.GetXaxis().SetLabelSize(min(0.060, 0.85 / max(n, 1)))
    rframe.Draw("AXIS")
    drawer.group_decorations(bot, rframe, groups, 0, rmax, False,
                             label_y_frac=2, text_size=0.03)
    one = drawer.keep(ROOT.TLine(0, 1, n, 1))
    one.SetLineStyle(2)
    one.Draw()
    if xpred:
        rel_lo = [e / p if p > 0 else 0.0 for p, e in zip(ypred, perr_lo)]
        rel_hi = [e / p if p > 0 else 0.0 for p, e in zip(ypred, perr_hi)]
        fit_band = drawer.graph(xpred, [1.0] * len(xpred), [half_bin] * len(xpred),
                                [half_bin] * len(xpred), rel_lo, rel_hi, 0, ROOT.kAzure + 2, 1.0)
        fit_band.SetFillColorAlpha(ROOT.kAzure - 9, 0.34)
        fit_band.SetFillStyle(1001)
        fit_band.Draw("E2 SAME")
        ratio_pts = []
        for i, row in enumerate(rows):
            pred = row.get('prediction')
            if pred is None or pred <= 0:
                continue
            obs = row['observed']
            lo, hi = poisson_interval(obs)
            ratio_pts.append((i + 0.5, obs / pred, (obs - lo) / pred, (hi - obs) / pred))
        data_ratio = drawer.points(ratio_pts, 20, ROOT.kBlack, 1.15)
        if data_ratio:
            data_ratio.Draw("P SAME")
    bot.RedrawAxis()
    drawer.save(canvas, outpath)


def make_heldout_yields(leg, counts, drawer, outdir):
    fit_bins = [b for pair in leg.pairs for b in pair.sr_bins[1:]]
    masked = read_fit_predictions(leg.masked_fit_result, fit_bins)
    simultaneous = (read_fit_predictions(leg.simultaneous_fit_result, fit_bins)
                    if leg.simultaneous_fit_result else {})
    rows, groups = [], []
    for pair in leg.pairs:
        start = len(rows)
        order, _ = layout([b.bounds for b in pair.sr_bins], leg.vars)
        for idx in order:
            if idx == 0:  # the first configured target bin is the retained normalization anchor
                continue
            bin_ = pair.sr_bins[idx]
            fit = masked[bin_.name]
            sim = simultaneous.get(bin_.name)
            rows.append({
                'label': _bin_display_label(bin_, leg),
                'channel': bin_.name,
                'observed': counts[bin_.name],
                'prediction': fit['prediction'],
                'error': fit['error'],
                'simultaneous': sim['prediction'] if sim else None,
                'simultaneous_error': sim['error'] if sim else 0.0,
                'components': {},
            })
        if len(rows) > start:
            groups.append((pair.summary_label, list(range(start, len(rows)))))
    _draw_yield_comparison(drawer, f"heldout_{leg.name}", leg.name, rows, groups,
                           outdir / "heldout_yields")
    lines = [f"# Held-out VR yields, {leg.name}",
             f"# masked fit ({leg.mask_name}): {leg.masked_fit_result}",
             f"# unmasked diagnostic fit: {leg.simultaneous_fit_result or 'not configured'}",
             "# The configured first-bin normalization anchor is retained in the likelihood and omitted here.", ""]
    for r in rows:
        lines.append(f"{r['channel']}  observed={r['observed']}  "
                     f"masked_prediction={r['prediction']:.6g} +/- {r['error']:.6g}  "
                     f"simultaneous={r['simultaneous'] if r['simultaneous'] is not None else 'NA'}")
    (outdir / "heldout_yields_table.txt").write_text("\n".join(lines) + "\n")


def _abcd_bin_index(bin_):
    match = re.search(r'(\d{2})$', bin_.name)
    return match.group(1) if match else bin_.name


def _abcd_channel_label(channel, is_target=False):
    if is_target:
        return "Late non-BH target"
    low = channel.lower()
    if 'bhlate' in low:
        return "BH late control"
    if 'medisolate' in low:
        return "MedIso late"
    if 'tightisoearly' in low:
        return "TightIso early"
    if 'medisoearly' in low:
        return "MedIso early"
    return channel


def make_abcd_closure(leg, counts, drawer, outdir):
    for fit_index, fit in enumerate(leg.abcd):
        required_bins = list(fit.target_bins)
        for bins in fit.control_bins.values():
            required_bins.extend(bins)
        required_bins.extend(fit.beam_halo_bins)
        if any(b.name not in counts for b in required_bins):
            missing = [b.name for b in required_bins if b.name not in counts]
            print(f"[{leg.name}] ABCD closure skipped; saved counts lack {len(missing)} bins "
                  f"(e.g. {missing[0]}). Rerun counting without --counts.")
            continue

        component_names = ['bkg'] + fit.target_processes
        predictions = read_fit_predictions(leg.masked_fit_result, fit.target_bins,
                                           components=component_names)
        profiles = read_abcd_profile_intervals(leg, fit.target_bins)
        for channel, interval in profiles.items():
            predictions[channel] = apply_abcd_profile(predictions[channel], interval)
        controls = []
        if fit.beam_halo_channel and fit.beam_halo_bins:
            controls.append((fit.beam_halo_channel, fit.beam_halo_bins))
        controls.extend((ch, fit.control_bins[ch]) for ch in fit.control_channels)
        control_maps = {
            ch: {_abcd_bin_index(b): b for b in bins}
            for ch, bins in controls
        }

        rows, groups, table = [], [], [
            f"# Delayed-photon ABCD closure, {leg.name}",
            f"# target: {fit.target}; masked fit: {leg.masked_fit_result}",
            "# Target total is compared with observed counts; components are shown separately.", "",
        ]
        if profiles:
            table.insert(3, f'# Asymmetric profile intervals: {leg.abcd_profile_intervals}; target data excluded.')
        for target_bin in fit.target_bins:
            suffix = _abcd_bin_index(target_bin)
            start = len(rows)
            for channel, _ in controls:
                control_bin = control_maps[channel].get(suffix)
                if control_bin is None:
                    raise ValueError(f"{leg.name} ABCD config: no {channel} bin matches {suffix}")
                rows.append({
                    'label': _abcd_channel_label(channel),
                    'channel': control_bin.name,
                    'observed': counts[control_bin.name],
                    'prediction': None,
                    'error': 0.0,
                    'components': {},
                })
            fit_values = predictions[target_bin.name]
            components = {
                'Beam-halo transfer (bkg)': fit_values['components']['bkg'],
                'Prompt ABCD (bkgprompt)': fit_values['components'].get('bkgprompt', 0.0),
            }
            total_components = sum(components.values())
            if not math.isclose(total_components, fit_values['prediction'], rel_tol=1e-4, abs_tol=1e-3):
                print(f"[{leg.name}] warning: component sum for {target_bin.name} is "
                      f"{total_components:.6g}, total_background is {fit_values['prediction']:.6g}")
            rows.append({
                'label': _abcd_channel_label(fit.target, is_target=True),
                'channel': target_bin.name,
                'observed': counts[target_bin.name],
                'prediction': fit_values['prediction'],
                'error': fit_values['error'],
                'error_lo': fit_values.get('error_lo', fit_values['error']),
                'error_hi': fit_values.get('error_hi', fit_values['error']),
                'interval_method': fit_values.get('interval_method', 'covariance'),
                'confidence_level': fit_values.get('confidence_level'),
                'components': components,
            })
            groups.append((_bin_display_label(target_bin, leg), list(range(start, len(rows)))))
            obs = counts[target_bin.name]
            ratio = obs / fit_values['prediction'] if fit_values['prediction'] > 0 else float('nan')
            if fit_values.get('interval_method') == 'profile_likelihood':
                err = (f"-{fit_values['error_lo']:.6g} +{fit_values['error_hi']:.6g} "
                       f"({100*fit_values['confidence_level']:.3g}% profile)")
            else:
                err = f"+/- {fit_values['error']:.6g} (covariance)"
            table.append(f"{target_bin.name}: observed={obs}, total={fit_values['prediction']:.6g} "
                         f"{err}, bkg(BH)={components['Beam-halo transfer (bkg)']:.6g}, "
                         f"bkgprompt={components['Prompt ABCD (bkgprompt)']:.6g}, data/pred={ratio:.6g}")
            for channel, _ in controls:
                control_bin = control_maps[channel][suffix]
                table.append(f"  {control_bin.name}: observed={counts[control_bin.name]}")
        suffix = f"_{fit_index}" if len(leg.abcd) > 1 else ""
        name = f"abcd_{leg.name}{suffix}"
        _draw_yield_comparison(drawer, name, leg.name, rows, groups,
                               outdir / f"delayed_photon_abcd{suffix}")
        (outdir / f"delayed_photon_abcd_table{suffix}.txt").write_text("\n".join(table) + "\n")


def make_plots(legs, counts, drawer, output):
    for leg in legs:
        cnt = counts[leg.name]
        outdir = Path(output) / leg.name
        outdir.mkdir(parents=True, exist_ok=True)
        results = []
        for pair in leg.pairs:
            cr = [cnt[b.name] for b in pair.cr_bins]
            sr = [cnt[b.name] for b in pair.sr_bins]
            order, test = plot_pair(drawer, leg, pair, cr, sr, outdir / f"tf_closure_{pair.cr}")
            results.append((pair, cr, sr, order, test))
            ptxt = f"p = {test[2]:.3f}" if test else "no data"
            print(f"  [{leg.name}] {pair.cr} -> {pair.sr}: N_CR = {sum(cr)}, N_VR = {sum(sr)}, {ptxt}")
        plot_summary(drawer, leg, results, outdir / "tf_closure_summary")
        xcounts = {}
        if leg.cross_edges:
            cells = cross_cells(leg)
            xcr = {p.cr: [cnt[f"xcat/{p.cr}/{n}"] for n, _, _ in cells] for p in leg.pairs}
            have_vr = all(f"xcat/{p.sr}/{n}" in cnt for p in leg.pairs for n, _, _ in cells)
            # keyed by CR channel, like xcr
            xsr = ({p.cr: [cnt[f"xcat/{p.sr}/{n}"] for n, _, _ in cells] for p in leg.pairs}
                   if have_vr else {})
            plot_cross_category(drawer, leg, xcr, xsr, outdir / "cross_category")
            xcounts = dict(xcr)
            xcounts.update({f"{p.sr} (VR)": xsr[p.cr] for p in leg.pairs if p.cr in xsr})
        write_table(leg, results, xcounts, outdir / "tf_closure_table.txt")
        make_kappa_closure(leg, cnt, drawer, outdir)
        if leg.masked_fit_result and 'heldout_yields' in leg.masked_products:
            make_heldout_yields(leg, cnt, drawer, outdir)
        if leg.masked_fit_result and 'delayed_photon_abcd' in leg.masked_products:
            make_abcd_closure(leg, cnt, drawer, outdir)
