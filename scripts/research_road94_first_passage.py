"""Checksum-bound dynamic contract-price and delayed first-passage research replay."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha1, sha256
import json
from pathlib import Path
import re

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_dynamic_flip import QUANTILES, band
from research_road90_lead_gate import Binary, MODELED_PIPELINE_S
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_reversal_events import HORIZONS as FLIP_HORIZONS, Point, reversals
from research_sledgehammer_cohort import Registry

SOURCE = "CronosVirus00/polymarket-BTC5min-database"
REVISION = "734d6bbbb2f2b596b6ef0f9957a4ea9bb7d4bf0d"
MARKET_FILE = re.compile(r"market_data/btc-updown-5m-(\d{10})_(\d{10})\.parquet\Z")
HORIZONS = (15, 30, 60, 120, 180, 240, 300)
DELAYS = (3, 5, 10, 15)
CAP = .70
MIN_EDGE = .05
STOP = .05
MAX_QUOTE_AGE = 3
SELECT_RATES = (.05, .10, .20)
PRICE_FEATURES = slice(0, 4)
TARGET_QUANTILE = QUANTILES.index(.60)
FEE_SCENARIOS = (0., .01, .02)


@dataclass(frozen=True)
class Decision:
    market: int
    token: str
    second: int
    features: tuple
    quotes: np.ndarray
    segment: np.ndarray
    onset: float | None

    @property
    def ask(self):
        return self.features[1]


def manifest(root, expected):
    data = json.loads(_pinned(root / "inputs.json", expected, 160_000))
    grouped = defaultdict(list)
    total = 0
    if data["source"] != SOURCE or data["revision"] != REVISION:
        raise ValueError("unknown public archive revision")
    seen = set()
    for item in data["files"]:
        result = MARKET_FILE.fullmatch(item["path"])
        if not result or item["path"] in seen or type(item["size"]) is not int or not 0 < item["size"] <= 1_000_000:
            raise ValueError("invalid market archive name or size")
        seen.add(item["path"])
        total += item["size"]
        grouped[int(result[1])].append(item)
    markets = sorted(grouped)
    if len(markets) != 50 or total > 120_000_000 or any(t % 300 for t in markets):
        raise ValueError("wrong cohort size or clock")
    guard_cohort(Registry(expected, {"public_first_passage": (markets[0], markets[-1] + 300)}, 0))
    return [(key, grouped[key]) for key in markets]


def level_sizes(values, *, descending):
    levels = {}
    for entry in json.loads(values):
        price, size = float(entry["price"]), float(entry["size"])
        if not np.isfinite(price + size) or not 0 < price < 1 or size < 0:
            raise ValueError("invalid book price or size")
        if price in levels:
            raise ValueError("duplicate snapshot level")
        if size:
            levels[price] = size
    return sorted(levels.items(), reverse=descending)


def quote_grid(rows, opening):
    """Use the later of collector and provider clocks and enforce market-local freshness."""
    tokens = defaultdict(list)
    for row in rows:
        if row["slug"] != f"btc-updown-5m-{opening}":
            raise ValueError("unexpected archive market")
        raw = json.loads(row["raw_data"])
        if row["asset_id"] != raw["asset_id"]:
            raise ValueError("archive asset identity mismatch")
        local, event = float(row["timestamp"]), int(raw["timestamp"]) / 1000
        if not np.isfinite(local) or abs(local - event) > 3:
            continue
        effective = max(local, event) - opening
        if not 0 <= effective < 300:
            continue
        bids = level_sizes(row["bids"], descending=True)
        asks = level_sizes(row["asks"], descending=False)
        if bids and asks and 0 < bids[0][0] < asks[0][0] < 1 and min(bids[0][1], asks[0][1]) >= 1:
            item = (bids[0][0], asks[0][0], bids[0][1], asks[0][1],
                    sum(size for _, size in bids[:3]), sum(size for _, size in asks[:3]), effective)
        else:
            item = (np.nan,)*6 + (effective,)
        tokens[row["asset_id"]].append(item)

    for token, track in sorted(tokens.items()):
        data = np.array(sorted(track, key=lambda row: row[-1]))
        ts = data[:, -1]
        index = np.searchsorted(ts, np.arange(300), side="right") - 1
        fresh = (index >= 0) & (np.arange(300) - ts[np.maximum(index, 0)] <= MAX_QUOTE_AGE)
        grid = np.full((300, 7), np.nan)
        grid[fresh] = data[index[fresh]]
        yield token, grid


def decisions(root, selection):
    import pyarrow.parquet as pq

    result = []
    supports = Counter()
    for opening, files in selection:
        rows = []
        for f in files:
            path = root / "books" / Path(f["path"]).name
            if path.is_symlink() or path.stat().st_size != f["size"]:
                raise ValueError("wrong archive path or size")
            raw = path.read_bytes()
            if sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() != f["sha"]:
                raise ValueError("archive Git blob mismatch")
            parquet = pq.ParquetFile(path)
            if parquet.metadata.num_rows > 500:
                raise ValueError("unexpected snapshot batch size")
            rows.extend(parquet.read(columns=["timestamp","slug","asset_id","bids","asks","raw_data"]).to_pylist())
        tokens = list(quote_grid(rows, opening))
        if len(tokens) > 2:
            raise ValueError("market contains more than two token books")
        supports[len(tokens)] += 1
        for token, grid in tokens:
            valid = np.isfinite(grid[:,0])
            serial = np.cumsum(~valid)
            segments = np.where(valid,serial,-1)
            events = {}
            for part in sorted(set(segments) - {-1}):
                points = [Point(float(i),float(grid[i,6]),*grid[i,:4]) for i in np.flatnonzero(segments==part)]
                events[part] = reversals(points)
            for second in range(30,290,5):
                part = segments[second]
                if part < 0 or segments[second-30] != part:
                    continue
                bid,ask,bsize,asize,bd,ad,_ = grid[second]
                old = grid[second-30:second+1]
                momentum = bid-old[-6,0]
                features = (bid,ask,ask-bid,(300-second)/300,
                            momentum,bid-old[0,0],momentum-(bid-old[0,0])/6,
                            np.std(np.diff(old[:,0])),bid-np.min(old[:,0]),np.max(old[:,0])-bid,
                            (bsize-asize)/(bsize+asize),(bd-ad)/(bd+ad),
                            (ask*bsize+bid*asize)/(bsize+asize)-(bid+ask)/2,
                            np.log1p(bd)-np.log1p(old[-11,4]),
                            np.log1p(ad)-np.log1p(old[-11,5]))
                current = events[part]
                underway = any(e.onset <= second < e.confirmed + 15 for e in current)
                onset = next((e.onset for e in current if e.onset>second),None) if not underway else None
                # Separate the label from the feature vector and from any price-model selection.
                result.append(Decision(opening,token,second,features,grid,segments,onset))
    return result, dict(supports)


def continuous_path(row,horizon):
    end=row.second+horizon
    if end>=len(row.segment) or row.segment[end]!=row.segment[row.second]:
        return None
    return row.quotes[row.second+1:end+1,0]


def delayed_replay(row,target,horizon,delay):
    """Freeze the target; require new displayed quotes at both modeled arrivals."""
    cutoff=row.second+horizon
    if cutoff>=len(row.segment) or row.ask>CAP or target-row.ask<MIN_EDGE-1e-9:
        return "ineligible", None, None
    start=row.second+MODELED_PIPELINE_S+delay
    if start>=cutoff:
        return "ineligible", None, None
    grid=row.quotes
    seg=row.segment[row.second]
    # Later reappearance outside the starting contiguous segment cannot establish a fill.
    def fresh(t,arrival):
        return row.segment[t]==seg and arrival<=grid[t,6]<=t
    candidates=[t for t in range(start,min(start+5,cutoff)) if fresh(t,start)]
    entry=next((t for t in candidates if grid[t,1]<=row.ask),None)
    if entry is None:
        if row.segment[min(start+4,cutoff-1)]!=seg or not candidates:
            return "entry_unobserved",None,None
        return "missed_entry",0.,None
    paid=grid[entry,1]
    for t in range(entry+1,cutoff+1):
        if row.segment[t]!=seg:
            return "exit_unobserved",None,None
        observed_bid=grid[t,0]
        if observed_bid <= paid-STOP or observed_bid >= target:
            arrival=t+delay
            if arrival>cutoff:
                break
            exit_at=next((j for j in range(arrival,min(arrival+5,cutoff+1)) if fresh(j,arrival)),None)
            if exit_at is None:
                return "exit_unobserved",None,None
            price=grid[exit_at,0]
            status = "target_hit" if observed_bid>=target and price>=target else (
                "target_lost_during_delay" if observed_bid>=target else "stop")
            return status,float(price-paid),exit_at-row.second
    if row.segment[cutoff]!=seg or grid[cutoff,6]<cutoff-MAX_QUOTE_AGE:
        return "exit_unobserved",None,None
    # The deadline liquidation clock was scheduled at decision time.
    return "deadline",float(grid[cutoff,0]-paid),horizon


def eligible(rows,h):
    return [r for r in rows if r.second+h < 300]


def price_predictions(train, rows, h):
    """Learn all quantiles for peak, minimum, terminal bids using fit markets only."""
    from sklearn.ensemble import HistGradientBoostingRegressor

    paths=[(r,continuous_path(r,h)) for r in train]
    support=[(r,future) for r,future in paths if future is not None]
    if len(support)<80 or len({r.market for r,_ in support})<8 or not rows:
        return {}, None
    x=np.asarray([r.features for r,_ in support])
    score=np.asarray([r.features for r in rows])
    baseline={}
    model={}
    for label, function in (("peak",np.max),("minimum",np.min),("terminal",lambda v:v[-1])):
        residual=np.array([function(v)-r.features[0] for r,v in support])
        q=np.quantile(residual,QUANTILES)
        baseline[label]=np.clip(score[:,0,None]+q,0.,1.)
        columns=[]
        for quantile in QUANTILES:
            fit=HistGradientBoostingRegressor(loss="quantile",quantile=quantile,max_iter=45,max_leaf_nodes=7,
                   min_samples_leaf=25,l2_regularization=1.,early_stopping=False,random_state=90251)
            fit.fit(x,residual)
            columns.append(fit.predict(score))
        model[label]=np.clip(score[:,0,None]+np.sort(np.column_stack(columns),axis=1),0.,1.)
    return {"pooled":baseline,"book":model}, {"resolved_rows":len(support),"markets":len({r.market for r,_ in support})}


def fit_probabilities(rows,target,h):
    x=np.array([(*r.features, t-r.ask) for r,t in zip(rows,target,strict=True)])
    outcome=np.array([1 if status=="target_hit" else -1 if net is None else 0
                      for status,net,_ in (delayed_replay(r,t,h,5) for r,t in zip(rows,target,strict=True))])
    common=x[:,[0,1,2,3,-1]]
    price=Binary(common,outcome)
    book=Binary(x,outcome)
    return {"quote":price,"book":book},x,outcome


def predict_probability(heads,rows,target):
    x=np.array([(*r.features,t-r.ask) for r,t in zip(rows,target,strict=True)])
    return {"quote":heads["quote"].score(x[:,[0,1,2,3,-1]]),"book":heads["book"].score(x)}


def first_per_market(rows,mask):
    used=set()
    result=[]
    order=sorted(np.flatnonzero(mask),key=lambda i:(rows[i].market,rows[i].second,rows[i].token))
    for i in order:
        row=rows[i]
        if row.market not in used:
            result.append(i)
            used.add(row.market)
    return result


def execution_report(rows,targets,h,chosen):
    report={}
    for delay in DELAYS:
        results=[delayed_replay(rows[i],targets[i],h,delay) for i in chosen]
        counts=Counter(s for s,_,_ in results)
        known=[net for _,net,_ in results if net is not None]
        actual=[net for status,net,_ in results if net is not None and status!="missed_entry"]
        when=[elapsed for status,_,elapsed in results if status=="target_hit"]
        precision_interval=None
        if results:
            from scipy.stats import beta

            count=len(results)
            hits=counts["target_hit"]
            precision_interval=[float(beta.ppf(.025,hits,count-hits+1)) if hits else 0.,
                                float(beta.ppf(.975,hits+1,count-hits)) if hits<count else 1.]
        report[delay]={"counts":dict(counts),"warnings":len(results),"resolved":len(known),
            "target_hit_precision_all_attempts":counts["target_hit"]/len(results) if results else None,
            "precision_unadjusted_exact_interval_diagnostic":precision_interval,
            "time_to_target_median_s":float(np.median(when)) if when else None,
            "mean_gross_per_observed_opportunity":float(np.mean(known)) if known else None,
            "fee_sensitivity_per_observed_opportunity":{str(f):float((sum(actual)-f*len(actual))/len(known))
                                                        if known else None for f in FEE_SCENARIOS},
            "worst_case_fee_sensitivity_per_attempt":{str(f):float(
                (sum(actual)-f*len(actual)-sum(rows[i].ask+f for i,(_,net,_) in zip(chosen,results) if net is None))
                /len(results)) if results else None for f in FEE_SCENARIOS}}
    return report


def path_report(rows,h,forecasts):
    observed=[(i,path) for i,row in enumerate(rows) if (path:=continuous_path(row,h)) is not None]
    output={"opportunities":len(rows),"observed":len(observed),"markets":len({rows[i].market for i,_ in observed})}
    if not observed:
        return output
    idx=[i for i,_ in observed]
    for label, fn in (("peak",np.max),("terminal",lambda p:p[-1]),("minimum",np.min)):
        truth=np.asarray([fn(path) for _,path in observed])
        anchor=np.array([rows[i].features[0] for i in idx])
        output[label]={"persistence_mae":float(np.abs(anchor-truth).mean())}
        for family, forecast in forecasts.items():
            values=forecast[label][idx]
            delta=truth[:,None]-values
            output[label][family]={
                "q60_mae":float(np.abs(delta[:,TARGET_QUANTILE]).mean()),
                "pinball":np.maximum(np.array(QUANTILES)*delta,(np.array(QUANTILES)-1)*delta).mean(axis=0).tolist(),
                "q10_q90_coverage":float(np.mean((truth>=values[:,0])&(truth<=values[:,-1])))}
    return output


def viable(rows,targets):
    return np.array([(0<r.ask<=CAP) and target-r.ask>=MIN_EDGE-1e-9 for r,target in zip(rows,targets,strict=True)])


def flip_capacity(rows):
    report={}
    for h in FLIP_HORIZONS:
        counts=Counter()
        for row in rows:
            if row.second+h>=300:
                continue
            counts["decisions"]+=1
            if row.onset is None or not row.second<row.onset<=row.second+h:
                continue
            counts["future_rebound"]+=1
            if row.onset-row.second>=10:
                counts["raw_lead_10"]+=1
                for delay in DELAYS:
                    arrival=row.second+MODELED_PIPELINE_S+delay
                    if any(row.segment[t]==row.segment[row.second] and row.quotes[t,6]>=arrival
                           and row.quotes[t,1]<=row.ask for t in range(arrival,min(int(row.onset),arrival+5))):
                        counts[f"retained_ask_after_{delay}"]+=1
                        if row.ask<.10:
                            counts[f"sub10_retained_ask_after_{delay}"]+=1
        report[h]=dict(counts)
    return report


def flip_label(row,h):
    if row.second+h>=300:
        return -1
    onset=row.onset
    if onset is not None and row.second<onset<=row.second+h:
        if onset-row.second<10:
            return 0
        arrival=row.second+MODELED_PIPELINE_S+5
        return int(any(row.segment[t]==row.segment[row.second]
                       and row.quotes[t,6]>=arrival and row.quotes[t,1]<=row.ask
                       for t in range(arrival,min(int(onset),arrival+5))))
    check=row.second+h+10
    return 0 if check<300 and row.segment[check]==row.segment[row.second] else -1


def flip_comparison(fit,eval_rows,freeze=None):
    """Compare delay-aware reversal hazards against a simple quote baseline."""
    results={}
    for h in FLIP_HORIZONS:
        trained=eligible(fit,h)
        evaluated=eligible(eval_rows,h)
        if not trained or not evaluated:
            continue
        y=np.array([flip_label(row,h) for row in trained])
        te=np.array([flip_label(row,h) for row in evaluated])
        known=te>=0
        result={"opportunities":len(te),"unresolved":int((~known).sum()),
                "fit_positive":int((y==1).sum()),"observed_markets":len({r.market for i,r in enumerate(evaluated) if known[i]}),
                "positive_rows":int((te==1).sum()),"models":{}}
        results[h]=result
        for name,columns in (("quote",PRICE_FEATURES),("book",slice(None))):
            x=np.asarray([row.features for row in trained])[:,columns]
            xt=np.asarray([row.features for row in evaluated])[:,columns]
            binary=Binary(x,y)
            if binary.model is None or not known.any():
                continue
            probs=binary.score(xt)
            if freeze is None:
                threshold=float(np.quantile(binary.score(x),.90))
            else:
                registered=freeze.get(str(h),{}).get("models",{}).get(name)
                if registered is None:
                    continue
                threshold=registered["threshold"]
            chosen=first_per_market(evaluated, np.array([row.ask<=CAP for row in evaluated]) & (probs>=threshold))
            have={(row.market,row.token,row.onset) for row,label in zip(evaluated,te,strict=True) if label==1}
            detected={(evaluated[i].market,evaluated[i].token,evaluated[i].onset) for i in chosen if te[i]==1}
            qualified=len(detected)
            result["models"][name]={"threshold":threshold,"calls":len(chosen),"correct":qualified,
                "false_or_unusable":int(sum(te[i]==0 for i in chosen)),"unresolved_calls":int(sum(te[i]<0 for i in chosen)),
                "lead_median_s":float(np.median([evaluated[i].onset-evaluated[i].second for i in chosen if te[i]==1]))
                                if qualified else None,
                "eligible_events":len(have),"missed_events":len(have-detected),
                "precision_all_calls":qualified/len(chosen) if chosen else None,
                "recall":qualified/len(have) if have else None,
                "coverage_markets":len(chosen)/len({row.market for row in evaluated}),
                "resolved_brier":float(np.mean((probs[known]-te[known])**2))}
    return results


def main():
    from sklearn import __version__ as sklearn_version

    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("freeze","assess"))
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--manifest-sha256",required=True)
    p.add_argument("--state",type=Path,required=True)
    p.add_argument("--freeze-sha256")
    a=p.parse_args()
    preflight()
    markets=manifest(a.input,a.manifest_sha256)
    a.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=sha256(_json_bytes([closure((Path(__file__).stem,)),a.manifest_sha256,np.__version__,sklearn_version])).hexdigest()
    freeze=a.state/"passage-freeze.json"
    assess=a.mode=="assess"
    if assess:
        frozen=json.loads(_pinned(freeze,a.freeze_sha256,2_000_000))
        out=a.state/"passage-assessment.json"
        if frozen["binding"]!=binding or out.exists():
            raise ValueError("existing assessment or incompatible freeze")
        select=markets[35:]
    else:
        if freeze.exists():
            raise FileExistsError(freeze)
        select=markets[25:35]
    fit,fit_books=decisions(a.input,markets[:16])
    hazard,hazard_books=decisions(a.input,markets[16:25])
    evaluation,books=decisions(a.input,select)
    results={}
    for h in HORIZONS:
        price_train=eligible(fit,h)
        train=eligible(hazard,h)
        rows=eligible(evaluation,h)
        forecasts,support=price_predictions(price_train,train+rows,h)
        if not forecasts:
            results[h]={"status":"INSUFFICIENT_PATH_SUPPORT","forecast_opportunities":len(rows)}
            continue
        n=len(train)
        train_target=forecasts["book"]["peak"][:n,TARGET_QUANTILE]
        testing={key:{label:v[n:] for label,v in family.items()} for key,family in forecasts.items()}
        target=testing["book"]["peak"][:,TARGET_QUANTILE]
        heads,_,labels=fit_probabilities(train,train_target,h)
        evaluation_p=predict_probability(heads,rows,target)
        train_p=predict_probability(heads,train,train_target)
        mask=viable(rows,target)
        cases={}
        thresholds={}
        if assess:
            settings=frozen["results"][str(h)]
            if "thresholds" not in settings:
                continue
            thresholds=settings["thresholds"]
        else:
            for family, scores in train_p.items():
                active=scores[viable(train,train_target)]
                if len(active):
                    thresholds[family]={str(q):float(np.quantile(active,1-q)) for q in SELECT_RATES}
        for family,cuts in thresholds.items():
            for rate,cut in cuts.items():
                chosen=first_per_market(rows,mask&(evaluation_p[family]>=cut))
                cases[f"{family}/{rate}"]=execution_report(rows,target,h,chosen)
        observed_status=[delayed_replay(row,t,h,5) for row,t in zip(rows,target,strict=True)]
        resolved=np.array([net is not None and status!="ineligible" for status,net,_ in observed_status])
        truth=np.array([status=="target_hit" for status,_,_ in observed_status])
        matched={key:float(np.mean((v[resolved]-truth[resolved])**2)) if resolved.any() else None
                 for key,v in evaluation_p.items()}
        results[h]={"training":support,"path":path_report(rows,h,testing),
                    "fit_reachable_labels":{"positive":int((labels==1).sum()),"negative":int((labels==0).sum())},
                    "probability_head_learned":{k:v.model is not None for k,v in heads.items()},
                    "thresholds":thresholds,"execution_cases":cases,"brier_resolved_same_target":matched,
                    "resolved_same_target":int(resolved.sum()),"opportunity_markets":len({r.market for r in rows}),
                    "appreciation_bands_cents":{b:int(np.sum((target-np.array([r.ask for r in rows]))>=b/100))
                                                for b in (5,10,15,20,30,40,50)},
                    "relative_appreciation_bands":{b:int(np.sum(target>=np.array([r.ask for r in rows])*(1+b/100)))
                                                 for b in (25,50,100,200,300)},
                    "decision_ask_bands":dict(Counter(band(r.ask) for r in rows))}
    payload={"binding":binding,"scope":"public_polymarket_5m_quote_replay",
             "split":{"price_fit":16,"reachability_fit":9,"evaluation":len(select)},
             "book_counts_price_fit":fit_books,"book_counts_reachability_fit":hazard_books,"book_counts_evaluation":books,
             "raw_flip_capacity":flip_capacity(evaluation),
             "flip":flip_comparison(fit+hazard,evaluation,frozen["flip"] if assess else None),
             "results":results,"frozen_sha256":a.freeze_sha256}
    raw=_json_bytes(payload)
    _new_file(out if assess else freeze,raw)
    print(sha256(raw).hexdigest())


if __name__=="__main__":
    main()
