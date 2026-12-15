"""Historical BTC price-direction proxies at the opening, six and ten minutes."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_lead_gate import Binary
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_public_book import pinned_binary
from research_road90_tournament import SOURCE_SHA, _interval, metrics
from research_sledgehammer_cohort import Registry

WINDOWS = {
    "fit": ("2026-02-01","2026-03-01"),
    "calibrate": ("2026-03-01","2026-03-15"),
    "select": ("2026-03-15","2026-04-01"),
    "assessment": ("2026-10-24","2026-11-24"),
}
CASES = {
    "opening_to_six": (0,6),
    "opening_to_expiry": (0,15),
    "minute_six_to_expiry": (6,15),
    "minute_ten_to_expiry": (10,15),
    "minute_fourteen_to_expiry": (14,15),
}
FAMILIES = {
    "price": (0,1),
    "momentum": (0,1,2,3,4),
    "range_and_volatility": (0,1,5,6,7),
    "volume_and_exhaustion": (0,1,4,6,8,9),
    "common_linear": tuple(range(10)),
    "regime_gated": tuple(range(10)),
}
CUTS = (.52,.55,.60)


def date_span(phase):
    return tuple(int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()) for s in WINDOWS[phase])


def data(path, phase):
    pinned_binary(path,SOURCE_SHA,60_000_000)
    lo,hi=date_span(phase)
    candles=np.full(((hi-lo)//60,6),np.nan)
    with path.open(encoding="ascii",newline="") as stream:
        reader=csv.DictReader(stream)
        if reader.fieldnames!=["timestamp","open","high","low","close","volume"]:
            raise ValueError("unexpected candle fields")
        last=lo-60
        for row in reader:
            t=int(row["timestamp"])
            if t<lo:
                continue
            if t>=hi:
                break
            if t%60 or t<=last:
                raise ValueError("misaligned or duplicate bar")
            last=t
            values=tuple(float(row[k]) for k in ("open","high","low","close","volume"))
            o,h,l,c,v=values
            if not (0<l<=min(o,c)<=max(o,c)<=h and v>=0 and np.isfinite(h+v)):
                raise ValueError("invalid archived price")
            candles[(t-lo)//60]=(t,*values)
    return candles,lo


def rows(source, age, close_age):
    bars,lo=source
    x,y,known,times=[],[],[],[]
    for opening in range(30,len(bars)-15+1,15):
        t=opening+age
        previous=bars[t-30:t]
        close=previous[:,4]
        if not np.isfinite(previous).all() or np.min(previous[:,5])<=0:
            continue
        # The opening bar is read as a feature only once it completed.
        anchor=bars[opening,1] if age else close[-1]
        if not np.isfinite(anchor):
            continue
        r=np.diff(np.log(close))
        d=np.log(close[-1]/close[-6])
        vol=np.std(r)
        x.append((np.log(close[-1]/anchor),d,np.log(close[-1]/close[0]),d-5*np.mean(r),
                  np.mean(np.sign(r[-5:])),np.log(np.max(previous[:,2])/np.min(previous[:,3])),
                  vol,(close[-1]-np.min(close))/(np.ptp(close)+1e-8),
                  np.log1p(np.mean(previous[-5:,5])/(np.mean(previous[:,5])+1e-8)),
                  (r[-5:].sum()/5-r[:-5].mean())/(vol+1e-8)))
        future=bars[opening:opening+close_age]
        complete=np.isfinite(future).all() and np.min(future[:,5])>0
        start,end=future[0,1],future[-1,4]
        y.append(bool(end>start))
        known.append(complete and start!=end)
        times.append(lo+t*60)
    return np.asarray(x),np.asarray(y),np.asarray(known),np.asarray(times)


def fit(train,calibrate, name):
    x,y,k,_=train
    xc,yc,kc,_=calibrate
    columns=FAMILIES[name]
    model=Binary(x[k][:,columns],y[k])
    # Gating is frozen on the fit period. Regime specialists only act where
    # trained, and each falls back to the common model if either class is scarce.
    volatile=float(np.median(x[k,6]))
    specialists={}
    if name=="regime_gated":
        for regime in (False,True):
            use=k&((x[:,6]>volatile)==regime)
            specialists[regime]=Binary(x[use][:,columns],y[use])

    def raw(values):
        result=model.score(values[:,columns])
        for regime,expert in specialists.items():
            use=(values[:,6]>volatile)==regime
            if use.any() and expert.model is not None:
                result[use]=expert.score(values[use][:,columns])
        return result
    calibration=Binary(raw(xc[kc])[:,None],yc[kc])
    return lambda values: calibration.score(raw(values)[:,None])


def run():
    from sklearn import __version__ as sklearn_version

    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("develop","assess"))
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--freeze-sha256")
    a=p.parse_args()
    preflight()
    guard_cohort(Registry(SOURCE_SHA,{k:date_span(k) for k in WINDOWS},date_span("fit")[0]))
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=sha256(_json_bytes([closure((Path(__file__).stem,)),np.__version__,sklearn_version,SOURCE_SHA,WINDOWS])).hexdigest()
    freeze=a.state/"btc-stages-freeze.json"
    train,cal=(data(a.input,k) for k in ("fit","calibrate"))
    assess=a.mode=="assess"
    if assess:
        plan=json.loads(_pinned(freeze,a.freeze_sha256,500_000))
        destination=a.state/"btc-stages-assessment.json"
        if destination.exists() or plan["binding"]!=binding:
            raise ValueError("existing assessment or incompatible freeze")
    elif freeze.exists():
        raise FileExistsError(freeze)
    evaluate=data(a.input,"assessment" if assess else "select")
    result={}
    for case,(age,close_age) in CASES.items():
        tr,ca=rows(train,age,close_age),rows(cal,age,close_age)
        x,y,known,times=rows(evaluate,age,close_age)
        preds={name:fit(tr,ca,name)(x) for name in FAMILIES}
        baseline=preds["price"]
        configs=plan["cases"][case]["finalists"] if assess else [(f,c) for f in FAMILIES for c in CUTS]
        out=[]
        for family,cut in configs:
            values=preds[family]
            s=metrics(values,baseline,y,known,cut,reversal=False)
            profile=np.where(np.maximum(values,1-values)>=cut,np.where(values>=.5,2,1),0).astype(np.uint8)
            s.update({"family":family,"cutoff":cut,"profile":sha256(profile.tobytes()).hexdigest(),
                      "passed_development": s["coverage"]>=.10 and s["gain_per_opportunity"]>0})
            if assess:
                s["paired_interval"]=_interval(values,baseline,y,known,times,cut,False,2*len(CASES))
            out.append(s)
        if assess:
            result[case]=out
        else:
            ranked=sorted(out,key=lambda r:(not r["passed_development"],-r["gain_per_opportunity"],
                                            r["family"],r["cutoff"]))
            unique={}
            for r in ranked:
                unique.setdefault(r["profile"],r)
            result[case]={"definitions":len(out),"distinct_profiles":len(unique),"development":ranked,
                          "finalists":[[r["family"],r["cutoff"]] for r in unique.values()
                                       if r["passed_development"]][:2]}
    output=_json_bytes({"binding":binding,"periods":WINDOWS,"scope":"bitcoin_candle_proxy","cases":result,
                        "frozen_sha256":a.freeze_sha256})
    _new_file(destination if assess else freeze,output)
    print(sha256(output).hexdigest())


if __name__=="__main__":
    run()
