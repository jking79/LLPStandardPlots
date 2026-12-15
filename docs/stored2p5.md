# Stored WPTS comparison

The data and signal AdjAmp skims were produced with WPTS 2.5. The `stored2p5`
configs read the skim's stored flags directly. They do not apply a timing
sidecar or require a timing audit.

From LLPStandardPlots, after copying the matching cards and fit outputs to
the sibling LLPCombine checkout, make the simultaneous FullRegions plots with
the existing fit plotter and distinct output prefixes.

```bash
python3 fit_plots.py --fit-result ../LLPCombine/datacards_BigGuy_NonCompressed_FullRegions_vAdjAmp_AllYears_stored2p5/gogoGZ_2300_1300_1000_10/fitDiagnostics_yield.root --fit-config ../LLPCombine/config_master/adjamp/BigGuy_NonCompressed_FullRegions_FitConfig.yaml --output plots/fit_plots_stored2p5/FullRegions/BigGuy/fit --years all --data-label "Data (CR) / Asimov (SR)" --label-scheme noncompressed-final --sr-color --format pdf
python3 fit_plots.py --fit-result ../LLPCombine/datacards_LittleGuy_Compressed_FullRegions_vAdjAmp_AllYears_stored2p5/gogoGZ_2300_1300_1000_10/fitDiagnostics_yield.root --fit-config ../LLPCombine/config_master/adjamp/LittleGuy_Compressed_FullRegions_FitConfig.yaml --output plots/fit_plots_stored2p5/FullRegions/LittleGuy/fit --years all --data-label "Data (CR) / Asimov (SR)" --label-scheme compressed-final --sr-color --format pdf
```

For closure, the baseline config reads stored flags from EOS and writes its own
counts. The focused configs can reuse those counts after the matching masked
fits have been copied. Counts are checked against the selections and timing tag.

```bash
python3 tf_closure.py --config config/tf_closure_vAdjAmp_stored2p5.yaml --workers 8
python3 tf_closure.py --config config/tf_closure_vAdjAmp_shape_transfer_stored2p5.yaml --counts tf_closure_vAdjAmp_stored2p5/tf_closure_counts.json
python3 tf_closure.py --config config/tf_closure_vAdjAmp_delayed_photon_abcd_stored2p5.yaml --counts tf_closure_vAdjAmp_stored2p5/tf_closure_counts.json
```

For asymmetric ABCD bands, use the `_profile.yaml` variants after producing
the matching profile interval JSONs. These configs reference the stored2p5
masked results. No standard 1D, 2D, grid, or Data/MC distribution jobs are
needed for this comparison.
