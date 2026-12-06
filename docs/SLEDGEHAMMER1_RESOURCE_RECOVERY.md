# Sledgehammer resource recovery checkpoint

The work builds on PR #16 after Claude integrated its earlier head. It preserves the authoritative r3 source hash, both BIDSHADOW studies, both existing MASTER proposals, and guarded integration ownership. The new studies and cache audit can be reviewed separately. All runs here were local Linux work. No live Oracle commands, orders, deployment, transfers, or model activation were made.

## Exact r3 comparison at desktop probe scale

The synthetic probe loaded the exact detached r3 checkout `38ae6750a590ac5c7002bb9af42848f1cec0bb69` and called its existing CPU `research_engine_c_executable.compare` and underlying model trainers. Data are synthetic 6,000 fit and 5,000 calibration examples at 100 × 10 × 5, PyTorch 2.15.0+cpu, Python 3.12.14 and NumPy 1.26.4. It used the registered eight epochs and thread settings. Measurements are process RSS from /proc, including Python, framework and data. They do not include other desktop processes or actual feed/NPZ ingestion. Time was measured after each architecture with PyTorch caches still present.

| Phase | Wall seconds | Sampled peak RSS KiB | RSS after model and GC KiB |
|---|---:|---:|---:|
| Fixture generation | 0.82 | 249,500 | 250,016 |
| Feature preparation and price/depth baselines | 3.99 | 552,656 | 556,092 |
| DeepLOB-lite | 20.81 | 912,132 | 694,780 |
| TLOB-lite | 324.27 | 1,487,128 | 813,008 |
| Causal TCN | 7.47 | 1,117,324 | 819,044 |
| LiT-lite | 12.80 | 1,034,440 | 726,164 |
| LOBERT-lite | 156.50 | 1,176,988 | 768,648 |
| Gated GRU | 12.43 | 984,616 | 768,672 |
| Causal attention | 26.68 | 1,015,900 | 768,672 |

Total elapsed 567.89 seconds. Exact OS high-water RSS was 1,514,620 KiB (1.44 GiB). RSS fell sharply after TLOB but stayed well above initial fit + calibration allocation between models. The full comparison completed; no predictive metrics from the synthetic fixture are market evidence. A separate cold-process run of just the pinned DeepLOB completed, but its diagnostic scores differed slightly from the full run. Process isolation therefore preserves source method and allows memory reclamation at exit, while numeric report parity still requires explicit verification before it replaces r3.

For the full-size, eight-epoch DeepLOB comparison on the same synthetic arrays, standalone eager versus streamed peak RSS was 830,768 versus 603,588 KiB (27.3% lower for streamed). Wall time was 31.19 versus 33.55 seconds. Across 5,000 calibration probabilities, maximum absolute delta was 0.15697 and 463 predictions crossed the 0.50 boundary. The streamed trainer is a separate research method. It cannot substitute for the pinned r3 method.

Use this for a new authorized **Linux** synthetic reproduction:

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python scripts/research_engine_c_parity_probe.py --checkout '<clean detached 38ae675 checkout>'
```

For the Windows task, retain the existing 4 GB available-memory gate and a dedicated Torch CPU interpreter. Run the deadline-critical bid and joint freezes first. When the task still records less than 4 GB available, leave Engine C waiting and eventually mark it missed for r3. A complete unchanged run can instead use an authorized off-box worker with its own verified resources and private bundle transfer, before the freeze deadline. No Oracle training or unprovisioned spending. No conclusion about Windows memory limits comes from this Linux probe.

## 8768 memo audit

The previous global key omitted the underlying database, and the per-Journal readiness memo reused flags by ticker alone. The correction binds memos to file identity and schema generation, requires both immutability triggers, and reads official outcomes afresh. Unprotected, in-memory or attached databases use full recomputation. The storage read helper supplies the common SQLite snapshot. The cache size is capped under concurrency, and immutable payload flags are parsed once. Backdated opening counts and scoring use one explicit as-of cutoff. Runtime profile evidence and full live-journal parity still belong to Claude's guarded production review. Validate the guarded 8768 rollout separately before installation.

## MASTER and BIDSHADOW-2

Both proposed MASTER recorder maps match code and scanner constants in their corresponding archived builds, `81635c5` and `a078c34`. Run `research_master_recorder_identity.py --help` against a sanitized installed identities map and copies of the exact three recorder/scanner files from the actual build. The verifier selects exactly one checksum-matching proposal and does not adopt it. No live build was observed here. Both existing proposal bytes remain untouched.

BIDSHADOW-2's hook writes a separate shadow status; its output is not used for decisions. The registered SQLite recorder still runs synchronously from the quote loop and allows up to 30 seconds for a busy connection. This is a possible latency coupling even with the five-error disable guard. Assess busy-lock latency and quote freshness in the guarded soak before activation. A hook change would alter the momentum identity and require another exact MASTER identity check. The frozen recorder code and study were preserved.

## New research work

The joint temporal diagnostic can now join exact market/side/decision identities to independently pinned causal flow, displayed-depth, cross-venue, volatility and derivatives packets. It checks event and receipt chronology and compares candidates on identical complete development markets against quote-only ridge and bid persistence. It has no prospective scoring entry point. Source units and producer codes must be registered before fit; displayed depth does not prove executions, and a checksummed derived feature packet does not independently prove underlying data quality. Genuine packets are still needed.

The loss replay adds a separate sustained-bid decline and depth-imbalance reversal confirmation arm. The unchanged deterioration control and both candidates share prices, sizes, fees, entry schedule and reaction rules. Reports include conservative realized-path drawdown, verified large losses, missed/unknown outcomes and whole-market paired uncertainty. These are simulated one-contract paths. They do not measure exchange-confirmed fills or guarantee positive expectancy.

## Separate cohort proposals

- `joint-temporal-20261218-proposal.json` pins the causal GRU and a five-second manual delay before data access. Fit begins December 17 at 9 p.m. MST. Calibration closes December 20 at 1 a.m. MST, followed by a six-hour artifact-freeze window. The prospective archive stays sealed until December 21 at 11 a.m. MST.
- `liquidity-tail-20261222-proposal.json` pins both new exit comparisons against the same control at all four manual delays. The prospective window runs December 22 at 1 a.m. to December 23 at 5 a.m. MST. The fit and calibration slots make the proposal compatible with the cohort schema and require no input files.
- Both proposals include exact protocol and transitive source fingerprints. Each is pending adoption and an updated protected-window inventory. These proposals schedule no jobs. The five causal ablation families require separately registered producer digests and explicit units before any new feature packet is eligible.
