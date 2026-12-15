"""Research replay of instability, onset and delayed quote availability on public BTC books."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_public_book import (
    CUTS, DELAYS, GROUPS, HORIZONS, MANIFEST_SHA, level, panel, phase, pinned_binary, prepare,
)
from research_road90_reversal_events import CONFIRM_S
from research_sledgehammer_cohort import Registry

EXTERNAL = {
    "binance_1s.db": "bc4e6ae3e577cdd4033d63f3a3e47c9ca80893fd7eaa7bb479d9d5a7e0f88f76",
    "orderbook_data.db": "0185956bbb45513974c5f0f2439a68b4722e54c1179eeb9327dd7e11abdc1b0c",
    "polymarket_data.db": "f1341fac6a008af96b77e288a18702d2894884c7db31aaa969e6d826398ffc5c",
}
EXTERNAL_START = 1779664200
LEADS = (10, 15, 20, 30)
MODELED_PIPELINE_S = 2
FEATURES = {
    "quote": GROUPS["quote"],
    "momentum": GROUPS["momentum"],
    "failed_breakout": GROUPS["failed_breakout"],
    "exhaustion": GROUPS["momentum_exhaustion"],
    "book": GROUPS["book_imbalance"],
    "depth_change": GROUPS["book_changes"],
    "spot": GROUPS["venue_reference"],
    "joint": (*GROUPS["momentum"], *range(13, 18), *range(23, 26)),
}
METHODS = ("event_only", "direct_reachable", "two_stage", "three_stage")
PRICE_BANDS = (0.001, .005, .01, .02, .03, .05, .10, .20, .70, 1.)


@dataclass
class Rows:
    x: np.ndarray
    market: np.ndarray
    side: np.ndarray
    time: np.ndarray
    ask: np.ndarray
    event: np.ndarray
    lead: np.ndarray
    reachable: np.ndarray
    peak: np.ndarray


def after_reaction(market, decision, onset, delay):
    """Conservative one-share quote opportunity, with a fresh archive observation."""
    arrival = decision + MODELED_PIPELINE_S + delay
    end = min(int(onset), arrival + 5, len(market.ask))
    for t in range(arrival, end):
        if (market.segment[t] == market.segment[decision]
                and arrival <= market.origin[t] <= t
                and market.ask_size[t] >= 1
                and market.ask[t] <= market.ask[decision]
                and market.ask[decision] <= .70):
            return True
    return False


def decisions(markets, horizon, minimum_lead):
    xs, ids, sides, times, asks, events, leads, opportunities, peaks = ([] for _ in range(9))
    for market, side, duration in markets:
        by_segment = {}
        for serial, onset, confirmed in market.events:
            by_segment.setdefault(serial, []).append((int(onset), int(confirmed)))
        for t, x in zip(market.t, market.features, strict=True):
            end = t + horizon
            if end >= duration:
                continue
            serial = market.segment[t]
            candidates = by_segment.get(serial, ())
            existing = any(onset <= t < confirmed + 15 for onset, confirmed in candidates)
            upcoming = next((onset for onset, _ in candidates if t < onset <= end), None)
            onset = None if existing else upcoming
            known = existing or onset is not None or (end + CONFIRM_S < duration
                                                      and market.segment[end + CONFIRM_S] == serial)
            # Unknown observations remain in the denominator.
            lead = onset - t if onset is not None else (-1 if not known else 0)
            either = [-1] * len(DELAYS) if not known else [
                int(lead >= minimum_lead and after_reaction(market, t, onset, d)) for d in DELAYS
            ]
            peak = (float(np.max(market.bid[t + 1:end + 1]))
                    if market.segment[end] == serial else np.nan)
            xs.append(x)
            ids.append(market.number)
            sides.append(side)
            times.append(int(t))
            asks.append(market.ask[t])
            events.append(int(onset is not None) if known else -1)
            leads.append(lead)
            opportunities.append(either)
            peaks.append(peak)
    return Rows(np.asarray(xs).reshape(-1, 26), np.asarray(ids), np.asarray(sides), np.asarray(times),
                np.asarray(asks), np.asarray(events), np.asarray(leads),
                np.asarray(opportunities).reshape(-1, len(DELAYS)), np.asarray(peaks))


class Binary:
    def __init__(self, x, y):
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        known = y >= 0
        y, x = y[known], x[known]
        self.prior = float((y.sum() + 1) / (len(y) + 2))
        self.model = None
        if min(np.count_nonzero(y == 0), np.count_nonzero(y == 1)) >= 8:
            self.model = make_pipeline(StandardScaler(), LogisticRegression(C=.15, max_iter=250))
            self.model.fit(x, y)

    def score(self, x):
        if self.model is None:
            return np.full(len(x), self.prior)
        return self.model.predict_proba(x)[:, 1]


def fit_heads(train, x, lead):
    event_mask = train.event == 1
    long_mask = train.lead >= lead
    viable = train.reachable[:, 1]  # five-second manual scenario is the primary label
    base = Binary(x, train.event)
    event_lead = Binary(x[event_mask], long_mask[event_mask])
    execution = Binary(x[long_mask], viable[long_mask])
    direct = Binary(x, viable)
    return base, event_lead, execution, direct


def head_scores(heads, x):
    heads = list(heads)
    event, optional_lead, available, direct = (head.score(x) for head in heads)
    timely = event*optional_lead
    return dict(zip(METHODS, (event,direct,timely,timely*available), strict=True))


def score(rows, p, cutoff, select=None):
    chosen = p >= cutoff
    if select is None:
        select = np.ones(len(chosen), dtype=bool)
    chosen &= select
    primary = rows.reachable[:, 1]
    correct = Counter()
    seen = set()
    all_viable = {(int(m), str(s), int(t+lead)) for m,s,t,lead,okay,keep in
                  zip(rows.market,rows.side,rows.time,rows.lead,primary,select,strict=True) if okay==1 and keep}
    leads = []
    for i in np.flatnonzero(chosen):
        if primary[i] < 0:
            correct["unresolved"] += 1
        elif primary[i] == 0:
            correct["false_or_unusable"] += 1
        else:
            key = (int(rows.market[i]),str(rows.side[i]),int(rows.time[i]+rows.lead[i]))
            if key in seen:
                correct["repeat"] += 1
            else:
                seen.add(key)
                correct["distinct_correct"] += 1
                leads.append(int(rows.lead[i]))
    opportunities = int(select.sum())
    warnings = int(chosen.sum())
    n = len(seen)
    return {"opportunities":opportunities,"warnings":warnings,"coverage":warnings/opportunities if opportunities else None,
            "markets_with_opportunities":len(set(rows.market[select])),"markets_with_warnings":len(set(rows.market[chosen])),
            "counts":dict(correct),"precision_all_warnings":n/warnings if warnings else None,
            "reachable_events":len(all_viable),"recall":n/len(all_viable) if all_viable else None,
            "missed_reachable_events":len(all_viable-seen),"median_modeled_lead_s":float(np.median(leads)) if leads else None,
            "delayed_quote_hits_raw":{delay:int(np.sum(rows.reachable[chosen,i]==1)) for i,delay in enumerate(DELAYS)}}


def scored_variants(train, dev, lead):
    results=[]
    for family, cols in FEATURES.items():
        tr, xt = train.x[:,cols], dev.x[:,cols]
        heads = fit_heads(train,tr,lead)
        probabilities = head_scores(heads,xt)
        fit_scores = head_scores(heads,tr)
        for model in METHODS:
            p = probabilities[model]
            for rate in CUTS:
                threshold=float(np.quantile(fit_scores[model],1-rate))
                warnings=p>=threshold
                result=score(dev,p,threshold)
                count=result["counts"].get("distinct_correct",0)
                precision=result["precision_all_warnings"] or 0
                recall=result["recall"] or 0
                f1=2*precision*recall/(precision+recall) if count else 0.
                results.append({"family":family,"method":model,"threshold":threshold,"fit_warning_rate":rate,
                                "dev":result,"f1":f1,
                                "profile":hashlib.sha256(warnings.tobytes()).hexdigest(),
                                "fallback_heads":sum(h.model is None for h in heads)})
    return results


def bootstrap_precision(rows,p,threshold):
    from math import sqrt

    chosen = p>=threshold
    count=int(chosen.sum())
    if count == 0:
        return None
    outcomes = score(rows,p,threshold)
    n=outcomes["counts"].get("distinct_correct",0)
    # Wilson is reported as descriptive; repeated signals and time dependence
    # violate its independent-Bernoulli assumptions.
    z=1.959963984540054
    frac=n/count
    center=(frac+z*z/(2*count))/(1+z*z/count)
    half=z*sqrt(frac*(1-frac)/count+z*z/(4*count**2))/(1+z*z/count)
    return [max(0.,center-half),min(1.,center+half)]


def event_range(fit, external, lead):
    from research_road90_dynamic_flip import QUANTILES

    valid=np.isfinite(fit.peak)&(fit.lead>=lead)
    assess=np.isfinite(external.peak)&(external.lead>=lead)
    if valid.sum()<20 or not assess.any():
        return {"fit_positive_complete":int(valid.sum()),"external_positive_complete":int(assess.sum()),
                "status":"insufficient_support"}
    prior_residual=fit.peak[valid]-fit.x[valid,0]
    residual=np.quantile(prior_residual,QUANTILES)
    bid=external.x[assess,0]
    forecast=np.clip(bid[:,None]+residual,0.,1.)
    gt=external.peak[assess]
    duration=np.asarray(external.lead[assess])
    onset=float(np.median(fit.lead[valid]))
    q40_index=QUANTILES.index(.40)
    return {"fit_positive_complete":int(valid.sum()),"external_positive_complete":len(gt),
            "external_markets":len(set(external.market[assess])),"fitted_expected_onset_median_s":onset,
            "onset_absolute_error_s":float(np.mean(np.abs(duration-onset))),
            "q40_peak_bid_absolute_error":float(np.mean(np.abs(gt-forecast[:,q40_index]))),
            "persist_peak_bid_absolute_error":float(np.mean(np.abs(gt-bid))),
            "q10_q90_observed_coverage":float(np.mean((gt>=forecast[:,0])&(gt<=forecast[:,-1]))),
            "scope":"conditional_on_confirmed_timely_event_and_continuous_path"}


def clock(text):
    value=datetime.fromisoformat(text)
    if value.tzinfo is None:
        value=value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)


def book_snapshot(raw):
    levels = [level(r["price"],r["size"]) for r in json.loads(raw)]
    return [(p,q) for p,q in levels if q > 0]


def external_sample(root):
    lo, hi = EXTERNAL_START, EXTERNAL_START+3000
    guard_cohort(Registry("external-5m",{"unused_book_sample":(lo,hi)},lo))
    for name,digest in EXTERNAL.items():
        pinned_binary(root/name,digest,2_500_000)
    with readonly(root/"polymarket_data.db") as source:
        markets=source.execute("select market_id,start_time,end_time from markets order by start_time").fetchall()
    if len(markets)!=10 or any(int(clock(start))!=lo+i*300 or int(clock(end))!=lo+(i+1)*300
                              or ticker!=f"btc-updown-5m-{lo+i*300}"
                              for i,(ticker,start,end) in enumerate(markets)):
        raise ValueError("unexpected 5-minute market chronology")
    with readonly(root/"binance_1s.db") as spot:
        ref=spot.execute("select open_time_ms,close from btc_1s where open_time_ms>=? and open_time_ms<? order by 1",
                         ((lo-5)*1000,hi*1000)).fetchall()
    stamps=np.array([t+1000 for t,_ in ref])
    values=np.array([v for _,v in ref],dtype=float)
    if len(stamps)<100 or np.any(np.diff(stamps)<=0) or not np.all(np.isfinite(values)&(values>0)):
        raise ValueError("invalid archived reference bars")
    panels=[]
    with readonly(root/"orderbook_data.db") as feed:
        for number,(ticker,start,_) in enumerate(markets):
            base=clock(start)
            quotes=feed.execute("select time, asks_up,bids_up,asks_dn,bids_dn from orderbooks where market_id=? order by time,rowid",
                                (ticker,)).fetchall()
            if not quotes or len(quotes)>10_000:
                raise ValueError("missing or oversized book")
            offsets=np.asarray([clock(row[0])-base for row in quotes])
            if np.any(np.diff(offsets)<0):
                raise ValueError("out-of-order archive")
            seconds=np.arange(300)
            ref_index=np.searchsorted(stamps,(base+seconds)*1000,side="right")-1
            reference=np.full(900,np.nan)
            candidates=(ref_index>=0)&((base+seconds)*1000-stamps[np.maximum(ref_index,0)]<=3000)
            reference[seconds[candidates]]=values[ref_index[candidates]]
            indices=np.searchsorted(offsets,seconds,side="right")-1
            for side,offset,sign in (("UP",1,1),("DOWN",3,-1)):
                grid=np.full((900,10),np.nan)
                profile={}
                for t,i in enumerate(indices):
                    if i<0 or t-offsets[i]>3:
                        continue
                    if i not in profile:
                        asks=book_snapshot(quotes[i][offset])
                        bids=book_snapshot(quotes[i][offset+1])
                        if asks and bids:
                            ask,az=min(asks)
                            bid,bz=max(bids)
                            if bid<ask and min(az,bz)>=1:
                                bd=sum(q for _,q in sorted(bids,reverse=True)[:3])
                                ad=sum(q for _,q in sorted(asks)[:3])
                                profile[i]=(bid,ask,bz,az,bd,ad,offsets[i],0,0,0)
                    if i in profile:
                        grid[t]=profile[i]
                ref_side=reference if sign>0 else np.where(reference>0,1/reference,np.nan)
                item=panel(grid,ref_side,number)
                item.features[:,3]=(300-item.t)/300
                panels.append((item,side,300))
    return panels


def run():
    from sklearn import __version__ as sklearn_version

    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("develop","external"))
    p.add_argument("--marketlens",type=Path,required=True)
    p.add_argument("--polyr",type=Path)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--frozen-sha256")
    a=p.parse_args()
    preflight()
    manifest=prepare(a.marketlens)
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=hashlib.sha256(_json_bytes([closure((Path(__file__).stem,)),MANIFEST_SHA,EXTERNAL,
                                       np.__version__,sklearn_version])).hexdigest()
    freeze=a.state/"90245-frozen.json"
    learn=[(m,"UP",900) for m in phase(a.marketlens,manifest,list(range(32)))]
    keys=[(h,lead) for h in HORIZONS for lead in LEADS if lead<=h]
    if a.mode=="develop":
        tune=[(m,"UP",900) for m in phase(a.marketlens,manifest,list(range(32,64)))]
        out={}
        for horizon,lead in keys:
            k=f"{horizon}/{lead}"
            checkpoint=a.state/f"case-{horizon}-{lead}.json"
            if not checkpoint.exists():
                tr=decisions(learn,horizon,lead)
                te=decisions(tune,horizon,lead)
                rows=scored_variants(tr,te,lead)
                _new_file(checkpoint,_json_bytes({"key":k,"binding":binding,"results":rows}))
            saved=json.loads(checkpoint.read_bytes())
            if saved["binding"]!=binding or saved["key"]!=k or len(saved["results"])!=len(FEATURES)*len(CUTS)*len(METHODS):
                raise ValueError("invalid development checkpoint")
            rows=saved["results"]
            ranked=sorted(rows,key=lambda r:(-r["f1"],-r["dev"]["counts"].get("distinct_correct",0),
                                            r["family"],r["method"],r["fit_warning_rate"]))
            unique={}
            for row in ranked:
                unique.setdefault(row["profile"],row)
            shortlist=[r for r in unique.values() if r["dev"]["counts"].get("distinct_correct",0)>=2][:2]
            baselines=[max((r for r in rows if r["method"]==method and r["family"]==family),key=lambda r:r["f1"])
                       for family,method in (("quote","event_only"),("joint","event_only"),("joint","three_stage"))]
            final={f'{r["family"]}/{r["method"]}/{r["fit_warning_rate"]}':r for r in (*shortlist,*baselines)}
            out[k]={"distinct_profiles":len(unique),"definitions":len(rows),
                    "eligible_development":sum(r["dev"]["counts"].get("distinct_correct",0)>=2 for r in rows),
                    "top_development":list(unique.values())[:20],"frozen":list(final.values())}
        data=_json_bytes({"binding":binding,"cases":out})
        _new_file(freeze,data)
        print(hashlib.sha256(data).hexdigest())
    else:
        frozen=json.loads(_pinned(freeze,a.frozen_sha256,3_000_000))
        destination=a.state/"90245-external.json"
        if destination.exists() or frozen["binding"]!=binding or a.polyr is None:
            raise ValueError("external result exists, sample missing or freeze differs")
        external=external_sample(a.polyr)
        cases={}
        for horizon,lead in keys:
            key=f"{horizon}/{lead}"
            tr=decisions(learn,horizon,lead)
            te=decisions(external,horizon,lead)
            pack=[]
            for spec in frozen["cases"][key]["frozen"]:
                cols=FEATURES[spec["family"]]
                heads=fit_heads(tr,tr.x[:,cols],lead)
                probs=head_scores(heads,te.x[:,cols])[spec["method"]]
                cutoff=spec["threshold"]
                metrics=score(te,probs,cutoff)
                known=te.reachable[:,1]>=0
                by_side={side:score(te,probs,cutoff,te.side==side) for side in ("UP","DOWN")}
                cheap=score(te,probs,cutoff,te.ask<.10)
                price={str(high):score(te,probs,cutoff,(te.ask>low)&(te.ask<=high))
                       for low,high in zip((0.,*PRICE_BANDS),PRICE_BANDS)}
                pack.append({"family":spec["family"],"method":spec["method"],"threshold":cutoff,
                             "operating_rate_fit":spec["fit_warning_rate"],"metrics":metrics,"by_side":by_side,
                             "cheap":cheap,"price_bands":price,"fit_constants":[h.model is None for h in heads],
                             "unclustered_precision_wilson_diagnostic":bootstrap_precision(te,probs,cutoff),
                             "brier_reachable":float(np.mean((probs[known]-te.reachable[known,1])**2)) if known.any() else None})
            cases[key]={"forecasts":pack,"conditional_prices":event_range(tr,te,lead)}
        _new_file(destination,_json_bytes({"binding":binding,"scope":"external_5m_polymarket_10_markets",
                                           "freeze_sha256":a.frozen_sha256,"cases":cases}))
        print(destination)


if __name__=="__main__":
    run()
