#!/usr/bin/env python3
"""Build the local multi-page LLP results report from available result files."""

from __future__ import annotations

import csv
import html
import os
from pathlib import Path
from urllib.parse import quote


PLOTS = Path(__file__).resolve().parent
COMBINE = PLOTS.parent / "LLPCombine"
REPORT = PLOTS / "results_report"
INDEX = PLOTS / "results_report.html"

PAGES = [
    ("event_distributions.html", "Event distributions"),
    ("background_fits.html", "Background fits"),
    ("expected_limits.html", "Expected limits"),
    ("validation_closure.html", "Validation and closure"),
    ("fit_quality.html", "Significance and fit quality"),
    ("ctau_limits.html", "Lifetime-dependent limits"),
    ("result_tables.html", "Result tables and audit"),
]

CSS = """
:root{color-scheme:light;--ink:#17222d;--muted:#5c6b78;--line:#d7e0e8;--paper:#fff;--wash:#f3f7fa;--blue:#145c91;--blue-dark:#103f60;--teal:#147c76;--amber:#8a5700;--amber-bg:#fff6df;--green:#1b6b48;--green-bg:#eaf7ef;--shadow:0 8px 28px rgba(22,48,68,.07)}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:var(--wash);color:var(--ink);font:15.5px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}a{color:var(--blue);text-underline-offset:3px}a:hover{color:var(--blue-dark)}
header{padding:30px max(20px,calc((100vw - 1240px)/2));background:linear-gradient(120deg,#123b5a,#146e85 72%,#1b817a);color:#fff}header p{margin:0;color:#d7edf1}.eyebrow{font-size:.78rem;letter-spacing:.12em;text-transform:uppercase;font-weight:700}h1{margin:5px 0 8px;font-size:clamp(1.8rem,3.3vw,2.6rem);line-height:1.15;letter-spacing:-.03em}header .lede{max-width:950px}
.topnav{display:flex;flex-wrap:wrap;gap:7px;margin-top:17px}.topnav a{padding:5px 9px;border:1px solid rgba(255,255,255,.32);border-radius:7px;color:white;text-decoration:none;font-size:.86rem}.topnav a:hover{background:rgba(255,255,255,.12)}
main{width:min(1240px,100%);margin:0 auto;padding:24px}.panel{margin:0 0 20px;padding:23px 26px;border:1px solid var(--line);border-radius:15px;background:var(--paper);box-shadow:var(--shadow)}h2{margin:0 0 9px;font-size:1.45rem;line-height:1.25}h3{margin:23px 0 5px;font-size:1.12rem}.muted,.intro{color:var(--muted)}.intro{max-width:1000px}.facts{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:17px 0}.fact,.card{padding:13px;border:1px solid var(--line);border-radius:11px;background:#f8fbfd}.fact strong{display:block;color:var(--blue-dark);font-size:1.25rem}.fact span{color:var(--muted);font-size:.84rem}.callout{margin:14px 0;padding:12px 15px;border-left:4px solid var(--amber);border-radius:7px;background:var(--amber-bg)}.callout.good{border-left-color:var(--green);background:var(--green-bg)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.card h3{margin:0 0 4px}.card p{margin:5px 0;color:var(--muted)}.count{display:inline-block;padding:2px 8px;border-radius:999px;background:#e9f3f8;color:var(--blue-dark);font-size:.78rem;font-weight:700}.path{display:block;margin-top:8px;overflow-wrap:anywhere;font: .82rem ui-monospace,SFMono-Regular,Menlo,monospace;color:#465d6c}
.group{margin:18px 0 8px;padding-top:15px;border-top:1px solid var(--line)}.group h3{margin-top:0}.plot-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px}.plot{border:1px solid var(--line);border-radius:10px;background:#fff;overflow:hidden}.plot summary{padding:10px 12px;cursor:pointer;font-weight:600;overflow-wrap:anywhere}.plot-body{padding:0 12px 12px}.plot-links{display:flex;gap:9px;flex-wrap:wrap;margin:0 0 8px;font-size:.88rem}.plot iframe{width:100%;height:500px;border:1px solid var(--line);background:#f7f9fa}.plot img{display:block;max-width:100%;max-height:680px;margin:0 auto;border:1px solid var(--line)}
.file-list{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.file-list a{display:inline-block;padding:5px 9px;border:1px solid #c4d6e2;border-radius:7px;background:#f5fafc;font-size:.88rem;text-decoration:none}.table-wrap{max-height:75vh;overflow:auto;border:1px solid var(--line);border-radius:9px}table{width:100%;border-collapse:collapse;font-size:.82rem}th,td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{position:sticky;top:0;background:#eff5f8;color:var(--blue-dark)}td{overflow-wrap:anywhere}.inline-path{font: .85em ui-monospace,SFMono-Regular,Menlo,monospace;background:#eef3f6;padding:2px 4px;border-radius:4px}
footer{width:min(1240px,100%);margin:0 auto;padding:0 24px 30px;color:var(--muted);font-size:.85rem}@media(max-width:760px){main{padding:14px}.panel{padding:18px}.facts{grid-template-columns:repeat(2,minmax(0,1fr))}.grid,.plot-grid{grid-template-columns:1fr}header{padding:24px 18px}.plot iframe{height:400px}}
"""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def href(target: Path, page: Path) -> str:
    rel = os.path.relpath(target.resolve(), page.parent.resolve()).replace(os.sep, "/")
    return quote(rel, safe="/._-()")


