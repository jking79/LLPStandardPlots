# WPTS 2.25 plotting and masked fits

The new `config/*_latecut2p25.yaml` files are separate from all existing plotting YAMLs. Their outputs also end in `_latecut2p25`. They expect sibling `LLPCombine` and `LLPStandardPlots` checkouts on LPC or locally; no Mac absolute path is stored in these configs.

## Selections and inputs

- Data and SMS signal: adjAmp skims, with timing-dependent event flags and prompt/nonprompt photon counts replaced by entry-aligned **2.25** sidecars. Raw photon time values remain unchanged. The early boundary stays **-2.5**; this is not an absolute-time cut of 2.25.
- BigGuy mixed SV + delayed photon: hadronic significance boundary **450**, preserving the skim's ID and leptonic veto. Both Ch13/Ch14 normalization anchors have **Ms >= 1600**, **0.15 <= Rs < 0.3**; the high-Rs source template and SR stay **Ms >= 2000**, **Rs >= 0.3**. The new 1D mixed CR-vs-signal plot uses the exact union of the two source bins and the high-Rs SR, and displays the widened anchor range. The other 1D pairs retain their N-minus-one convention.
- LittleGuy MixDel: hadronic significance boundary **400**, leptonic boundary **500**, with the production IDs/mass requirements and **PtISR > 300**. Other categories keep their existing thresholds. The 1D PtISR/RISR comparison retains its N-minus-one convention, with the correct per-channel PtISR threshold.
- Two-dimensional plane plots deliberately show the full kinematic plane, with updated object selections. Grid overlays read the current master analysis YAML. These plane distributions are not final fit-bin yields.
- Validation closure uses the **current master validation YAMLs verbatim**, including the mixed validation vetoes at 450/400 and the widened BigGuy anchors. It loads the newly tagged masked and simultaneous fit results. Existing mask definitions and channel names still apply.
- Data/MC configs remain auxiliary control-distribution plots. Their SV controls now use the skim's low-side selection flags (including its high-side veto), instead of accepting an event simply because one SV is below threshold. Their inclusive prompt control keeps its existing isolation definition, with the new timing boundary.
- Background MC stays in its separate **v54** directory. `late_time.background: recompute` explicitly recalculates timing flags from its photon arrays using `LLPCombine/macro/late_time_sidecar.py`, the same algorithm used to produce the data/SMS sidecars. Missing inputs fail the run. To use precomputed MC sidecars instead, add `background_manifest: /path/to/mc/sidecar_manifest.json` within `late_time`; the manifest must specify 2.25.

Every sidecar must have the source's full entry count and matching `source_entry` indices, including zero-entry sources. A downloaded manifest can retain its original LPC paths: the reader also checks for the named sidecar beside the manifest. It does not match source skims by basename or rewrite the manifest. Missing/misaligned sidecars, wrong thresholds, and failed remote reads stop processing. EOS reads use native XRootD; no FUSE fallback or fsspec-xrootd is used.

## Standard plots on LPC

Run from `LLPStandardPlots`, after creating all 2.25 sidecars in the sibling `LLPCombine/late_time_sidecars_cut2p25/` directory. The plotting YAML supplies the manifest, reclassifier path and cut; no extra sidecar CLI argument is needed.

```bash
python3 main.py --input-config config/datamc_sv_promptpho_uncompressed_vAdjAmp_latecut2p25.yaml --workers 8 --plots all
```

```bash
python3 main.py --input-config config/datamc_sv_promptpho_compressed_vAdjAmp_latecut2p25.yaml --workers 8 --plots all
```

The other standard plotting families each have a matching `_latecut2p25.yaml` version. Run `main.py` with the 1D/2D YAMLs, or use the grid entry point for the grid YAMLs:

```bash
python3 main.py --input-config config/1d_ms_rs_crdata_vs_sig_uncompressed_vAdjAmp_latecut2p25.yaml --workers 8
```

```bash
python3 main.py --input-config config/1d_risr_ptisr_crdata_vs_sig_compressed_vAdjAmp_latecut2p25.yaml --workers 8
```

```bash
python3 grid_plots.py --input-config config/2d_dataCR_grid_uncompressed_vAdjAmp_latecut2p25.yaml --workers 8
```

```bash
python3 grid_plots.py --input-config config/2d_dataCR_grid_compressed_vAdjAmp_latecut2p25.yaml --workers 8
```

The remaining configs cover SV-only RISR, MET, timing and signal-only planes. Full SR data stay blinded. Do not add `--unblind`.

