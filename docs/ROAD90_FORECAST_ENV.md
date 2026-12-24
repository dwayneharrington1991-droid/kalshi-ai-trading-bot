# Isolated forecasting environment (TiRex and TimesFM 2.5)

Location: ~/.kalshi-research/venv-forecast (outside the repository and outside the dev venv).
Lock: ~/.kalshi-research/venv-forecast.lock.txt (pip freeze). Pinned: tirex-ts==1.4.2, timesfm==3.0.2, torch==2.15.0.
Rollback: delete the environment folder; the dev venv is unchanged.

Smoke results (synthetic 600-point random walk, CPU, offline from the local Hugging Face cache, HF_HUB_OFFLINE=1):
- TiRex (NX-AI/TiRex, load_model): loaded in 1.1 s; 16 and 64 steps verified shapes. Adapter horizon limit 64.
- TimesFM 2.5 (google/timesfm-2.5-200m-pytorch, compile with ForecastConfig): 16, 64 and 128 steps verified. Native 128.
- Adapter run (scripts/research_road90_tirex_timesfm_adapter.py): tirex 64 steps, timesfm 128 steps, no abstention.

These are shape and mechanics checks only. They make no accuracy, calibration or profitability claim.