def nav(page: Path) -> str:
    index_href = href(INDEX, page)
    links = [f'<a href="{index_href}">Report overview</a>']
    for filename, title in PAGES:
        target = REPORT / filename
        links.append(f'<a href="{href(target, page)}">{esc(title)}</a>')
    return "<nav class=\"topnav\" aria-label=\"Report pages\">" + "".join(links) + "</nav>"


def page_shell(title: str, intro: str, page: Path, body: str) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="{esc(title)} in the combined Run 2 and Run 3 LLP results report."><title>{esc(title)} | LLP Search Results</title><style>{CSS}</style></head>
<body><header><p class="eyebrow">LLP results report · family page</p><h1>{esc(title)}</h1><p class="lede">{esc(intro)}</p>{nav(page)}</header><main>{body}</main>
<footer>Generated from local result files. Links expect LLPCombine and LLPStandardPlots to remain side by side under <span class="inline-path">codex_projects/</span>.</footer></body></html>"""


def all_files(root: Path, suffixes: set[str]) -> list[Path]:
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes)


def plot_card(path: Path, page: Path, png: Path | None = None) -> str:
    target = href(path, page)
    title = path.stem.replace("_", " ")
    links = [f'<a href="{target}" target="_blank" rel="noopener">Open PDF</a>']
    preview = f'<iframe loading="lazy" title="{esc(title)}" src="{target}#view=FitH"></iframe>'
    if png and png.is_file():
        png_href = href(png, page)
        links.append(f'<a href="{png_href}" target="_blank" rel="noopener">Open PNG</a>')
    return f'<details class="plot"><summary>{esc(title)}</summary><div class="plot-body"><div class="plot-links">{" · ".join(links)}</div>{preview}</div></details>'


def plot_group(title: str, description: str, files: list[Path], page: Path, root: Path | None = None) -> str:
    root_text = f'<span class="path">{esc(root.relative_to(PLOTS) if root and root.is_relative_to(PLOTS) else root.relative_to(COMBINE) if root and root.is_relative_to(COMBINE) else root or "")}</span>' if root else ""
    cards = []
    for item in files:
        png = item.with_suffix(".png") if item.suffix.lower() == ".pdf" else None
        cards.append(plot_card(item, page, png))
    gallery = "<div class=\"plot-grid\">" + "".join(cards) + "</div>" if cards else '<p class="muted">No matching plot files are present yet. Rebuild this report after the production outputs arrive.</p>'
    return f'<section class="group"><h3>{esc(title)} <span class="count">{len(files)} plots</span></h3><p class="muted">{esc(description)}</p>{f"<p>Folder: {root_text}</p>" if root_text else ""}{gallery}</section>'


def downloadable_files(files: list[Path], page: Path) -> str:
    if not files:
        return '<p class="muted">No matching files are present yet.</p>'
    return '<div class="file-list">' + "".join(
        f'<a href="{href(p, page)}" target="_blank" rel="noopener">{esc(p.name)}</a>' for p in files
    ) + "</div>"


def csv_details(path: Path, page: Path, label: str) -> str:
    if not path.is_file():
        return f'<p class="muted">{esc(label)} is not present.</p>'
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        return f'<p class="muted">{esc(label)} has no rows.</p>'
    columns = list(rows[0])
    head = "".join(f"<th>{esc(col)}</th>" for col in columns)
    body = "".join("<tr>" + "".join(f"<td>{esc(row.get(col, ''))}</td>" for col in columns) + "</tr>" for row in rows)
    return f'<details><summary>{esc(label)} · {len(rows)} rows (expand)</summary><p><a href="{href(path, page)}" target="_blank" rel="noopener">Download/open CSV</a></p><div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div></details>'


def html_table(headers: list[str], rows: list[list[object]]) -> str:
    head = "".join(f"<th>{esc(value)}</th>" for value in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(value)}</td>" for value in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def analysis_json_summary(path: Path, page: Path) -> str:
    if not path.is_file():
        return '<p class="muted">The normalized results JSON is not present.</p>'
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    runs = data.get("runs", [])
    rows = []
    total_records = total_limits = total_gof = 0
    for run in runs:
        records = run.get("records", [])
        limits = sum(bool(record.get("limits")) for record in records)
        gof = sum(record.get("gof_p_value") is not None for record in records)
        ctaus = sorted({float(record["ctau_cm"]) for record in records if record.get("ctau_cm") is not None})
        meta = run.get("metadata", {})
        rows.append([
            run.get("label", ""),
            f'{meta.get("model", "—")} / {meta.get("selection", "—")}',
            len(records), limits, gof,
            ", ".join(f"{x:g}" for x in ctaus) if ctaus else "—",
        ])
        total_records += len(records)
        total_limits += limits
        total_gof += gof
    summary = (f'<p>This file is a normalized <code>{esc(data.get("schema", "results"))}</code> export (schema v{esc(data.get("schema_version", "?"))}). '
               f'It contains {len(runs)} run entries, {total_records} signal-point records, {total_limits} limit records, and {total_gof} GOF p-values.</p>')
    table = html_table(["Run", "Model / selection", "Records", "With limits", "With GOF p-value", "cτ values (cm)"], rows)
    raw = downloadable_files([path], page)
    return summary + table + '<p class="muted">Each record carries the signal mass point, cτ, limit quantiles, and any attached significance/GOF fields.</p>' + raw


def audit_json_summary(path: Path, page: Path) -> str:
    if not path.is_file():
        return '<p class="muted">The sparse-bin audit JSON is not present.</p>'
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    thresholds = data.get("thresholds", {})
    rows = []
    for run in data.get("runs", []):
        card_bins = run.get("card_bins", [])
        fit_bins = run.get("fitdiagnostics_bins", [])
        bfi_bins = run.get("bfi_sparse_bins", [])
        problems = run.get("problems", [])
        card_flags = sum(bool(item.get("flags")) for item in card_bins)
        fit_flags = sum(bool(item.get("flags")) for item in fit_bins)
        zero_negative = sum(len(item.get("zero_or_negative_processes", [])) for item in card_bins)
        rows.append([
            run.get("label", ""), len(card_bins), len(fit_bins), card_flags, fit_flags,
            zero_negative, len(bfi_bins), len(problems),
        ])
    threshold_note = (f'<p>Audit thresholds: effective MC events &lt; {esc(thresholds.get("minimum_effective_events", "—"))}; '
                      f'control count &lt; {esc(thresholds.get("minimum_control_events", "—"))}; '
                      f'near-zero epsilon = {esc(thresholds.get("zero_epsilon", "—"))}.</p>')
    table = html_table(["Run", "Card bins", "FitDiag rows", "Flagged card bins", "Flagged fit rows", "Zero/negative processes", "BFI sparse rows", "Problems"], rows)
    note = '<div class="callout">The current audit manifest did not provide BFI JSON inputs. Therefore “0 BFI sparse rows” means raw BFI effective-count support was not evaluated here; it does not establish that every MC bin has adequate statistics. Card rates and available FitDiagnostics rows were audited.</div>'
    raw = downloadable_files([path], page)
    return threshold_note + table + note + raw


def ctau_json_summary(results_path: Path, reliability_path: Path, page: Path) -> str:
    import json
    if not results_path.is_file():
        return '<p class="muted">The normalized cτ results JSON is not present.</p>'
    results = json.loads(results_path.read_text(encoding="utf-8"))
    reliability = json.loads(reliability_path.read_text(encoding="utf-8")) if reliability_path.is_file() else {}
    decisions = reliability.get("records", [])
    by_key: dict[tuple[str, float], list[dict]] = {}
    for decision in decisions:
        key = (str(decision.get("model", "")), float(decision.get("ctau_cm", 0)))
        by_key.setdefault(key, []).append(decision)
    rows = []
    record_total = 0
    for run in results.get("runs", []):
        records = run.get("records", [])
        meta = run.get("metadata", {})
        model = str(meta.get("model", ""))
        ctau = float(records[0].get("ctau_cm", 0)) if records else 0.0
        decisions_here = by_key.get((model, ctau), [])
        included = sum(bool(item.get("include")) for item in decisions_here)
        rows.append([model, f"{ctau:g}", len(decisions_here), included,
                     len(decisions_here) - included, len(records),
                     sum(bool(record.get("limits")) for record in records)])
        record_total += len(records)
    thresholds = reliability.get("thresholds", {})
    summary = (f'<p>The normalized scan JSON contains {len(results.get("runs", []))} model/lifetime entries and '
               f'{record_total} collected limit records. The reliability file has {len(decisions)} decisions; '
               f'current criteria are N<sub>eff</sub> &lt; {esc(thresholds.get("min_n_eff", "—"))} or '
               f'efficiency &lt; {esc(thresholds.get("min_efficiency", "—"))}.</p>')
    table = html_table(["Model", "cτ (cm)", "Decisions", "Included", "Excluded", "Limit records", "With limits"], rows)
    raw = downloadable_files([p for p in (results_path, reliability_path) if p.is_file()], page)
    return summary + table + '<p class="muted">The limit records contain the expected quantiles and observed-card quantile used by the cτ curves. Reliability decisions supply the gaps for excluded points.</p>' + raw


def distribution_files() -> tuple[list[Path], list[Path], list[Path]]:
    files = []
    ignored = {".git", "results_report", "src", "tools", "config", "macro"}
    explicit = [
        PLOTS / "1d_ms_rs_crdata_vs_sig_uncompressed_vAdjAmp",
        PLOTS / "1d_risr_ptisr_crdata_vs_sig_compressed_vAdjAmp",
    ]
    for root in explicit:
        files.extend(all_files(root, {".pdf"}))
    for p in all_files(PLOTS, {".pdf"}):
        rel = p.relative_to(PLOTS)
        parts = rel.parts
        if any(part in ignored for part in parts):
            continue
        if any(part.startswith("tf_closure") for part in parts):
            continue
        if parts[0] == "plots" and "fit_plots_vAdjAmp" in parts:
            continue
        if p in files:
            continue
        lower_parts = [part.lower() for part in parts]
        plot_dirs = {"1d_plots", "2d_plots", "unrolled_plots", "unrolled_plots_norm", "ratio_plots", "cr_vs_sig_plots"}
        looks_like_main = any(part in plot_dirs for part in lower_parts)
        looks_like_adjamp = "vadjamp" in "/".join(lower_parts)
        if looks_like_main and looks_like_adjamp:
            files.append(p)
    files = sorted(set(files))
    big = [p for p in files if any(s in str(p).lower() for s in ("uncompressed", "ms_rs", "bigguy"))]
    little = [p for p in files if any(s in str(p).lower() for s in ("compressed", "risr", "ptisr", "littleguy"))]
    other = [p for p in files if p not in big and p not in little]
    return big, little, other


def write_index() -> None:
    page = INDEX
    distribution_big, distribution_little, distribution_other = distribution_files()
    fit_big = all_files(PLOTS / "plots/fit_plots_vAdjAmp/FullRegions/BigGuy", {".pdf"})
    fit_little = all_files(PLOTS / "plots/fit_plots_vAdjAmp/FullRegions/LittleGuy", {".pdf"})
    gof_big = list((COMBINE / "datacards_BigGuy_NonCompressed_FullRegions_vAdjAmp_AllYears").rglob("gof_saturated.pdf"))
    gof_little = list((COMBINE / "datacards_LittleGuy_Compressed_FullRegions_vAdjAmp_AllYears").rglob("gof_saturated.pdf"))
    closure = sum(len(all_files(PLOTS / name, {".pdf"})) for name in (
        "tf_closure_vAdjAmp", "tf_closure_vAdjAmp_shape_transfer", "tf_closure_vAdjAmp_delayed_photon_abcd"
    ))
    ctau = all_files(COMBINE / "ctau_scan_vAdjAmp_AllYears_Z50G50/plots_by_model", {".pdf"})
    maps = all_files(COMBINE / "limits", {".pdf"})
    family_cards = []
    for filename, title in PAGES:
        descriptions = {
            "event_distributions.html": "Selected-event shapes and control-to-signal-region comparisons.",
            "background_fits.html": "Prefit and postfit channel, pair, and combined views.",
            "expected_limits.html": "Expected sensitivity maps and collected limit summaries.",
            "validation_closure.html": "Direct transfer checks and masked held-out predictions.",
            "fit_quality.html": "Per-point GOF plots, significance summaries, and sparse-bin checks.",
            "ctau_limits.html": "Reliability-aware expected/observed limit curves versus lifetime.",
            "result_tables.html": "Normalized result tables, audit tables, and scan provenance.",
        }
        family_cards.append(f'<a class="card" href="{href(REPORT / filename, page)}"><h3>{esc(title)}</h3><p>{esc(descriptions[filename])}</p></a>')
    body = f"""
