# Masked ABCD profile intervals

The sparse delayed-photon ratios have unstable Gaussian-resampling RMS errors.
`tf_closure.py` can instead read asymmetric profile-likelihood intervals for the
total background, including the prompt-tail and BH components. The target data
are shown only as observed validation counts, and were excluded from the
profile likelihood. Observed Poisson error bars and the simultaneous-fit marker
retain their original meaning.

## Produce the interval JSONs in LLPCombine

The primary `runMaskedFitDiagnostics.py` runner has an optional profile step.
For existing latecut2p25 cards:

```bash
python3 runMaskedFitDiagnostics.py datacards_BigGuy_NonCompressed_Validation_vAdjAmp_AllYears_latecut2p25/gogoGZ_2300_1300_1000_10 --model BigGuy --mask all_validation --profile-abcd-only
python3 runMaskedFitDiagnostics.py datacards_LittleGuy_Compressed_Validation_vAdjAmp_AllYears_latecut2p25/gogoGZ_2300_1300_1000_10 --model LittleGuy --mask all_validation --profile-abcd-only
```

These use the current card's masked likelihood after verifying that the threea
Poisson controls and BH nuisance terms factorize from the retained fit. They
profile positive rates directly; no Gaussian covariance draws or new priors are
used. Unsupported shared controls, extra background/nuisance couplings, or
control maxima at artificial boundaries fail explicitly. Target observations
never enter the calculation. This factorized calculation can run locally on
copied cards, without reading skims or running Combine; standard masked fits
still require LPC. The default is the one-parameter asymptotic profile cutoff
`DeltaNLL=0.5` (68.27%), not a claim of exact sparse-count coverage.

The files are `abcd_profile_intervals_all_validation.json` and `.csv` beside
the representative card. Copy these with the matching cards and masked ROOT
files. For the focused mask, run the same commands with
`--mask delayed_photon_abcd`; the output names use that mask. `--profile-abcd`
adds interval production to a normal masked-fit run; `--profile-abcd-only`
preserves the existing fits and workspaces. Whole card sets default to the
representative point `gogoGZ_2300_1300_1000_10`, selected with `--profile-point`.

## Plot in LLPStandardPlots

Separate opt-in configurations preserve the existing plots:

```bash
python3 tf_closure.py --config config/tf_closure_vAdjAmp_latecut2p25_profile.yaml --counts tf_closure_vAdjAmp_latecut2p25/tf_closure_counts.json
python3 tf_closure.py --config config/tf_closure_vAdjAmp_delayed_photon_abcd_latecut2p25_profile.yaml --counts tf_closure_vAdjAmp_latecut2p25/tf_closure_counts.json
```

Generate the corresponding JSONs first. The new configs read per-leg
`abcd_profile_intervals` paths and write to separate `*_profile` directories.
Both legs use asymmetric intervals for all ABCD targets, making the uncertainty
construction consistent across the figure. `--profile-channels` in the producer
and optional `abcd_profile_channels: [channel, ...]` in the plotting leg can
restrict the update to explicitly selected targets. Missing requested intervals
are errors, not silent fallbacks to the unstable RMS values.

The reader checks schema, successful endpoint crossings, the mask, absence of
target data in the likelihood, matching card SHA256, interval ordering, and
agreement of the interval maximum with the masked ROOT prediction. Both the
yield panel and the prediction band normalized to unity use distinct lower and
upper errors. The legend and text table identify the profile construction.

Existing YAMLs without the optional field retain the covariance-error display.
The shape-transfer held-out plots and direct-count kappa tests are unaffected;
the profile step adds no source-template counting uncertainty to their model.

## Verified BigGuy robust-Hesse input

The all-validation profile config now reads BigGuy's verified
`band_stability_all_validation/toys_10000/seed_12345/fitDiagnostics_masked_all_validation_bands_t10000_s12345.root`.
This run used strategy 2, tolerance 0.01 and robust Hesse. Its card/workspace
hashes match the current representative point. The 16 non-ABCD held-out bands
use this result's covariance-derived errors; the four ABCD bands continue to
use `abcd_profile_intervals_all_validation.json`.

Because this diagnostic ROOT file lives below the point directory, the leg
sets `masked_fit_datacard` explicitly. The reader still checks its SHA256 against
the profile JSON. Without that field, the existing adjacent-card lookup is
retained. All paths are repository-relative and work on LPC and locally.
The LittleGuy and focused ABCD fit paths are unchanged.
