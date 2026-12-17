"""Offline, checksum-bound KXBTC15M settlement scenario evaluation."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import EARLIEST, _json_bytes, _new_file, _num, _pinned
from research_road90_settlement_scenario import Rule, Tick, estimate
from research_sledgehammer_cohort import registry, utc_now
from src.signals_display.contract_rules import ContractRuleSnapshot, decimal_value, snapshot

SCHEMA = "road90-official-settlement/1"
INDEX = "CF_BENCHMARKS_BRTI"
STAGES = (900,540,300,60,30,15,10)
OPERATORS = {">":lambda value,strike:value>strike,">=":lambda value,strike:value>=strike,
             "<":lambda value,strike:value<strike,"<=":lambda value,strike:value<=strike}


def protocol_sha256():
    return hashlib.sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def iso_epoch(value):
    dt=datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("timestamp must carry an offset")
    return dt.timestamp()


def tick(data):
    if not isinstance(data,dict) or set(data)!={"index","event_t","receipt_t","price"}:
        raise ValueError("unrecognized reference tick fields")
    return Tick(**data)


def validate_tick(item, at):
    if (item.index!=INDEX or type(item.event_t) is not int or not _num(item.receipt_t)
            or not item.event_t<=item.receipt_t<=at or not _num(item.price) or item.price<=0):
        raise ValueError("invalid or late official index sample")


def probability(row, span, now, models, offset):
    at=row["decision_at"]
    if not _num(at) or iso_epoch(row["rule_received_at"])>at:
        raise ValueError("invalid rule receipt or decision time")
    market,series=row["market_metadata"],row["series_metadata"]
    if market.get("series_ticker")!="KXBTC15M" or series.get("ticker")!="KXBTC15M":
        raise ValueError("unverified series identity")
    terms=snapshot(market,series,received_at=row["rule_received_at"])
    if (not isinstance(terms,ContractRuleSnapshot) or terms.rule_status!="STRUCTURED_SETTLEMENT_RULE_VERIFIED"
            or terms.rule_fingerprint!=row["rule_fingerprint"]
            or "cf benchmarks" not in terms.settlement_source.casefold()
            or terms.averaging_window_seconds!=60 or terms.observation_interval_seconds!=1):
        raise ValueError("official rule identity or sampling is unverified")
    opened,closed=iso_epoch(terms.opens_at),iso_epoch(terms.closes_at)
    remaining=closed-at
    if not (span[0]<=opened<=at<closed<=span[1] and closed-opened==900 and remaining in STAGES
            and int(closed)==closed):
        raise ValueError("market crosses the phase or registered stage")
    official=row["official_outcome"]
    if (official.get("source")!="KALSHI_MARKET_FINAL" or official.get("ticker")!=terms.ticker
            or official.get("rule_fingerprint")!=terms.rule_fingerprint
            or not _num(official.get("received_at")) or not closed<=official["received_at"]<=now
            or official.get("result") not in ("yes","no")):
        raise ValueError("unverified finalized result or outcome receipt")
    strike=decimal_value(terms.strike,low=Decimal("0.00000001"))
    compare=OPERATORS[terms.comparison_operator]
    final=decimal_value(official.get("expiration_value"),low=Decimal("0.00000001"))
    result=official["result"]=="yes"
    if compare(final,strike)!=result:
        raise ValueError("expiration value disagrees with official result")

    latest=tick(row["reference"])
    past=[tick(item) for item in row["volatility"]]
    average=[tick(item) for item in row["known_average"]]
    for item in [*past,*average,latest]:
        validate_tick(item,at)
    if len(past)!=31 or [x.event_t for x in past]!=list(range(latest.event_t-30,latest.event_t+1)) or past[-1]!=latest:
        raise ValueError("continuous causal 31-second volatility required")
    demote=terms.comparison_operator in ("<","<=")
    above_op=("greater" if terms.equality_wins_yes else "greater_or_equal") if demote else (
        "greater_or_equal" if terms.equality_wins_yes else "greater")
    rule=Rule(terms.ticker,INDEX,terms.rule_fingerprint,int(closed),float(strike),above_op,60,1,offset)
    volatility=float(np.sqrt(np.mean(np.diff([item.price for item in past])**2)))
    estimate_result=estimate(rule,decision=at,reference=latest,average_ticks=average,sigma_per_sqrt_sec=volatility)
    direction=estimate_result["p_up"]
    if direction is None:
        return terms.ticker,int(remaining),result,{},estimate_result["status"]
    probabilities={"reference_sign":float(compare(decimal_value(latest.price),strike)),
                   "independent_average_scenario":1-direction if demote else direction}
    quote=row.get("quote")
    if quote is not None:
        bid,ask,obs,receipt=(quote.get(k) for k in ("yes_bid","yes_ask","observed","receipt"))
        if (not all(_num(v) for v in (bid,ask,obs,receipt))
                or not 0<=bid<=ask<=1 or not at-5<=obs<=receipt<=at
                or quote.get("ticker")!=terms.ticker):
            raise ValueError("invalid quote identity or receipt clock")
        probabilities["quote_mid"]=(bid+ask)/2
    for name, model in row.get("model_predictions",{}).items():
        if (name not in models or model.get("sha256")!=models[name]
                or model.get("ticker")!=terms.ticker or model.get("outcome")!="KXBTC15M_OFFICIAL_YES"
                or not _num(model.get("probability")) or not 0<=model["probability"]<=1
                or not _num(model.get("emitted_at")) or not at-5<=model["emitted_at"]<=at):
            raise ValueError("unmatched comparator target, version or clock")
        probabilities[name]=model["probability"]
    return terms.ticker,int(remaining),result,probabilities,"SCORED"


def summarize(rows):
    stages=defaultdict(list)
    for opened,(_,stage,result,probabilities,status) in rows:
        stages[stage].append((result,probabilities,status,opened))
    output={}
    for stage,batch in sorted(stages.items()):
        comparisons={}
        names={k for _,p,_,_ in batch for k in p if k!="independent_average_scenario"}
        for name in sorted(names):
            pairs=[(actual,p["independent_average_scenario"],p[name],opened) for actual,p,_,opened in batch
                   if name in p and "independent_average_scenario" in p]
            if not pairs:
                continue
            y,forecast,base,opened=np.asarray(pairs).T
            candidate=(forecast>=.5)==y
            matched=(base>=.5)==y
            days=opened.astype("int64")//86400
            unique_days=np.unique(days)
            interval=None
            if len(unique_days)>=15:
                loss=(forecast-y)**2-(base-y)**2
                effects=np.array([np.mean(loss[days==day]) for day in unique_days])
                draws=np.random.default_rng(90246).choice(effects,size=(8000,len(effects)),replace=True).mean(axis=1)
                alpha=.05/(2*len(STAGES)*4)
                interval=[float(np.mean(effects)),*np.quantile(draws,[alpha,1-alpha]).tolist()]
            comparisons[name]={"markets":len(y),"coverage_of_recorded":len(y)/len(batch),
                               "days":len(unique_days),"correct":int(candidate.sum()),
                               "wrong":int((~candidate).sum()),"baseline_correct":int(matched.sum()),
                               "brier":float(np.mean((forecast-y)**2)),"baseline_brier":float(np.mean((base-y)**2)),
                               "paired_daily_brier_delta_and_adjusted_interval":interval}
        output[stage]={"recorded_markets":len(batch),
                       "available":sum(status=="SCORED" for _,_,status,_ in batch),"comparators":comparisons}
    return output


def run():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("registry","packet","out"):
        p.add_argument("--"+name,required=True,type=Path)
        if name!="out":
            p.add_argument("--"+name+"-sha256",required=True)
    a=p.parse_args()
    preflight()
    plan=registry(a.registry,a.registry_sha256)
    guard_cohort(plan)
    now=utc_now()
    phase=plan.spans["prospective"]
    if any(lo<EARLIEST for lo,_ in plan.spans.values()) or now<phase[1] or plan.frozen>=phase[0]:
        raise ValueError("prospective cohort has not matured or predates the boundary")
    spec=json.loads(_pinned(a.registry,plan.digest,1_000_000))["official_settlement_90246"]
    models=spec["comparators"]
    offset=spec["last_sample_offset_s"]
    if (spec["protocol_sha256"]!=protocol_sha256() or type(offset) is not int or offset not in (0,1)
            or set(models)-{"production","master"} or any(
                not isinstance(v,str) or len(v)!=64 or any(c not in "0123456789abcdef" for c in v)
                for v in models.values())):
        raise ValueError("unregistered scenario, official sample offset or comparator")
    manifest=json.loads(_pinned(a.packet/"manifest.json",a.packet_sha256,128_000))
    if (manifest.get("schema")!=SCHEMA or manifest.get("registry_sha256")!=plan.digest
            or manifest.get("phase")!="prospective" or manifest.get("index")!=INDEX
            or manifest.get("observation_clock")!="actual_local_receipt"):
        raise ValueError("wrong phase or archived receipt provenance")
    lines=_pinned(a.packet/"settlements.jsonl",manifest["rows_sha256"],64_000_000).splitlines()
    if not 0<len(lines)<=25_000 or manifest["rows"]!=len(lines):
        raise ValueError("invalid packet size")
    results=[]
    seen=set()
    markets={}
    opening_ids={}
    for line in lines:
        row=json.loads(line)
        r=probability(row,phase,now,models,offset)
        market=row["market_metadata"]
        opened=iso_epoch(market.get("open_time",market.get("opens_at")))
        outcome_value=decimal_value(row["official_outcome"]["expiration_value"])
        identity=(opened,row["rule_fingerprint"],outcome_value,r[2])
        if (r[:2] in seen or markets.setdefault(r[0],identity)!=identity
                or opening_ids.setdefault(opened,r[0])!=r[0]):
            raise ValueError("duplicate market-stage, market opening or contradictory settlement")
        seen.add(r[:2])
        results.append((opened,r))
    _new_file(a.out,_json_bytes({"scope":"official_scenario_research_only","registry_sha256":plan.digest,
                                 "packet_sha256":a.packet_sha256,"scenarios":summarize(results)}))
    print(a.out)


if __name__=="__main__":
    run()