<section class="panel"><h2>Executive summary</h2>
<p class="intro">This report organizes the combined Run 2 + Run 3 production for the BigGuy noncompressed and LittleGuy compressed analyses. Data and signal use vAdjAmp skims, background MC uses v54, the integrated luminosity is 444.67 fb<sup>−1</sup>, and the displayed branching-ratio point is Z50G50.</p>
<p class="intro">Each family page has one shared explanation followed by BigGuy/LittleGuy or product-specific subfamilies. Plot cards expand to preview a PDF; direct links open the original result file. CSV tables are expandable where available.</p>
<div class="facts"><div class="fact"><strong>{len(distribution_big)+len(distribution_little)+len(distribution_other)}</strong><span>distribution PDFs currently found</span></div><div class="fact"><strong>{len(fit_big)+len(fit_little)}</strong><span>representative-point fit PDFs</span></div><div class="fact"><strong>{len(gof_big)+len(gof_little)}</strong><span>per-point GOF PDFs</span></div><div class="fact"><strong>{len(ctau)}</strong><span>cτ curves by model and mass</span></div></div>
<div class="callout good"><strong>Shared analysis context is defined here once.</strong> The detail pages focus on each family’s methods and what its plots are designed to show, without repeating the full production setup.</div>
</section>
<section class="panel"><h2>Report guide</h2><p class="intro">Choose a family to see its full local plot inventory, explanations, and supporting files.</p><div class="grid">{"".join(family_cards)}</div></section>
<section class="panel"><h2>Current coverage notes</h2>
<ul><li>Distribution pages discover the current CR-to-SR plots plus matching vAdjAmp <code>main.py</code> output folders. Rebuild the report after the two <code>--plots all</code> runs finish to refresh their galleries.</li>
<li>The current mass-plane PDF filenames contain mixed model labels; the limit-map page keeps that provenance caveat visible.</li>
<li>The cτ page uses the model-labeled plot directory, with reliability decisions linked beside the curves.</li></ul>
</section>"""
    html_text = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="description" content="Guide to the combined Run 2 and Run 3 LLP search results."><title>LLP Search Results | Overview</title><style>{CSS}</style></head><body>
<header><p class="eyebrow">Results report · overview</p><h1>Long-Lived Particle Search<br>Run 2 + Run 3 Results</h1><p class="lede">Summary and navigation for the current vAdjAmp production, fit, closure, significance, and lifetime-dependent limit products.</p></header><main>{body}</main><footer>Local report generated by <span class="inline-path">build_results_report.py</span>. Links assume LLPCombine and LLPStandardPlots are side by side under <span class="inline-path">codex_projects/</span>.</footer></body></html>"""
    INDEX.write_text(html_text, encoding="utf-8")


