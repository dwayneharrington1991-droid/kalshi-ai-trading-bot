"""Frozen near-strike probability comparison on fresh Bitstamp BTC price proxies."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import erf, sqrt
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_public_book import pinned_binary
from research_road90_tournament import SOURCE_SHA
from research_sledgehammer_cohort import Registry

WINDOWS = {"fit":("2025-10-01","2025-12-01"), "calibration":("2025-12-01","2026-01-01"),
           "assessment":("2026-01-01","2026-02-01")}
STAGES = (6, 10, 14)
MODELS = ("fixed_vol", "rolling_diffusion", "volatility_blend", "standardized_empirical",
          "shrunk_momentum", "short_reversion")
CUT = .60
NEAR_BPS = 5.


def span(phase):
    return tuple(int(datetime.fromisoformat(t).replace(tzinfo=timezone.utc).timestamp()) for t in WINDOWS[phase])


def load(path, phase):
    pinned_binary(path,SOURCE_SHA,60_000_000)
    start,end=span(phase)
    values=np.full(((end-start)//60,3),np.nan)
    with path.open(encoding="ascii",newline="") as stream:
        parser=csv.DictReader(stream)
        if parser.fieldnames!=["timestamp","open","high","low","close","volume"]:
            raise ValueError("unexpected candle schema")
        prev=start-60
        for row in parser:
            stamp=int(row["timestamp"])
            if stamp<start:
                continue
            if stamp>=end:
                break
            o,c,v=(float(row[k]) for k in ("open","close","volume"))
            if not (stamp>prev and stamp%60==0 and np.isfinite([o,c,v]).all() and min(o,c)>0 and v>=0):
                raise ValueError("invalid or duplicate archive row")
            values[(stamp-start)//60]=(o,c,v)
            prev=stamp
    if prev!=end-60:
        raise ValueError("truncated archive cohort")
    return values,start


def make_rows(data, stage):
    candles,start=data
    rows=[]
    for opening in range(30,len(candles)-14,15):
        t=opening+stage
        past=candles[t-30:t]
        if not np.isfinite(past).all() or np.min(past[:,2])<=0:
            continue
        strike=candles[opening,0]
        if not np.isfinite(strike):
            continue
        last=past[-1,1]
        changes=np.diff(np.log(past[:,1]))
        distance=np.log(last/strike)
        recent=changes[-5:].mean()
        last_move=changes[-1]
        future=candles[t:opening+15]
        final=future[-1,1]
        complete=np.isfinite(future).all() and np.min(future[:,2])>0 and final!=strike
        rows.append((start+60*t,distance,changes.std(),np.std(changes[-8:]),recent,last_move,
                     np.log(final/last) if complete else np.nan))
    return np.asarray(rows)


def cdf(x):
    return np.array([.5*(1+erf(v/sqrt(2.))) for v in x])


def make_models(fit,stage):
    fit=fit[np.isfinite(fit[:,-1])]
    minutes=15-stage
    base=max(float(np.std(fit[:,-1])),1e-6)
    vol_floor=base/sqrt(minutes)*.20
    fit_scale=np.maximum(np.sqrt(minutes)*fit[:,2],vol_floor)
    empirical=np.sort(fit[:,-1]/fit_scale)

    def predict(x):
        distance,vol,short,trend,last=x[:,1:6].T
        scale=np.maximum(np.sqrt(minutes)*vol,vol_floor)
        short_scale=np.maximum(np.sqrt(minutes)*(.60*vol+.40*short),vol_floor)
        standardized=(len(empirical)-np.searchsorted(empirical,-distance/scale,side="right")+.5)/(len(empirical)+1.)
        return dict(zip(MODELS, (cdf(distance/base),cdf(distance/scale),cdf(distance/short_scale),standardized,
                 cdf((distance+.25*minutes*trend)/short_scale),cdf((distance-.15*last)/short_scale)),strict=True))
    return predict


def reliability_calibration(p,y):
    # Fixed bins and prior shrinkage measured only in the calibration period.
    groups=np.minimum((p*10).astype(int),9)
    prior=(np.arange(10)+.5)/10
    return (np.bincount(groups,weights=y,minlength=10)+20*prior)/(np.bincount(groups,minlength=10)+20)


def classify(rows,p,base,case):
    known=np.isfinite(rows[:,-1])
    y=np.nan_to_num(rows[:,1]+rows[:,-1])>0
    selected=np.maximum(p,1-p)>=CUT
    resolved=selected&known
    correct=(p>=.5)==y
    base_correct=(base>=.5)==y
    brier=(p-y)**2
    brier_base=(base-y)**2
    blocks=rows[known,0].astype("int64")//86400
    days=np.unique(blocks)
    delta=None
    if len(days)>=15:
        effects=np.array([np.mean(brier[known][blocks==d]-brier_base[known][blocks==d]) for d in days])
        draws=np.random.default_rng(90246).choice(effects,size=(8000,len(days)),replace=True).mean(axis=1)
        alpha=.05/(2*len(MODELS)*len(STAGES)*2)
        delta=[float(np.mean(effects)),*np.quantile(draws,[alpha,1-alpha]).tolist()]
    return {"case":case,"days":len(days),"opportunities":len(rows),"correct":int(np.sum(resolved&correct)),
            "wrong":int(np.sum(resolved&~correct)),"unresolved_calls":int(np.sum(selected&~known)),
            "coverage":float(selected.mean()) if len(rows) else None,
            "positive_recall":float(np.sum(resolved&correct&y)/np.sum(known&y)) if np.sum(known&y) else None,
            "baseline_correct_on_selected":int(np.sum(resolved&base_correct)),
            "brier_all_resolved":float(brier[known].mean()) if known.any() else None,
            "baseline_brier_all_resolved":float(brier_base[known].mean()) if known.any() else None,
            "paired_daily_brier_delta_and_adjusted_interval":delta}


def run():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("freeze","assess"))
    parser.add_argument("--input",type=Path,required=True)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--freeze-sha256")
    args=parser.parse_args()
    preflight()
    guard_cohort(Registry(SOURCE_SHA,{k:span(k) for k in WINDOWS},span("fit")[0]))
    args.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=sha256(_json_bytes([closure((Path(__file__).stem,)),SOURCE_SHA,np.__version__,WINDOWS])).hexdigest()
    freeze=args.state/"threshold-freeze.json"
    assess=args.mode=="assess"
    if assess:
        spec=json.loads(_pinned(freeze,args.freeze_sha256,100_000))
        destination=args.state/"threshold-assessment.json"
        if spec["binding"]!=binding or destination.exists():
            raise ValueError("incompatible freeze or assessment already recorded")
        evaluation=load(args.input,"assessment")
    else:
        if freeze.exists():
            raise FileExistsError(freeze)
        calibration=load(args.input,"calibration")
    fit=load(args.input,"fit")
    report={}
    for stage in STAGES:
        model=make_models(make_rows(fit,stage),stage)
        if not assess:
            rows=make_rows(calibration,stage)
            known=np.isfinite(rows[:,-1])
            outcomes=(rows[known,1]+rows[known,-1])>0
            report[str(stage)]={k:reliability_calibration(v,outcomes).tolist() for k,v in model(rows[known]).items()}
            continue
        rows=make_rows(evaluation,stage)
        raw=model(rows)
        forecasts={k:np.array(spec["calibration"][str(stage)][k])[np.minimum((v*10).astype(int),9)]
                   for k,v in raw.items()}
        near=np.abs(rows[:,1])*10_000<=NEAR_BPS
        simple=forecasts["fixed_vol"]
        report[str(stage)]={k:{"all":classify(rows,v,simple,"all"),
                                  "near":classify(rows[near],v[near],simple[near],"at_most_five_bps")}
                            for k,v in forecasts.items()}
    out={"binding":binding,"scope":"btc_candle_close_proxy","dates":WINDOWS,
         "results" if assess else "calibration":report}
    raw=_json_bytes(out)
    _new_file(destination if assess else freeze,raw)
    print(sha256(raw).hexdigest())


if __name__=="__main__":
    run()