## Corrected validation-data production

The master Validation YAMLs now explicitly set `analysis.data_blinding: validation`. Python BFI counts real data for all 20 BigGuy and 12 LittleGuy validation targets. Each target must require a positive validation selection flag on every accepting path; a required full-SR flag is rejected. The mixed validation selections retain the vetoes on the new full-region high-SV side. FullRegions SR data remain blinded. **Do not use `--unblind`.**

BFI writes hashes and the data policy under `blinding_metadata/` beside the output JSONs. The validation workflow checks this provenance before BF, including with `--from-bfi`. Existing validation JSONs without it must be regenerated. Copy the whole BFI output directory, including `blinding_metadata/`, when transferring results. Cached actual event counts remain usable; the formerly blinded targets are newly counted.

After updating on LPC, run from `LLPCombine`:

```bash
python3 runLLPWorkflow.py -ValidateComboAdjAmp --sidecar-manifest late_time_sidecars_cut2p25/sidecar_manifest.json --threads 8 --batch 8 --bfi-only --force
```

This rebuilds both validation JSONs and their provenance. Then build the validation cards and simultaneous FitDiagnostics:

```bash
python3 runLLPWorkflow.py -ValidateComboAdjAmp --sidecar-manifest late_time_sidecars_cut2p25/sidecar_manifest.json --from-bfi --force
```

`--force` replaces the existing validation products: BF recreates the signal-point card directories, removing their previous ROOT outputs. Afterward rerun all desired validation masks below, rerun `runValidationGOF.py` for both models, and redraw the validation fit and closure plots. FullRegions products do not need regeneration for this fix. The direct closure counts can be reused if their timing provenance and selections still match.

The v54 `-ValidateCombo` workflow likewise uses Python BFI/BF with `src/SampleTool_v54.cpp`. The legacy C++ BFI executables retain their old name-based blinding and should not be used for the corrected validation production.

## Masked fits on LPC

Run from `LLPCombine` **after** the new Validation card/FitDiagnostics production. No new mask manifest is needed: masks select channel names, which did not change. The input directory selects the 2.25 production.

```bash
python3 runMaskedFitDiagnostics.py datacards_BigGuy_NonCompressed_Validation_vAdjAmp_AllYears_latecut2p25 --model BigGuy --mask all_validation
```

```bash
python3 runMaskedFitDiagnostics.py datacards_LittleGuy_Compressed_Validation_vAdjAmp_AllYears_latecut2p25 --model LittleGuy --mask all_validation
```

For the optional focused fits, repeat each command with `--mask shape_transfer` or `--mask delayed_photon_abcd`. Existing untagged card directories and their fit results are not used or overwritten.

## Closure plots and counts

Run from `LLPStandardPlots` after both new masked fits and the simultaneous `fitDiagnostics_yield.root` files exist:

```bash
python3 tf_closure.py --config config/tf_closure_vAdjAmp_latecut2p25.yaml --workers 8
```

This produces direct CR/VR shape closure, kappa/covariance summaries, held-out validation yields and delayed-photon ABCD plots under `tf_closure_vAdjAmp_latecut2p25/`. It also writes `tf_closure_counts.json`. This first run must recount with the new sidecars and selections; **do not reuse old 2.0/2.5 counts**.

After producing the focused masked ROOT files, reuse those same new counts for the focused figures:

```bash
python3 tf_closure.py --config config/tf_closure_vAdjAmp_shape_transfer_latecut2p25.yaml --counts tf_closure_vAdjAmp_latecut2p25/tf_closure_counts.json
```

```bash
python3 tf_closure.py --config config/tf_closure_vAdjAmp_delayed_photon_abcd_latecut2p25.yaml --counts tf_closure_vAdjAmp_latecut2p25/tf_closure_counts.json
```

The new reader requires matching timing provenance and cut strings. Focused masks may reuse the same counts because masking changes the fit, not the data selections. These checks apply only to configs with `late_time`; legacy restyling behavior is preserved.

## Fit-yield plots and result collection

`fit_plots.py` reads FitDiagnostics, not skims; it does **not** need sidecars. Choose the tagged ROOT input and a separate output prefix. For example, from `LLPStandardPlots`:

