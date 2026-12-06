# VEA RESERVED figure captions and provenance

## Figure 1. Accuracy and risk across the eight L2-SP backbones

Frozen S300 / Spectral K5, October–December 2016, seeds 42/123/777. Panel A gives 100 × (Global macro MAE − method macro MAE) / Global macro MAE. The macro MAE is the equal-site mean after averaging the three per-seed MAEs within each of 300 sites. This ratio of macro MAEs must not be described as mean site-level percentage gain. Panel B shows the percentage of sites whose three-seed mean MAE is higher than their same-model Global mean MAE. Raw, Fixed, and Hierarchical use the existing frozen fits and DEV-calibrated coefficients. All eight backbones are shown in the frozen contract order. These are descriptive results; no confidence intervals or significance tests are implied.

Source: `RESERVED_SUMMARY.json/main_summary` rows `cluster=ALL`, `month=ALL`, methods `global`, `l2sp_raw`, `l2sp_fixed`, `l2sp_hierarchical`. Fields: `mae`, `negative_transfer_rate`, `severe_negative_transfer_rate`, `finite_gain_sites`, `n_fallback_sites`. Exact plotted data are in `FIG01_data.csv`.

## Figure 2. Monthly risk after hierarchical L2-SP shrinkage

All eight frozen backbones, all three RESERVED months, and all 300 sites are shown. Cell text gives rate and numerator/denominator. Monthly gain is 100 × (same-site Global MAE − method MAE) / Global MAE after exact same-site three-seed metric averaging, evaluated within the indicated month. Negative transfer has gain < 0%; severe negative transfer has gain ≤ −5%. The two heatmaps use independent color scales. The full-quarter result of zero severe-loss sites for all eight hierarchical backbones does not mean each month has zero severe loss. TSMixer has one severe case in November (1/300 overall; 1/22 among actual local-transfer sites). N-HiTS has 79/300 negative-transfer sites in December (26.33%). Quarterly and monthly summaries are not interchangeable.

Source: `metrics/RESERVED_summaries.csv` rows `method=l2sp_hierarchical`, `cluster=ALL`, `month=2016-10/2016-11/2016-12`. Fields: `negative_transfer_rate`, `severe_negative_transfer_rate`, `finite_gain_sites`, `n_fallback_sites`, `worst_site_gain_pct`. Exact plotted data are in `FIG02_data.csv`.

## Shared interpretation limits

- Three seeds repeat the same 300 sites; they do not provide 900 independent sites.
- These are per-seed metric averages, not forecast-ensemble metrics.
- TSMixer includes 278/300 structural Global-fallback sites and 22 actual local-transfer sites. Zero-gain fallback sites are not evidence of successful local adaptation.
- Figures illustrate one frozen VEA S300 / Spectral K5 case study. They do not establish a no-harm guarantee or whole-population unbiased performance.
- Figures are generated from supplied derived summaries. Raw forecast tensors and the omitted per-seed `RESERVED_site_metrics.csv.gz` are not required to draw them, and their arithmetic provenance is being independently audited by the parent task.

Input ZIP: `VEA_FORECAST_MAIN_20261205T045711Z_59a4e73f_EVIDENCE(3).zip`
Input ZIP SHA-256: `b3b922cbec3b0c55ae5864403870190e9ec64d8ecbf7d7c98afe42a581203fe2`
Experiment signature: `a9aa28b88f0aba3898edb42ac71852600ddb5dc6222cd8a027f7d144b6d03a0c`
