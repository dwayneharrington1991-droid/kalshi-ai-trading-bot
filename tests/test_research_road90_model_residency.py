"""Model residency (90186): checkpoints are loaded once per worker and reused across decision times."""
import research_road90_inference_runner as INR
import research_road90_shadow_pipeline as SP
import research_road90_engine_c_adapter as EC


class FakeOut:
    def canonical_json(self):
        return '{"engine_id":"C"}'


def test_neural_checkpoints_load_once_across_decision_times(monkeypatch):
    loads = {"n": 0}

    def fake_manifest():
        return {"architectures": ["a", "b", "c"]}

    def fake_load(name, manifest):
        loads["n"] += 1
        return ("pred", {}, "fp")

    monkeypatch.setattr(EC, "load_manifest", fake_manifest)
    monkeypatch.setattr(EC, "load_predictor", fake_load)
    monkeypatch.setattr(EC, "emit", lambda *a, **k: FakeOut())
    monkeypatch.setattr(INR, "snapshot", lambda paths, ticker, t: ([], 0))

    preloaded = INR.load_predictors()
    assert loads["n"] == 3
    tick_fn = SP._neural_tick([], "KXBTC15M-T", INR.run, preloaded)
    for t in (10.0, 20.0, 30.0, 40.0):
        assert len(tick_fn({"t": t})) == 3
    assert loads["n"] == 3   # no reload across four decision times
