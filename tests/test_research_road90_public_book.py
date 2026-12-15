import numpy as np

import research_road90_public_book as book


def event(kind, ms, **values):
    return {"event_type":kind,"t":ms,"price":None,"size":None,"side":None,
            "trade_id":None,"is_reseed":False,"bids":None,"asks":None,**values}


def test_book_applies_only_receipted_archive_events_and_expires():
    seed=event("snapshot",0,is_reseed=True,bids='[{"price":".30","size":"5"}]',
               asks='[{"price":".33","size":"9"}]')
    delta=event("delta",1001,price=.32,size=7,side="BUY")
    grid=book.book_grid([seed,delta],0)
    assert grid[1,0]==.30
    assert grid[2,0]==.32 and grid[2,6]==1.001
    assert np.isnan(grid[5,0])
    assert grid[2,7]==1


def test_backtest_entry_evidence_requires_new_quote_after_reaction_and_before_onset():
    valid=np.ones(20,dtype=int)
    m=book.Market(1,np.empty((0,26)),np.empty(0),np.full(20,.25),np.full(20,2.),
                  np.full(20,.23),np.arange(20)-5,valid,())
    rows=[(m,5,10.)]
    r=book.score_warning(np.array([.9]),np.array([1]),rows,.8,np.array([True]))
    assert r["recall"]==1
    assert r["fresh_ask_before_onset_at_delay"]=={d:0 for d in book.DELAYS}
    m.origin[8]=8
    r=book.score_warning(np.array([.9]),np.array([1]),rows,.8,np.array([True]))
    assert r["fresh_ask_before_onset_at_delay"][3]==1
    assert r["fresh_ask_before_onset_at_delay"][5]==0


def test_warning_keeps_duplicates_and_unresolved_as_burden():
    m=book.Market(9,np.empty((0,26)),np.empty(0),np.ones(30),np.ones(30),
                  np.ones(30),np.arange(30),np.zeros(30,dtype=int),())
    r=book.score_warning(np.ones(4),np.array([1,1,0,-1]),
                         [(m,5,15.),(m,10,15.),(m,15,None),(m,20,None)],.5,np.ones(4,dtype=bool))
    assert r["precision_including_repeat_and_unknown"]==.25
    assert r["counts"]=={"correct_distinct":1,"repeat":1,"false_or_late":1,"unresolved":1}


def test_regime_features_do_not_change_when_future_candles_change():
    from research_road90_tournament_regimes import matrix, THEORIES, WIDTHS

    price=np.arange(1,121)*.5+10_000
    candles=np.column_stack((np.arange(120)*60,price,price+2,price-2,np.ones(120)))
    features=matrix(candles)[-1]
    candles[101:,1:4]*=2
    after=matrix(candles)[-1]
    assert len(features)==len(THEORIES)*len(WIDTHS)
    for key, data in features.items():
        np.testing.assert_array_equal(data[:41],after[key][:41])
