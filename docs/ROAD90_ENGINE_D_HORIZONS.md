# Engine D: supported horizons for the remaining architectures

Date: 2026-12-12. Development only. Shape checks only: NO accuracy, calibration or profit claims.
Method: local CPU, weights from the local Hugging Face cache (HF_HUB_OFFLINE=1, no downloads), synthetic random-walk context of 600 points.

| Model | Native trained horizon | Shape at 64 steps | Shape at 180 steps | Notes |
|---|---|---|---|---|
| amazon/chronos-bolt-tiny | 64 (config prediction_length) | ok (64) | ok (180), **beyond native** | Engine D currently uses this at HORIZON_S=180: an extrapolation, not validated |
| amazon/chronos-bolt-small | 64 | ok (64) | ok (180), **beyond native** | same as tiny |
| amazon/chronos-2 | 1024 (64 output patches x 16) | ok (64) | ok (180) | 180 is within native; ok at 1024, 1100 also returned |
| NX-AI/TiRex | not read: no config.json in cache (model.ckpt only) | NOT RUN | NOT RUN | `tirex` package NOT installed in the venv |
| google/timesfm-2.5-200m-pytorch | point horizon 128 (config horizon_length), quantile horizon 1024 | NOT RUN | NOT RUN | `timesfm` package NOT installed in the venv |

## Findings
1. The "at most 64 steps" limit applies to the Chronos-Bolt models only. Chronos-2 has a native ceiling of 1024 steps.
2. Engine D (Chronos-Bolt tiny) at 180 s runs without error but is outside its trained length. Its outputs at 180 s
   must not be treated as validated until a horizon study on recorded data is registered. No change made to Engine D.
3. TiRex and TimesFM 2.5 weights are cached, but their Python packages are not installed, so they cannot be run here.
   Installing them changes the dev venv and needs the owner's approval.
