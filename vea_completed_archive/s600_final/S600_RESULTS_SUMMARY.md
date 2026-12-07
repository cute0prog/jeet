# VEA final S600 results (2026-12-07)

Completed S600 sample-expansion sensitivity, using the previously fixed nested sample. This is not a second independent data set or a new independent temporal holdout.

- 8 models, 3 seeds, Spectral K5; 354 actual fits and 30 structural Global fallbacks (384 logical states).
- Common S300/S600 evaluation: 300 profiles, 85 daily origins, 612,000 target-hours per output and seed.
- S600 all-profile evaluation: 600 profiles, 1,223,976 target-hours. Unit: kW (hourly mean power).
- TSMixer's S600 600/600 Global fallback is structural equality, not successful local adaptation.
- Equal site weighting after within-site averaging of seed-specific metrics; no new inference is claimed.

## L2-SP: S600 full-support mean MAE and downside

| Model | Global MAE | Raw MAE | Fixed MAE | Hierarchical MAE | Raw negative sites | Fixed negative sites | H negative sites |
|---|---:|---:|---:|---:|---:|---:|---:|
| dlinear | 87.948423 | 83.200451 | 83.320335 | 85.660818 | 181 | 24 | 13 |
| nlinear | 87.965242 | 82.290829 | 83.002195 | 85.521703 | 115 | 28 | 11 |
| tide | 74.810699 | 72.061027 | 71.873680 | 73.223882 | 81 | 21 | 7 |
| tsmixer | 86.496594 | 86.496594 | 86.496594 | 86.496594 | 0 | 0 | 0 |
| itransformer | 71.904712 | 66.820082 | 66.692353 | 68.661564 | 102 | 58 | 22 |
| patchtst | 95.638313 | 86.361686 | 86.364976 | 90.962209 | 11 | 7 | 3 |
| nbeats | 83.035025 | 73.790655 | 73.690844 | 78.427030 | 10 | 8 | 0 |
| nhits | 78.206420 | 72.759817 | 72.682225 | 75.218219 | 20 | 11 | 3 |

## L2-SP Hierarchical: matched 300 profiles and 85 origins

| Model | S300 common MAE | S600 common MAE | S600 minus S300 (kW) | S300 macro reduction vs own Global (%) | S600 macro reduction vs own Global (%) |
|---|---:|---:|---:|---:|---:|
| dlinear | 91.613239 | 91.310173 | -0.303066 | 0.940076 | 1.672623 |
| nlinear | 91.488996 | 91.192666 | -0.296330 | 1.173037 | 1.914396 |
| tide | 79.227114 | 77.799150 | -1.427964 | 0.975178 | 1.552559 |
| tsmixer | 90.416099 | 91.401810 | +0.985711 | 0.344641 | 0.000000 |
| itransformer | 71.644768 | 72.373092 | +0.728324 | 2.550194 | 4.429065 |
| patchtst | 91.648954 | 97.567833 | +5.918879 | 2.860565 | 4.342163 |
| nbeats | 77.688597 | 83.542160 | +5.853563 | 1.915107 | 5.140102 |
| nhits | 76.542254 | 79.945282 | +3.403028 | 1.229332 | 3.424336 |

For the seven compatible backbones both transfer paths retain the accuracy–risk trade-off. Full-period severe negative transfer under hierarchical shrinkage is zero, but 18 method/site/month cases (three distinct profiles) remain in S600. No no-harm guarantee or causal sample-size claim is made.

Source: `s600_plan/comparison/attempts/ATTEMPT_20261207T062754Z_8dab8a14/MAIN_COMPARISON_320_ROWS.csv` and the validated final evidence manifest. Rounded values are for display only; the archived CSV retains the exact bytes. The archive does not rerun training or recompute errors from forecast tensors.
