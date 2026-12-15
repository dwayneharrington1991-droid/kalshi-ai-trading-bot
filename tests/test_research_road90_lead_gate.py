import numpy as np
import pytest

import research_road90_btc_clock_stages as stages
import research_road90_lead_gate as lead
from research_road90_public_book import Market


def book_market():
    return Market(4,np.zeros((1,26)),np.array([5]),np.full(60,.25),np.full(60,2.),
                  np.full(60,.23),np.arange(60,dtype=float),np.full(60,3),((3,21,22),))


def test_after_reaction_includes_pipeline_and_requires_new_quote():
    m=book_market()
    assert lead.after_reaction(m,5,21,5)
    m.origin[12:21]=11
    assert not lead.after_reaction(m,5,21,5)
    m.origin[20]=20
    # A fresh quote outside the order-arrival window is unusable.
    assert not lead.after_reaction(m,5,21,5)
    m.origin[13]=13
    m.ask[13]=.26
    assert not lead.after_reaction(m,5,21,5)


def test_already_developing_and_late_events_do_not_qualify():
    m=book_market()
    positive=lead.decisions([(m,"UP",60)],20,15)
    assert list(positive.lead)==[16] and positive.reachable[0,1]==1
    late=lead.decisions([(m,"UP",60)],20,20)
    assert late.event[0]==1 and not late.reachable.any()
    m.events=((3,4,6),)
    existing=lead.decisions([(m,"UP",60)],20,10)
    assert existing.event[0]==0 and not existing.reachable.any()


def test_distinct_side_events_unknown_and_repeat_accounting():
    m=book_market()
    a=lead.decisions([(m,"UP",60),(m,"UP",60),(m,"DOWN",60)],20,10)
    a.reachable[2]=-1
    r=lead.score(a,np.array([.8,.8,.8]),.7)
    assert r["warnings"]==3 and r["precision_all_warnings"]==pytest.approx(1/3)
    assert r["counts"]=={"distinct_correct":1,"repeat":1,"unresolved":1}


def test_regime_stage_uses_closed_bars_and_open_anchor_only_after_opening():
    t=np.arange(90)*60
    p=np.arange(90)+100.
    bars=np.column_stack((t,p,p+1,p-1,p,np.ones(90)))
    for age,target in ((0,6),(6,15),(10,15),(14,15)):
        cutoff=30+age
        expected=stages.rows((bars,0),age,target)[0][0]
        future=bars.copy()
        future[cutoff:,1:5]*=.8
        actual=stages.rows((future,0),age,target)[0][0]
        np.testing.assert_array_equal(expected,actual)
