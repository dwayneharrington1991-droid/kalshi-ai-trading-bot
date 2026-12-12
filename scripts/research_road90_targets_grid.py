"""Run the existing targets grid (UP and DOWN, entry bands, +5..+40c targets, horizons 120-300 s) over the dev bundle.
The horizon list in research_road90_dev_bid is 180-300; this wrapper adds 120 WITHOUT editing that module, so earlier
results stay reproducible. The model is research_road90_targets' gradient-boosting classifier, NOT the seven neural nets.
DEVELOPMENT ONLY."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_targets as tg  # noqa: E402

GRID_HORIZONS = [120, 180, 210, 240, 270, 300]


def main(src: Path, outp: Path):
    dev.HORIZONS = GRID_HORIZONS
    markets = dev.load(src)
    import math
    n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    res = {"schema": "road90-targets-grid.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT", "source": src.name,
           "model": "HistGradientBoostingClassifier (research_road90_targets), not the neural networks",
           "horizons_run": GRID_HORIZONS, "sides": list(dev.SIDES),
           "split": {"train_markets": n_train, "test_markets": len(markets) - n_train}, "horizons": {}}
    for h in GRID_HORIZONS:
        res["horizons"][str(h)] = tg.run(markets, n_train, h)
        print("done", h, "cells", len(res["horizons"][str(h)]["cells"]), flush=True)
    outp.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", outp)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
