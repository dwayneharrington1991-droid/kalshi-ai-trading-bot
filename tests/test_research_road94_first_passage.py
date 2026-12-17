import json

import numpy as np

import research_road94_first_passage as research


def row(second=0, token="alpha"):
    book=np.zeros((300,7))
    book[:]=(.13,.14,2,2,3,3,0)
    book[:,6]=np.arange(300)
    return research.Decision(42,token,second,(.13,.14,.01,1.),book,np.zeros(300,dtype=int),None)


def test_target_touch_must_survive_exit_reaction_at_the_original_price():
    decision=row()
    decision.quotes[9:11,0]=.65
    assert research.delayed_replay(decision,.65,30,5)==(
        "target_lost_during_delay",decision.quotes[14,0]-.14,14)
    decision.quotes[14,0]=.65
    result=research.delayed_replay(decision,.65,30,5)
    assert result==("target_hit",.65-.14,14)


def test_missing_coverage_cannot_become_a_failed_target_or_a_filled_exit():
    decision=row()
    decision.segment[8:]=-1
    assert research.delayed_replay(decision,.65,30,5)==("exit_unobserved",None,None)
    assert research.continuous_path(decision,30) is None
    assert research.delayed_replay(decision,.18,30,5)==("ineligible",None,None)


def test_first_market_decision_keeps_chronology_across_tokens():
    rows=[row(second=40,token="alpha"),row(second=37,token="beta"),row(second=38,token="alpha")]
    assert research.first_per_market(rows,np.ones(3,dtype=bool))==[1]


def test_later_archive_clock_prevents_early_quote_availability():
    sample={"slug":"btc-updown-5m-100","asset_id":"token","timestamp":101.2,
            "raw_data":json.dumps({"asset_id":"token","timestamp":"102100"}),
            "bids":'[{"price":".30","size":"2"}]',"asks":'[{"price":".35","size":"3"}]'}
    token,grid=next(research.quote_grid([sample],100))
    assert token=="token" and np.isnan(grid[2,0])
    assert grid[3,0]==.30 and np.isnan(grid[6,0])


def test_flip_result_with_a_scored_model_is_json_serializable(monkeypatch):
    class Model:
        model = object()

        def __init__(self, features, outcomes):
            pass

        def score(self, features):
            return np.full(len(features), .8)

    monkeypatch.setattr(research, "Binary", Model)
    decision = row()
    results = research.flip_comparison([decision], [decision])
    assert results[15]["models"]["book"]["false_or_unusable"] == 1
    assert research._json_bytes(results)