```bash
python3 fit_plots.py --fit-result ../LLPCombine/datacards_BigGuy_NonCompressed_FullRegions_vAdjAmp_AllYears_latecut2p25/gogoGZ_2300_1300_1000_10/fitDiagnostics_yield.root --fit-config ../LLPCombine/config_master/adjamp/BigGuy_NonCompressed_FullRegions_FitConfig.yaml --output plots/fit_plots_vAdjAmp_latecut2p25/FullRegions/BigGuy/gogoGZ_2300_1300_1000_10 --years all --data-label "Data (CR) / Asimov (SR)" --label-scheme noncompressed-final --sr-color --format pdf
```

```bash
python3 fit_plots.py --fit-result ../LLPCombine/datacards_LittleGuy_Compressed_FullRegions_vAdjAmp_AllYears_latecut2p25/gogoGZ_2300_1300_1000_10/fitDiagnostics_yield.root --fit-config ../LLPCombine/config_master/adjamp/LittleGuy_Compressed_FullRegions_FitConfig.yaml --output plots/fit_plots_vAdjAmp_latecut2p25/FullRegions/LittleGuy/gogoGZ_2300_1300_1000_10 --years all --data-label "Data (CR) / Asimov (SR)" --label-scheme compressed-final --sr-color --format pdf
```

For Validation, substitute `Validation` in both paths and use `--data-label "Data (validation)"`. Keep FullRegions and Validation in separate output directories.

`LLPCombine/config/llpresults_local_latecut2p25.yaml` collects the new four card sets, FullRegions limits, representative simultaneous fit files and `json_latecut2p25` BFI JSONs. Run this only after those products exist, from `LLPCombine`:

```bash
python3 macro/llpresults_local.py export config/llpresults_local_latecut2p25.yaml -o results_private/latecut2p25/analysis_results.json
```

Optional new significance and model-level Validation GoF summary paths are documented in comments in that manifest; enable them after producing the corresponding **new** results. Do not attach old GoF summaries or the old c-tau scan to this new baseline.

## Regenerate background-only Validation GoF after rebuilding cards

From `LLPCombine`, with Combine available:

```bash
python3 runValidationGOF.py datacards_BigGuy_NonCompressed_Validation_vAdjAmp_AllYears_latecut2p25 --model BigGuy --force
```

```bash
python3 runValidationGOF.py datacards_LittleGuy_Compressed_Validation_vAdjAmp_AllYears_latecut2p25 --model LittleGuy --force
```

These retain the existing default of 1000 toys per model; `--n-toys` overrides that number. Existing GoF summaries must be replaced before collecting the corrected validation results.

## Confirmed empty data input

The adjAmp Run2016B-ver1 skim has zero kuSkimTree entries and is excluded from the active SampleTool, generated skim list, and plotting input discovery. The active production therefore uses 62 data files plus 31 signal files (93 total). Keep existing sidecars and manifests: extra records for this unused zero-entry source are harmless and do not need regeneration. This exclusion does not establish the cause of any stall on nonempty inputs.

## Shared loading for standard plot families

Run the 1D, 2D and grid families together from `LLPStandardPlots` on LPC:

```bash
python3 runStandardPlots.py --plots all --workers 8
```

This selects the eleven standard YAMLs listed above, including the additional 1D
distributions and signal-only 2D planes. BigGuy runs first, then LittleGuy. For each
analysis, the driver plans the union of the requested selections and reads each
input file once per compatible input category and normalization. It retains the
extracted arrays in memory and renders each YAML's usual PDF directory and ROOT
file. The two analyses have different extraction baselines and use separate read
passes. Memory is released between analyses. No persistent cache is written.

Select fewer families or one search to reduce processing and memory usage:

```bash
python3 runStandardPlots.py --models BigGuy --plots 1d grid --workers 8
```

```bash
python3 runStandardPlots.py --models LittleGuy --plots 2d --workers 8
```

The auxiliary Data/MC configs are optional and can join the shared load:

```bash
python3 runStandardPlots.py --plots all datamc --workers 8
```

List selected configurations without opening EOS files:

```bash
python3 runStandardPlots.py --plots all --dry-run
```

The driver currently targets the adjAmp WPTS 2.25 configs. It uses their sidecar
settings, normalization, per-region thresholds and blinding through `main.py`.
Only the data controls requested by its existing blinding planner are cached.
The spawn multiprocessing setting and native XRootD reader remain in use. A
read failure stops the run. Repeating a family replaces its existing plot outputs,
just as its individual command does. Selected arrays require more RAM than one
YAML run; `--workers` controls file loading concurrency. A new invocation performs
a new load. The individual `main.py` and `grid_plots.py` commands remain available.