def write_family_pages() -> None:
    REPORT.mkdir(parents=True, exist_ok=True)

    page = REPORT / "event_distributions.html"
    big, little, other = distribution_files()
    body = '<section class="panel"><p class="intro">These plots show selected event distributions and the control selections used to constrain or compare with the search regions. BigGuy uses the M<sub>S</sub>–R<sub>S</sub> plane; LittleGuy uses ISR observables.</p>'
    bigroots = [PLOTS / "1d_ms_rs_crdata_vs_sig_uncompressed_vAdjAmp"]
    big_main = [p for p in big if p not in all_files(bigroots[0], {".pdf"})]
    littleroot = PLOTS / "1d_risr_ptisr_crdata_vs_sig_compressed_vAdjAmp"
    little_main = [p for p in little if p not in all_files(littleroot, {".pdf"})]
    body += plot_group("BigGuy · uncompressed distributions", "M_S/R_S control-to-signal comparisons and any discovered vAdjAmp main.py plots.", [p for p in big if p not in big_main] + big_main, page, bigroots[0])
    body += plot_group("LittleGuy · compressed distributions", "pT_ISR/R_ISR control-to-signal comparisons and any discovered vAdjAmp main.py plots.", [p for p in little if p not in little_main] + little_main, page, littleroot)
    body += plot_group("Other shared vAdjAmp distributions", "Plots with vAdjAmp provenance that do not identify a single analysis model in their path.", other, page)
    body += '<div class="callout">The gallery refreshes from files currently on disk. Run <code>python3 build_results_report.py</code> after the active <code>main.py --plots all</code> jobs finish to add their new output files.</div></section>'
    (REPORT / "event_distributions.html").write_text(page_shell("Event distributions", "Selected-event plots for BigGuy and LittleGuy, grouped by analysis family.", page, body), encoding="utf-8")

    page = REPORT / "background_fits.html"
    body = '<section class="panel"><p class="intro">These products use full-region simultaneous FitDiagnostics outputs. Prefit and postfit views show the fitted channel descriptions and model changes under the combined constraints; they are not held-out predictions.</p>'
    for model in ("BigGuy", "LittleGuy"):
        root = PLOTS / f"plots/fit_plots_vAdjAmp/FullRegions/{model}"
        files = all_files(root, {".pdf"})
        body += plot_group(f"{model} · FullRegions", "All locally available prefit, postfit, channel-pair, and combined views for the representative gogoGZ_2300_1300_1000_10 point.", files, page, root)
    body += '</section>'
    (REPORT / "background_fits.html").write_text(page_shell("Background fits", "Full-region fit plots, separated by analysis model.", page, body), encoding="utf-8")

    page = REPORT / "expected_limits.html"
    maps = all_files(COMBINE / "limits", {".pdf"})
    limit_json = sorted((COMBINE / "limits").glob("*vAdjAmp_AllYears*gogoGZ_limits.json"))
    body = '<section class="panel"><p class="intro">Mass-plane maps show the median expected 95% CL upper limit on signal strength for the discrete mass grid. These maps summarize expected sensitivity at their chosen lifetime and BR point; the cτ curves are a separate family.</p>'
    body += plot_group("Current mass-plane maps", "The two present maps are labeled for cτ = 10 and 50 cm. Confirm model provenance from their input JSONs before thesis use.", maps, page, COMBINE / "limits")
    body += f'<section class="group"><h3>Collected limit summaries <span class="count">{len(limit_json)} JSON files</span></h3><p class="muted">Machine-readable per-point limit values used by the map plotting workflow.</p>{downloadable_files(limit_json, page)}</section>'
    body += '<div class="callout">The current map filenames mix BigGuy and LittleGuy labels. This page preserves the files but does not infer their model assignment from filenames alone.</div></section>'
    (REPORT / "expected_limits.html").write_text(page_shell("Expected limits", "Mass-plane sensitivity maps and their supporting limit summaries.", page, body), encoding="utf-8")

    page = REPORT / "validation_closure.html"
    body = '<section class="panel"><p class="intro">Closure tests ask whether the data-driven background strategy predicts selections outside its fit constraints. Count-based CR/VR shape comparisons are distinct from masked-fit yield predictions: in the latter, target bins are excluded from the fit and compared with the resulting prediction.</p>'
    closure_roots = [PLOTS / "tf_closure_vAdjAmp", PLOTS / "tf_closure_vAdjAmp_shape_transfer", PLOTS / "tf_closure_vAdjAmp_delayed_photon_abcd"]
    explanations = {
        "tf_closure_vAdjAmp": "Baseline direct CR/VR shapes, transfer ratios, cross-category summaries, and counted yields.",
        "tf_closure_vAdjAmp_shape_transfer": "Focused shape-transfer output with anchor-normalized κ_i, shared-anchor covariance, and held-out validation yields.",
        "tf_closure_vAdjAmp_delayed_photon_abcd": "Focused delayed-photon ABCD closure; target data are compared with the summed beam-halo and prompt prediction components.",
    }
    for root in closure_roots:
        for model_dir, model in (("uncompressed", "BigGuy"), ("compressed", "LittleGuy")):
            files = all_files(root / model_dir, {".pdf"})
            body += plot_group(f"{root.name} · {model}", explanations[root.name], files, page, root / model_dir)
    support = [p for root in closure_roots for p in (root / "tf_closure_counts.json",) if p.is_file()]
    body += f'<section class="group"><h3>Count and covariance inputs</h3><p class="muted">These JSON files preserve counts and shared-anchor covariance used by the closure products.</p>{downloadable_files(support, page)}</section></section>'
    (REPORT / "validation_closure.html").write_text(page_shell("Validation and closure", "Direct shape-transfer checks and masked validation predictions.", page, body), encoding="utf-8")

    page = REPORT / "fit_quality.html"
    body = '<section class="panel"><p class="intro">Expected significance is a sensitivity summary. The saturated goodness-of-fit statistic is compared with a toy distribution to assess compatibility of the observed fit with the tested model. The sparse-bin audit is a review aid; it does not remove bins.</p>'
    for model, dirname in (("BigGuy", "datacards_BigGuy_NonCompressed_FullRegions_vAdjAmp_AllYears"), ("LittleGuy", "datacards_LittleGuy_Compressed_FullRegions_vAdjAmp_AllYears")):
        root = COMBINE / dirname
        files = sorted(root.rglob("gof_saturated.pdf")) if root.exists() else []
        body += plot_group(f"{model} · per-point saturated GOF", "One toy-distribution plot per signal point.", files, page, root)
        summaries = [root / "significance_gof_summary.csv", root / "significance_gof_summary.json"]
        body += f'<section class="group"><h3>{model} · significance/GOF summary files</h3>{downloadable_files([p for p in summaries if p.is_file()], page)}</section>'
    body += '</section>'
    (REPORT / "fit_quality.html").write_text(page_shell("Significance and fit quality", "Per-point signal sensitivity, GOF distributions, and sparse-bin review.", page, body), encoding="utf-8")

    page = REPORT / "ctau_limits.html"
    root = COMBINE / "ctau_scan_vAdjAmp_AllYears_Z50G50"
    plots = root / "plots_by_model"
    body = '<section class="panel"><p class="intro">Each curve shows expected limits and Combine’s observed quantile versus cτ for one mass point. The expected median is the 50th percentile of the background-only limit distribution; the ±1σ and ±2σ bands are its central quantiles. By default, AsymptoticLimits first fits nuisance parameters to the card observations when constructing its background-only Asimov data, so the expected median is post-fit. The scan tests cτ = 1, 5, 10, 20, 30, 40, 50, 100, 150, and 300 cm. Reliability decisions determine which points enter the curves; excluded points appear as gaps, with no interpolation between target lifetimes.</p><div class="callout">The FullRegions fit configs use <code>asimov: True</code> with <code>datadriven: True</code>: observed data constrain the control regions, while the designated signal-region target observations are Asimov background predictions. The observed quantile uses those card observations. The observed-versus-expected difference can reflect the control-data pattern and fitted constraints; it is <strong>not an unblinded signal-region result</strong>.</div>'
    for model in ("BigGuy", "LittleGuy"):
        files = sorted(p for p in plots.glob(f"{model}_*.pdf")) if plots.exists() else []
        body += plot_group(f"{model} · limit-versus-cτ curves", "One reliability-filtered Brazil curve per mass point.", files, page, plots)
    body += f'<section class="group"><h3>Readable scan-data summary</h3>{ctau_json_summary(root / "analysis_results.json", root / "reliability_decisions.json", page)}</section>'
    supporting = [root / name for name in ("analysis_results.json", "reliability_decisions.json", "reliability_decisions.csv", "scan_manifest.json")]
    body += f'<section class="group"><h3>Additional scan provenance</h3>{downloadable_files([p for p in supporting if p.is_file() and p.name != "analysis_results.json" and p.name != "reliability_decisions.json"], page)}</section></section>'
    (REPORT / "ctau_limits.html").write_text(page_shell("Lifetime-dependent limits", "Reliability-aware expected and observed limit curves versus cτ.", page, body), encoding="utf-8")

    page = REPORT / "result_tables.html"
    base_csv = COMBINE / "results_private/results.csv"
    audit_csv = COMBINE / "sparse_bin_audit/sparse_bin_audit.csv"
    body = '<section class="panel"><p class="intro">These tables collect per-point expected limits, significance and GOF summaries, plus a bin-level audit of rates, predictions, and sparse support. Expand a table to inspect all rows or open its CSV/JSON source.</p>'
    base_json = COMBINE / "results_private/analysis_results.json"
    audit_json = COMBINE / "sparse_bin_audit/sparse_bin_audit.json"
    body += f'<section class="group"><h3>Base full-region and validation results</h3><p class="muted">Normalized export and CSV table from llpresults_local.py.</p>{analysis_json_summary(base_json, page)}{csv_details(base_csv, page, "Detailed base results table")}</section>'
    body += f'<section class="group"><h3>Sparse-bin audit</h3><p class="muted">Flags zero/negative rates, available prefit/postfit predictions, low-statistics MC support, and low-count controls.</p>{audit_json_summary(audit_json, page)}{csv_details(audit_csv, page, "Detailed sparse-bin audit table")}</section>'
    body += '<section class="group"><h3>cτ scan inputs and decisions</h3><p class="muted">The cτ scan output and reliability files are documented on the <a href="ctau_limits.html">lifetime-dependent limits page</a>.</p></section></section>'
    (REPORT / "result_tables.html").write_text(page_shell("Result tables and audit", "Normalized result tables and bin-level diagnostic records.", page, body), encoding="utf-8")


def main() -> None:
    write_family_pages()
    write_index()
    print(f"Wrote overview: {INDEX}")
    print(f"Wrote {len(PAGES)} family pages under {REPORT}")


if __name__ == "__main__":
    main()
