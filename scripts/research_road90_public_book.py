"""One-day, event-clock BTC contract study using a pinned public Polymarket archive."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_dynamic_flip import QUANTILES
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_reversal_events import CONFIRM_S, HORIZONS, Point, reversals
from research_sledgehammer_cohort import Registry

SOURCE = "marketlenstrade/polymarket-historical-data"
REVISION = "0cc65bb11752c40fe56779bed45a1909e7d40531"
MANIFEST_SHA = "89724bd32438fda790c1fed3439aefdd934dd6e264a46c1841531c86a5ab28c1"
DAY = 1781481600
CUTS = (.05, .10, .20)
GROUPS = {
    "quote": (0, 1, 2, 3),
    "momentum": (0, 1, 2, 3, 4, 5, 6),
    "momentum_exhaustion": (0, 1, 2, 3, 4, 6, 7, 8),
    "failed_breakout": (0, 1, 2, 3, 7, 8, 9, 10),
    "range_regime": (0, 1, 2, 3, 4, 11, 12),
    "book_imbalance": (0, 1, 2, 3, 13, 14, 15),
    "book_changes": (0, 1, 2, 3, 15, 16, 17),
    "trade_pressure": (0, 1, 2, 3, 18, 19, 20),
    "pressure_response": (0, 1, 2, 3, 4, 18, 19, 21, 22),
    "venue_reference": (0, 1, 2, 3, 23, 24),
    "cross_disagreement": (0, 1, 2, 3, 4, 23, 24, 25),
    "quote_book_trade": tuple(range(23)),
    "combined_linear": tuple(range(26)),
    "combined_tree": tuple(range(26)),
}
PRICE_HORIZONS = (60, 120, 180, 240, 300)
MAX_AGE_MS = 3000
DELAYS = (3, 5, 10, 15)


@dataclass
class Market:
    number: int
    features: np.ndarray
    t: np.ndarray
    ask: np.ndarray
    ask_size: np.ndarray
    bid: np.ndarray
    origin: np.ndarray
    segment: np.ndarray
    events: tuple


def pinned_binary(path, digest, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("untrusted archive path or size")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("archive digest mismatch")


def level(price, size):
    p, q = float(price), float(size)
    if not np.isfinite(p + q) or not 0 < p < 1 or q < 0:
        raise ValueError("bad book level")
    return p, q


def book_grid(events, opening_ms):
    """One event-time observation per second, retaining original book clock and reseeds."""
    # bid, ask, bid size, ask size, summed bids/asks, source offset, generation, directional and total volume
    grid = np.full((900, 10), np.nan)
    flow = np.zeros((900, 2))
    bids, asks, seen = {}, {}, set()
    generation, clock, cursor = 0, -10**9, 0
    event_times = [row["t"] for row in events]
    if any(type(t) is not int for t in event_times) or any(u > v for u, v in zip(event_times, event_times[1:])):
        raise ValueError("unordered archived events")
    for sec in range(900):
        now = opening_ms + sec * 1000
        while cursor < len(events) and events[cursor]["t"] <= now:
            event = events[cursor]
            cursor += 1
            kind, clock_ms = event["event_type"], event["t"]
            if kind == "snapshot":
                # Validate both books before accepting a fresh snapshot.
                bids, asks = ({p: q for p, q in (level(x["price"], x["size"]) for x in json.loads(event[k])) if q}
                              for k in ("bids", "asks"))
                generation += int(bool(event["is_reseed"]))
                clock = clock_ms
            elif kind == "delta":
                if event["side"] not in ("BUY", "SELL"):
                    raise ValueError("unknown book side")
                price, size = level(event["price"], event["size"])
                book = bids if event["side"] == "BUY" else asks
                if size:
                    book[price] = size
                else:
                    book.pop(price, None)
                clock = clock_ms
            elif kind == "trade" and clock_ms >= opening_ms:
                trade_id, direction = event["trade_id"], event["side"]
                if not trade_id or direction not in ("BUY", "SELL"):
                    raise ValueError("unverifiable trade direction or identity")
                price, quantity = level(event["price"], event["size"])
                key = trade_id, clock_ms, price, quantity, direction
                if key not in seen:
                    seen.add(key)
                    flow[sec, 0] += quantity if direction == "BUY" else -quantity
                    flow[sec, 1] += quantity
        if bids and asks and now - clock <= MAX_AGE_MS:
            best_bid, best_ask = max(bids), min(asks)
            if best_bid < best_ask and min(bids[best_bid], asks[best_ask]) >= 1:
                grid[sec, :8] = (best_bid, best_ask, bids[best_bid], asks[best_ask],
                                 sum(bids[p] for p in sorted(bids, reverse=True)[:3]),
                                 sum(asks[p] for p in sorted(asks)[:3]), (clock-opening_ms)/1000, generation)
    grid[:, 8:] = flow
    return grid


def panel(grid, second_reference, number):
    valid = np.isfinite(grid[:, 0])
    segment = np.full(len(grid), -1, dtype=int)
    events = []
    current = []
    serial = 0
    for t, q in enumerate(grid):
        if current and (not valid[t] or grid[current[-1], 7] != q[7]):
            points = [Point(float(i), float(grid[i, 6]), *grid[i, [0, 1, 2, 3]]) for i in current]
            events.extend((serial, event.onset, event.confirmed) for event in reversals(points))
            current.clear()
            serial += 1
        if valid[t]:
            segment[t] = serial
            current.append(t)
    if current:
        points = [Point(float(i), float(grid[i, 6]), *grid[i, [0, 1, 2, 3]]) for i in current]
        events.extend((serial, event.onset, event.confirmed) for event in reversals(points))
    rows, times = [], []
    for t in range(30, 895, 5):
        if segment[t] < 0 or segment[t-30] != segment[t] or not np.all(second_reference[[t-30,t-10,t]] > 0):
            continue
        q, past = grid[t], grid[t-30:t+1]
        bid, ask, bsz, asz, bd, ad = q[:6]
        px = past[:, 0]
        d5, d10, d30 = bid-px[-6], bid-px[-11], bid-px[0]
        p10 = past[-10:, 8].sum()/(1+past[-10:, 9].sum())
        p30 = past[:, 8].sum()/(1+past[:, 9].sum())
        r10 = np.log(second_reference[t]/second_reference[t-10])
        r30 = np.log(second_reference[t]/second_reference[t-30])
        mid = (bid+ask)/2
        rows.append((bid, ask, ask-bid, (900-t)/900, d5, d10, d30, d5-d30/6,
                     bid-np.min(px), np.max(px)-bid, bid-np.min(px[:-5]),
                     np.std(np.diff(px)), np.std(np.diff(px[-11:])),
                     (bsz-asz)/(bsz+asz), (bd-ad)/(bd+ad), (ask*bsz+bid*asz)/(asz+bsz)-mid,
                     np.log1p(bd)-np.log1p(past[-11, 4]), np.log1p(ad)-np.log1p(past[-11, 5]),
                     p10, p30, np.log1p(past[-10:, 9].sum()), p10-p30, p10*d10, r10, r30,
                     float(np.sign(d10) != np.sign(r10))))
        times.append(t)
    return Market(number,np.asarray(rows).reshape(-1,26),np.asarray(times,dtype=int),
                  grid[:,1],grid[:,3],grid[:,0],grid[:,6],segment,tuple(events))


def phase(root, manifest, selected):
    import pyarrow.parquet as pq

    reference_path = root / "reference-BTC.parquet"
    pinned_binary(reference_path, manifest["reference_sha256"], 6_000_000)
    left, right = (DAY + selected[0]*900 - 4)*1000, (DAY + (selected[-1]+1)*900)*1000
    ref = pq.read_table(reference_path, columns=["timestamp", "price"],
                        filters=[("timestamp", ">=", left), ("timestamp", "<", right)])
    stamps = ref["timestamp"].to_numpy()
    prices = np.asarray(ref["price"].to_pylist(),dtype=float)
    if not len(stamps) or np.any(np.diff(stamps) < 0) or not np.all(np.isfinite(prices) & (prices > 0)):
        raise ValueError("invalid reference tape")
    markets = []
    for number in selected:
        m = manifest["markets"][number]
        path = root / m["name"]
        pinned_binary(path, m["sha256"], 2_000_000)
        source = pq.ParquetFile(path)
        if source.metadata.num_rows > 150_000:
            raise ValueError("market row limit exceeded")
        t0 = (DAY+number*900)*1000
        t = t0+np.arange(900)*1000
        indices = np.searchsorted(stamps,t,side="right")-1
        recent = (indices>=0)&(t-stamps[indices]<=3000)
        reference = np.where(recent,prices[indices],np.nan)
        data = book_grid(source.read().to_pylist(),t0)
        markets.append(panel(data,reference,number))
    return markets


def design(markets, horizon, *, label):
    features, rows, labels = [], [], []
    for market in markets:
        for i, t in enumerate(market.t):
            end = t+horizon
            if end>=900 or market.segment[t]<0:
                continue
            if label=="flip":
                events = [(onset, confirmed) for serial,onset,confirmed in market.events if serial==market.segment[t]]
                developing = any(onset <= t < confirmed + 15 for onset,confirmed in events)
                future = next((onset for onset,_ in events if t<onset<=end),None)
                if developing:
                    y = 0
                elif future is not None:
                    y = 1
                else:
                    y = 0 if end+CONFIRM_S<900 and market.segment[end+CONFIRM_S]==market.segment[t] else -1
            else:
                future = None
                if market.segment[end]!=market.segment[t]:
                    y = np.nan
                elif label=="peak":
                    y = float(np.max(market.bid[t+1:end+1]))
                elif label=="terminal":
                    y = float(market.bid[end])
                else:
                    y = float(np.min(market.bid[t+1:end+1]))
            rows.append((market,int(t),future))
            features.append(market.features[i])
            labels.append(y)
    return np.asarray(features).reshape(-1,26),np.asarray(labels),rows


def classifier(x,y,kind):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    model = HistGradientBoostingClassifier(max_iter=45,max_leaf_nodes=7,min_samples_leaf=60,
        l2_regularization=4.,early_stopping=False,random_state=90242) if kind=="combined_tree" else make_pipeline(
        StandardScaler(),LogisticRegression(C=.25,max_iter=300))
    return model.fit(x[y>=0],y[y>=0])


def paired(loss, market_ids, comparisons):
    ids = np.unique(market_ids)
    if len(ids) < 20:
        return None
    groups = np.asarray([np.mean(loss[market_ids==i]) for i in ids])
    # Contiguous four-market blocks. One day is still an exploratory regime.
    blocks = np.array_split(groups, (len(groups)+3)//4)
    rng = np.random.default_rng(90242)
    draws = rng.integers(len(blocks),size=(12000,len(blocks)))
    sums = np.asarray([g.sum() for g in blocks])
    sizes = np.asarray([len(g) for g in blocks])
    results = sums[draws].sum(axis=1)/sizes[draws].sum(axis=1)
    alpha=.05/(2*max(1,comparisons))
    return {"markets": len(ids),"blocks":len(blocks),"mean":float(groups.mean()),
            "corrected_95pct":np.quantile(results,[alpha,1-alpha]).tolist()}


def score_warning(p, y, rows, threshold, include):
    hits = set()
    leads = []
    counts, usable = Counter(), Counter()
    eligible = {(m.number, onset) for i, (m,_,onset) in enumerate(rows) if y[i]==1 and include[i]}
    for i,(market,t,onset) in enumerate(rows):
        if not include[i] or p[i] < threshold:
            continue
        if y[i] == -1:
            counts["unresolved"]+=1
        elif y[i]==0:
            counts["false_or_late"]+=1
        elif (market.number,onset) in hits:
            counts["repeat"]+=1
        else:
            counts["correct_distinct"]+=1
            hits.add((market.number,onset))
            leads.append(onset-t)
            for delay in DELAYS:
                start=t+delay
                for s in range(start,min(int(onset),start+5)):
                    if (market.segment[s]==market.segment[t] and market.origin[s]>=start
                            and market.ask[s]<=market.ask[t] and market.ask_size[s]>=1):
                        usable[delay]+=1
                        break
    calls=sum(counts.values())
    return {"decisions":int(include.sum()),"market_count":len({m.number for j,(m,_,_) in enumerate(rows) if include[j]}),
            "unique_events":len(eligible),"missed_events":len(eligible-hits),"counts":dict(counts),
            "coverage":calls/int(include.sum()) if include.any() else None,
            "precision_including_repeat_and_unknown":len(hits)/calls if calls else None,
            "recall":len(hits)/len(eligible) if eligible else None,"lead_median_s":float(np.median(leads)) if leads else None,
            "fresh_ask_before_onset_at_delay":{d:usable[d] for d in DELAYS}}


def features_id(rows):
    return np.array([m.number for m,_,_ in rows])


def flip(fit, evaluated, horizon, frozen=None):
    x,y,fit_rows=design(fit,horizon,label="flip")
    xt,yt,rows=design(evaluated,horizon,label="flip")
    known=yt>=0
    # This gate admits exploratory one-day fits, with a separate market-support
    # requirement so repeated decisions cannot supply the class count alone.
    fit_ids=features_id(fit_rows)
    if (min((y==0).sum(),(y==1).sum(),known.sum())<25
        or min(len(set(fit_ids[y==c])) for c in (0,1))<8):
        return []
    active=list(GROUPS) if frozen is None else list(dict.fromkeys(["quote", *(r["family"] for r in frozen)]))
    predictions={}
    for name in active:
        cols=list(GROUPS[name])
        model=classifier(x[:,cols],y,name)
        predictions[name]=(model.predict_proba(x[:,cols])[:,1],model.predict_proba(xt[:,cols])[:,1])
    base=predictions["quote"][1]
    if frozen is None:
        specs=[{"family":family,"planned_rate":rate,"threshold":float(np.quantile(predictions[family][0],1-rate))}
               for family in active for rate in CUTS]
    else:
        specs=frozen
    result=[]
    for spec in specs:
        p=predictions[spec["family"]][1]
        cutoff=spec["threshold"]
        mask=(p>=cutoff).astype(np.uint8)
        stats=score_warning(p,yt,rows,cutoff,np.ones(len(rows),dtype=bool))
        low=np.array([m.ask[t]<.10 for m,t,_ in rows],dtype=bool)
        flipped=stats["counts"].get("correct_distinct",0)
        delta=((p[known]-yt[known])**2-(base[known]-yt[known])**2)
        row={**spec,"brier":float(np.mean((p[known]-yt[known])**2)),"delta_brier":float(delta.mean()),
             "all":stats,"cheap":score_warning(p,yt,rows,cutoff,low),
             "profile":hashlib.sha256(mask.tobytes()).hexdigest(),"resolved":int(known.sum()),
             "positive_rows":int((yt==1).sum()),"promotes":bool(delta.mean()<0 and flipped>=15 and stats["recall"]>=.05)}
        if frozen is not None:
            row["paired_brier"]=paired(delta,features_id(rows)[known],len(HORIZONS)*2)
        result.append(row)
    return result


def dynamic(fit, evaluated):
    """Six quantiles of executable-bid residuals, conditional on fit-only quote/momentum bins."""
    result={}
    for horizon in PRICE_HORIZONS:
        result[horizon]={}
        for label in ("peak","terminal","minimum"):
            x,y,_=design(fit,horizon,label=label)
            xt,yt,rows=design(evaluated,horizon,label=label)
            good=np.isfinite(y)
            valid=np.isfinite(yt)
            if not valid.any() or good.sum()<30:
                continue
            x,y=x[good],y[good]
            xt,yt=xt[valid],yt[valid]
            ids=features_id(rows)[valid]
            residual=y-x[:,0]
            raw=np.quantile(residual,QUANTILES)
            edges=np.unique(np.quantile(x[:,0],[.1,.3,.7,.9]))
            fit_band=np.searchsorted(edges,x[:,0])
            test_band=np.searchsorted(edges,xt[:,0])
            forecasts=np.repeat(raw[None,:],len(xt),axis=0)
            for price in range(len(edges)+1):
                for trend in (False,True):
                    selected=(fit_band==price)&((x[:,6]>=0)==trend)
                    target=(test_band==price)&((xt[:,6]>=0)==trend)
                    if selected.sum()>=30 and target.any():
                        forecasts[target]=np.quantile(residual[selected],QUANTILES)
            forecasts=np.clip(forecasts+xt[:,0,None],0,1)
            raw=np.clip(raw[None,:]+xt[:,0,None],0,1)
            delta=yt[:,None]-forecasts
            losses=np.maximum(np.asarray(QUANTILES)*delta,(np.asarray(QUANTILES)-1)*delta)
            middle=QUANTILES.index(.40)
            result[horizon][label]={"observed":int(valid.sum()),"unresolved":int((~valid).sum()),
                "markets":len(set(ids)),"pinball":losses.mean(axis=0).tolist(),
                "interval_10_to_90_coverage":float(np.mean((yt>=forecasts[:,0])&(yt<=forecasts[:,-1]))),
                "absolute_error_40th":float(np.mean(np.abs(delta[:,middle]))),
                "persistence_absolute_error":float(np.mean(np.abs(yt-xt[:,0]))),
                "against_unconditional_40th_absolute_error":paired(
                    np.abs(delta[:,middle])-np.abs(yt-raw[:,middle]),ids,len(PRICE_HORIZONS)*3)}
    return result


def prepare(root):
    raw=(root/"inputs.json").read_bytes()
    if len(raw)>128_000 or hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA:
        raise ValueError("public archive manifest mismatch")
    plan=json.loads(raw)
    guard_cohort(Registry(MANIFEST_SHA,{"public_contract_replay":(DAY,DAY+86400)},DAY))
    if (plan["source"]!=SOURCE or plan["rev"]!=REVISION or len(plan["markets"])!=96
            or len({m["market_id"] for m in plan["markets"]})!=96):
        raise ValueError("unrecognized dataset")
    for index,m in enumerate(plan["markets"]):
        if (m["name"]!=f"history-{m['market_id']}-compact.parquet"
            or int(datetime.fromisoformat(m["open_time"]).timestamp())!=DAY+index*900
            or int(datetime.fromisoformat(m["close_time"]).timestamp())!=DAY+(index+1)*900):
            raise ValueError("invalid market chronology")
    return plan


def main():
    from sklearn import __version__ as sklearn_version

    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("screen","assess"))
    parser.add_argument("--input",type=Path,required=True)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--freeze-sha256")
    args=parser.parse_args()
    preflight()
    manifest=prepare(args.input)
    args.state.mkdir(mode=0o700,parents=True,exist_ok=True)
    binding=hashlib.sha256(_json_bytes([closure((Path(__file__).stem,)),MANIFEST_SHA,np.__version__,sklearn_version])).hexdigest()
    freeze=args.state/"polymarket-freeze.json"
    if args.mode=="screen":
        if freeze.exists():
            raise FileExistsError(freeze)
        fit=phase(args.input,manifest,list(range(32)))
        validation=phase(args.input,manifest,list(range(32,64)))
        selected, results={},{}
        for h in HORIZONS:
            rows=sorted(flip(fit,validation,h),key=lambda row:(not row["promotes"],row["delta_brier"],
                       -row["all"]["counts"].get("correct_distinct",0),row["family"],row["planned_rate"]))
            chosen=[]
            seen=set()
            for row in rows:
                if row["promotes"] and row["family"] not in seen:
                    chosen.append({k:row[k] for k in ("family","planned_rate","threshold")})
                    seen.add(row["family"])
                if len(chosen)==2:
                    break
            selected[str(h)]=chosen
            results[str(h)]=rows
        record=_json_bytes({"binding":binding,"finalists":selected,"development":results,
                            "scope":"single_day_polymarket_up_token"})
        _new_file(freeze,record)
        print(hashlib.sha256(record).hexdigest())
    else:
        frozen=json.loads(_pinned(freeze,args.freeze_sha256,2_000_000))
        out=args.state/"polymarket-assessment.json"
        if frozen["binding"]!=binding or out.exists():
            raise ValueError("assessment already written or freeze differs")
        fit=phase(args.input,manifest,list(range(32)))
        assessment=phase(args.input,manifest,list(range(64,96)))
        flips={h:flip(fit,assessment,h,frozen["finalists"][str(h)])
               if frozen["finalists"][str(h)] else [] for h in HORIZONS}
        result={"binding":binding,"freeze_sha256":args.freeze_sha256,"flip":flips,
                "price":dynamic(fit,assessment),"eligible_markets":{"fit":32,"calibration_selection":32,"assessment":32},
                "scope":"single_day_polymarket_up_token","receipt_or_fill_evidence":False}
        _new_file(out,_json_bytes(result))
        print(out)


if __name__=="__main__":
    main()
