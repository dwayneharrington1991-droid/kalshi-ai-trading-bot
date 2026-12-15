"""Fresh August/September BTC regime experiment using the existing tournament scorer."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_tournament import SOURCE_SHA, CUTS, HORIZONS, TARGETS, _interval, fit_bins, metrics, probabilities
from research_sledgehammer_cohort import Registry

DATES = ("2026-08-01", "2026-08-15", "2026-08-24", "2026-09-01", "2026-10-01")
TIMES = tuple(int(datetime.fromisoformat(x).replace(tzinfo=timezone.utc).timestamp()) for x in DATES)
THEORIES = ("return_efficiency","path_efficiency","return_skew","signed_range_asymmetry","volume_weighted_return",
            "volatility_expansion","breakout_failure","trend_cusum","volume_changepoint","regime_ensemble")
WIDTHS = (4, 8, 12, 20, 30)


def tape(path, end):
    guard_cohort(Registry(SOURCE_SHA,{"regime_experiment":(TIMES[0],TIMES[-1])},TIMES[0]))
    if path.is_symlink() or path.stat().st_size>60_000_000 or end not in (TIMES[-2],TIMES[-1]):
        raise ValueError("unexpected source size or phase")
    with path.open("rb") as stream:
        if file_digest(stream,"sha256").hexdigest()!=SOURCE_SHA:
            raise ValueError("Bitstamp manifest mismatch")
    rows=[]
    with path.open(encoding="ascii",newline="") as stream:
        source=csv.DictReader(stream)
        if source.fieldnames!=["timestamp","open","high","low","close","volume"]:
            raise ValueError("incorrect source schema")
        prior=TIMES[0]-60
        for fields in source:
            t=int(fields["timestamp"])
            if t<TIMES[0]:
                continue
            if t>=end:
                break
            close,hi,lo,vol=(float(fields[k]) for k in ("close","high","low","volume"))
            if t%60 or t<=prior or not (0<lo<=close<=hi and vol>=0 and np.isfinite(hi+vol)):
                raise ValueError("bad OHLCV row")
            rows.append((t,close,hi,lo,vol))
            prior=t
    if not rows or rows[-1][0]!=end-60:
        raise ValueError("truncated cohort")
    return np.array(rows)


def matrix(data):
    stamp,close,high,low,volume=data.T
    lp=np.log(close)
    ret=np.diff(lp,prepend=lp[0])
    idx=np.arange(60,len(data))
    missing=np.r_[0,np.cumsum(~((volume>0)&np.r_[True,np.diff(stamp)==60]))]
    complete=missing[idx+1]==missing[idx-60]
    ts=(stamp[idx]+60).astype("int64")
    anchor=lp[idx]-lp[idx-5]
    features={}
    for n in WIDTHS:
        path=windows(ret,n)[idx-n+1]
        vol=windows(volume,n)[idx-n+1]
        preceding=windows(ret,n)[idx-2*n+1]
        trade_move=path.sum(axis=1)
        prev_std=np.sqrt(np.mean(preceding**2,axis=1))+1e-8
        std=path.std(axis=1)+1e-8
        upper=np.max(windows(high,n)[idx-n],axis=1)
        lower=np.min(windows(low,n)[idx-n],axis=1)
        total_abs=np.sum(np.abs(path),axis=1)+1e-8
        phase=(std>prev_std).astype(int)
        values=(trade_move/(std*np.sqrt(n)),
                trade_move/total_abs,
                np.mean(((path-path.mean(axis=1,keepdims=True))/std[:,None])**3,axis=1),
                (np.maximum(path,0).max(axis=1)-np.maximum(-path,0).max(axis=1))/std,
                (path*vol).sum(axis=1)/np.maximum(vol.sum(axis=1),1e-8),
                np.sign(trade_move)*np.log(std/prev_std),
                (np.maximum(close[idx]-upper,0)-np.maximum(lower-close[idx],0))/close[idx]
                -(np.maximum(high[idx]-upper,0)-np.maximum(lower-low[idx],0))/close[idx],
                (path[:,-max(1,n//2):].sum(axis=1)-trade_move*.5)/std,
                np.sign(trade_move)*np.log1p(volume[idx]/np.maximum(vol.mean(axis=1),1e-8)),
                np.where(phase,trade_move/total_abs,-trade_move/total_abs))
        features.update({(name,n): v for name,v in zip(THEORIES,values,strict=True)})
    return idx,ts,anchor,complete,missing,features


def one_case(data, panel, horizon, target, *, assessment, finalists=()):
    idx,ts,anchor,complete,missing,features=panel
    end=np.minimum(idx+horizon,len(data)-1)
    next_move=np.log(data[end,1]/data[idx,1])
    known=(end==idx+horizon)&(missing[end+1]==missing[idx+1])
    rev=target=="terminal_reversal"
    label=(-np.sign(anchor)*next_move>=.0003) if rev else next_move>0
    opportunity=complete & (np.abs(anchor)>=.0005 if rev else True)
    known &= next_move!=0 if not rev else True
    first=np.log(data[idx,1]/data[idx-1,1])
    momentum=-first*np.sign(anchor) if rev else anchor
    folds=((TIMES[-2],TIMES[-1]),) if assessment else tuple(zip(TIMES[1:3],TIMES[2:4]))
    configs=finalists if assessment else [(f,w,c) for f in THEORIES for w in WIDTHS for c in CUTS]
    output={f"{f}/{w}/{c:.2f}":{"id":[f,w,c],"folds":[],"profile_parts":[]} for f,w,c in configs}
    for lo,hi in folds:
        fit=opportunity&known&(ts+horizon*60<lo)
        test=opportunity&(ts>=lo)&(ts+horizon*60<hi)
        base=probabilities(fit_bins(momentum[fit],label[fit]),momentum[test])
        work={}
        for f,w,c in configs:
            key=f"{f}/{w}/{c:.2f}"
            if (f,w) not in work:
                x=features[f,w]
                if rev:
                    x=-np.sign(anchor)*x
                work[f,w]=probabilities(fit_bins(x[fit],label[fit]),x[test])
            p=work[f,w]
            summary=metrics(p,base,label[test],known[test],c,reversal=rev)
            if assessment:
                summary["paired_interval"]=_interval(p,base,label[test],known[test],ts[test],c,rev,20)
            output[key]["folds"].append(summary)
            calls=p>=c if rev else np.maximum(p,1-p)>=c
            output[key]["profile_parts"].append(np.where(calls,np.where(p>=.5,2,1),0).astype(np.uint8).tobytes())
    for row in output.values():
        row["profile"]=sha256(b"".join(row.pop("profile_parts"))).hexdigest()
        row["worst"]=min(m["gain_per_opportunity"] for m in row["folds"])
        row["passes"]=row["worst"]>0 and all(m["coverage"]>=.05 for m in row["folds"])
    return sorted(output.values(),key=lambda r:(not r["passes"],-r["worst"],r["id"]))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("screen","assess"))
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--freeze-sha256")
    a=p.parse_args()
    preflight()
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=sha256(_json_bytes([closure((Path(__file__).stem,)),SOURCE_SHA,np.__version__,DATES])).hexdigest()
    keys=[(t,h) for t in TARGETS for h in HORIZONS]
    freeze=a.state/"regime-freeze.json"
    if a.mode=="screen":
        data=tape(a.input,TIMES[-2])
        panel=matrix(data)
        finalists={}
        league={}
        profiles={}
        for target,horizon in keys:
            key=f"{target}/{horizon}"
            case=a.state/f"regime-{target}-{horizon}.json"
            if not case.exists():
                rows=one_case(data,panel,horizon,target,assessment=False)
                _new_file(case,_json_bytes({"binding":binding,"key":key,"rows":rows}))
            saved=json.loads(case.read_bytes())
            if saved["binding"]!=binding or saved["key"]!=key or len(saved["rows"])!=200:
                raise ValueError("checkpoint mismatch")
            rows=saved["rows"]
            for row in rows:
                profiles.setdefault(tuple(row["id"]),[]).append(row["profile"])
            inverse={}
            for row in rows:
                inverse.setdefault(row["profile"],row)
            distinct=list(inverse.values())
            finalists[key]=[r["id"] for r in distinct if r["passes"]][:2]
            league[key]={"top_distinct":distinct[:20],"distinct_count":len(distinct),
                         "passed":sum(row["passes"] for row in rows)}
        record=_json_bytes({"binding":binding,"finalists":finalists,"development":league,
                            "distinct_cross_case":len(set(map(tuple,profiles.values())))})
        _new_file(freeze,record)
        print(sha256(record).hexdigest())
    else:
        record=json.loads(_pinned(freeze,a.freeze_sha256,2_000_000))
        out=a.state/"regime-assessment.json"
        if record["binding"]!=binding or out.exists():
            raise ValueError("assessment already written or incompatible freeze")
        data=tape(a.input,TIMES[-1])
        panel=matrix(data)
        result={f"{target}/{horizon}":one_case(data,panel,horizon,target,assessment=True,
                finalists=record["finalists"][f"{target}/{horizon}"]) for target,horizon in keys}
        _new_file(out,_json_bytes({"binding":binding,"freeze_sha256":a.freeze_sha256,"results":result}))
        print(out)


if __name__=="__main__":
    main()
