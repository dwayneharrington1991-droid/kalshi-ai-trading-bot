"""Engine C (research): compact deep LOB models on the collector's 10-level snapshots (orderbook_levels.sqlite3).

Input tensor per decision time T (all observed <= T): the last W seconds (default 100) x 10 levels x 4 channels
(bid distance bps, log bid size, ask distance bps, log ask size) for Coinbase, plus per-second mid return.
The current CLI pretrains on BTC mid direction at +h seconds. It does not fit an executable Kalshi label,
which requires a separately authorized synchronized quote-and-depth cohort.

Architectures (small, CPU-trainable; ideas from the literature, not reproductions of the published weights):
  deeplob_lite   Conv over levels (DeepLOB-style spatial conv) -> causal temporal conv -> GRU -> logit
  tlob_lite      separate attention over time and over levels (TLOB-style dual attention), 2 small blocks
  causal_tcn     dilated causal temporal conv baseline on level-flattened features
  lit_lite       structured temporal/level patches, spatial self-attention, then temporal LSTM
  lobert_lite    causal Transformer over per-second book-state tokens
  gated_gru      small shared level encoder followed by a gated recurrent model
  causal_attn    single causal attention block with learned time positions
Each is compared with a logistic model on hand-made depth features (imbalance at 1/5/10 levels, change over 10 s)
on a chronological split. The LiT/LOBERT labels describe compact,
research-only architecture analogues; they are not reproductions of published implementations or pretrained
weights. LiT is informed by Xiao et al., Frontiers in AI (2025), DOI 10.3389/frai.2025.1616485; LOBERT refers
to Linna et al., arXiv:2511.12563v2 (2026). The LOBERT paper is message-level and pretrained; this project has
snapshot inputs, so its supervised encoder is only tensor-compatible, not a faithful reproduction. No external
code or weights are bundled. Nothing here is imported by services.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import math
import sqlite3
import struct
import sys
from pathlib import Path

import numpy as np

N_LEVELS = 10
KNOWN_PROTECTED = (("2026-12-03T00:00:00+00:00", "2026-12-05T00:00:00+00:00"),
                   ("2026-12-05T07:15:00+00:00", "2026-12-07T00:00:00+00:00"))


def cohort_range(start, end):
    dates = [datetime.fromisoformat(value) for value in (start, end)]
    if any(d.utcoffset() != timezone.utc.utcoffset(d) for d in dates):
        raise ValueError("Engine C cohort timestamps must be explicit UTC")
    lo, hi = (d.timestamp() for d in dates)
    if lo >= hi:
        raise ValueError("Engine C cohort must have positive duration")
    for a, b in KNOWN_PROTECTED:
        if lo < datetime.fromisoformat(b).timestamp() and hi > datetime.fromisoformat(a).timestamp():
            raise ValueError("Engine C cohort overlaps a protected forward window")
    return lo, hi


def load_levels(path, venue="coinbase", t0=None, t1=None):
    q = "SELECT ts, mid, n, data FROM book_levels WHERE venue=?"
    args = [venue]
    if t0 is not None:
        q += " AND ts >= ?"
        args.append(t0)
    if t1 is not None:
        q += " AND ts < ?"
        args.append(t1)
    ts, mids, lv = [], [], []
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        for t, mid, n, blob in db.execute(q + " ORDER BY ts", args):
            if (n != N_LEVELS or not isinstance(blob, bytes) or len(blob) != N_LEVELS * 4 * 4
                    or not isinstance(t, (int, float)) or not math.isfinite(t)
                    or not isinstance(mid, (int, float)) or not math.isfinite(mid) or mid <= 0):
                continue
            if ts and t <= ts[-1]:
                raise ValueError("duplicate order-book receipt timestamp")
            levels = np.frombuffer(blob, dtype="<f4").reshape(N_LEVELS, 4)
            if not np.isfinite(levels).all() or (levels[:, (1, 3)] < 0).any():
                continue
            ts.append(t)
            mids.append(mid)
            lv.append(levels)
    return np.array(ts), np.array(mids), (np.stack(lv) if lv else np.zeros((0, N_LEVELS, 4), np.float32))


def tensor_at(ts, mids, lv, T, W=100):
    """(W, levels, 5) ending at T with 1 s spacing (last snapshot at or before each second; None if gaps > 2 s)."""
    grid = T - np.arange(W - 1, -1, -1)
    idx = np.searchsorted(ts, grid, side="right") - 1
    if (idx < 0).any() or (grid - ts[np.clip(idx, 0, None)] > 2).any():
        return None
    x = lv[idx].astype(np.float32).copy()
    x[:, :, 1] = np.log1p(x[:, :, 1])
    x[:, :, 3] = np.log1p(x[:, :, 3])
    r = np.diff(np.log(mids[idx]), prepend=np.log(mids[idx][0])) * 1e4
    rr = np.repeat(r[:, None, None], N_LEVELS, axis=1).astype(np.float32)
    return np.concatenate([x, rr], axis=2)


def mid_direction(ts, mids, decision, horizon):
    moments = (decision, decision + horizon)
    indices = np.searchsorted(ts, moments, side="right") - 1
    if (indices < 0).any() or (np.asarray(moments) - ts[indices] > 2).any():
        return None
    a, b = mids[indices]
    return float(b > a) if a != b else None


def hand_features(x):
    """Baseline depth features from the same tensor: imbalance at 1/5/10 levels now and 10 s ago, 30 s return."""
    def imb(row, k):
        b, a = np.expm1(row[:k, 1]).sum(), np.expm1(row[:k, 3]).sum()
        return (b - a) / (b + a) if b + a > 0 else 0.0
    now, ago = x[-1], x[-11]
    f = [imb(now, k) for k in (1, 5, 10)] + [imb(now, k) - imb(ago, k) for k in (1, 5, 10)]
    f.append(float(x[-30:, 0, 4].sum()))
    return np.array(f, np.float32)


def build_models(W):
    import torch
    import torch.nn as nn

    class DeepLOBLite(nn.Module):
        def __init__(self):
            super().__init__()
            self.spatial = nn.Sequential(nn.Conv2d(5, 16, (1, 2), stride=(1, 2)), nn.LeakyReLU(0.01),
                                         nn.Conv2d(16, 16, (1, 5)), nn.LeakyReLU(0.01))
            self.temporal = nn.Sequential(nn.ConstantPad1d((4, 0), 0.0), nn.Conv1d(16, 32, 5), nn.LeakyReLU(0.01))
            self.gru = nn.GRU(32, 32, batch_first=True)
            self.head = nn.Linear(32, 1)

        def forward(self, x):                       # x: (B, W, L, C)
            z = self.spatial(x.permute(0, 3, 1, 2))  # (B, 16, W, 1)
            z = self.temporal(z.squeeze(-1))        # (B, 32, W)
            out, _ = self.gru(z.transpose(1, 2))
            return self.head(out[:, -1]).squeeze(-1)

    class TLOBLite(nn.Module):
        def __init__(self, d=32):
            super().__init__()
            self.inp = nn.Linear(5, d)
            self.lvl = nn.TransformerEncoderLayer(d, 4, 64, batch_first=True, dropout=0.1)
            self.tim = nn.TransformerEncoderLayer(d, 4, 64, batch_first=True, dropout=0.1)
            self.mask = torch.triu(torch.full((W, W), float("-inf")), 1)   # causal over time
            self.head = nn.Linear(d, 1)

        def forward(self, x):
            B, Wn, L, C = x.shape
            z = self.inp(x)                                        # (B, W, L, d)
            z = self.lvl(z.reshape(B * Wn, L, -1)).mean(1).reshape(B, Wn, -1)   # attention across levels
            z = self.tim(z, src_mask=self.mask[:Wn, :Wn])          # causal attention across time
            return self.head(z[:, -1]).squeeze(-1)

    class CausalTCN(nn.Module):
        def __init__(self):
            super().__init__()
            layers, ch = [], N_LEVELS * 5
            for dil in (1, 2, 4, 8):
                layers += [nn.ConstantPad1d((2 * dil, 0), 0.0), nn.Conv1d(ch, 32, 3, dilation=dil), nn.ReLU()]
                ch = 32
            self.net = nn.Sequential(*layers)
            self.head = nn.Linear(32, 1)

        def forward(self, x):
            B, Wn, L, C = x.shape
            z = self.net(x.reshape(B, Wn, L * C).transpose(1, 2))
            return self.head(z[:, :, -1]).squeeze(-1)

    class LiTLite(nn.Module):
        """Structured LOB patches with spatial attention and sequential temporal aggregation."""
        def __init__(self):
            super().__init__()
            self.patch_t, self.patch_l, self.d = 10, 2, 32
            self.patch = nn.Linear(self.patch_t * self.patch_l * 5, self.d)
            self.level_position = nn.Parameter(torch.zeros(1, N_LEVELS // self.patch_l, self.d))
            self.spatial = nn.TransformerEncoderLayer(self.d, 4, 64, dropout=0.1, activation="gelu",
                                                      batch_first=True, norm_first=True)
            self.temporal = nn.LSTM(self.d, self.d, batch_first=True)
            self.head = nn.Linear(self.d, 1)

        def forward(self, x):
            B, Wn, L, C = x.shape
            if Wn % self.patch_t or L != N_LEVELS or C != 5:
                raise ValueError(f"LiT-lite expects (B, W, {N_LEVELS}, 5) with W divisible by {self.patch_t}")
            n_time, n_level = Wn // self.patch_t, L // self.patch_l
            z = x.reshape(B, n_time, self.patch_t, n_level, self.patch_l, C)
            z = z.permute(0, 1, 3, 2, 4, 5).reshape(B * n_time, n_level, -1)
            z = self.patch(z) + self.level_position
            z = self.spatial(z).reshape(B, n_time, n_level, self.d).mean(dim=2)
            z, _ = self.temporal(z)
            return self.head(z[:, -1]).squeeze(-1)

    class LOBERTLite(nn.Module):
        """Causal Transformer encoder over one flattened book-state token per second."""
        def __init__(self):
            super().__init__()
            d = 32
            self.inp = nn.Sequential(nn.Linear(N_LEVELS * 5, d), nn.LayerNorm(d))
            self.blocks = nn.ModuleList([
                nn.TransformerEncoderLayer(d, 4, 64, dropout=0.1, activation="gelu",
                                           batch_first=True, norm_first=True)
                for _ in range(2)
            ])
            self.norm = nn.LayerNorm(d)
            self.head = nn.Linear(d, 1)

        def encode(self, x):
            B, Wn, L, C = x.shape
            z = self.inp(x.reshape(B, Wn, L * C))
            mask = torch.triu(torch.ones(Wn, Wn, dtype=torch.bool, device=x.device), diagonal=1)
            for block in self.blocks:
                z = block(z, src_mask=mask)
            return self.norm(z)

        def forward(self, x):
            return self.head(self.encode(x)[:, -1]).squeeze(-1)

    class GatedGRU(nn.Module):
        def __init__(self):
            super().__init__()
            self.level = nn.Linear(5, 8)
            self.gru = nn.GRU(N_LEVELS * 8, 16, batch_first=True)
            self.head = nn.Linear(16, 1)

        def encode(self, x):
            states = torch.tanh(self.level(x)).flatten(2)
            return self.gru(states)[0]

        def forward(self, x):
            return self.head(self.encode(x)[:, -1]).squeeze(-1)

    class CausalAttention(nn.Module):
        def __init__(self):
            super().__init__()
            self.book = nn.Linear(N_LEVELS * 5, 16)
            self.position = nn.Parameter(torch.zeros(W, 16))
            self.layer = nn.TransformerEncoderLayer(16, 2, 32, dropout=0.1, batch_first=True)
            self.head = nn.Linear(16, 1)
            self.register_buffer("mask", torch.ones(W, W, dtype=torch.bool).triu(1), persistent=False)

        def encode(self, x):
            length = x.shape[1]
            tokens = self.book(x.flatten(2)) + self.position[:length]
            return self.layer(tokens, src_mask=self.mask[:length, :length])

        def forward(self, x):
            return self.head(self.encode(x)[:, -1]).squeeze(-1)

    return {"deeplob_lite": DeepLOBLite, "tlob_lite": TLOBLite, "causal_tcn": CausalTCN,
            "lit_lite": LiTLite, "lobert_lite": LOBERTLite,
            "gated_gru": GatedGRU, "causal_attn": CausalAttention}


def train_eval(name, Xtr, ytr, Xva, yva, epochs=8, seed=0):
    import torch
    torch.manual_seed(seed)
    torch.set_num_threads(2)
    model = build_models(Xtr.shape[1])[name]()
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-3)
    lossf = torch.nn.BCEWithLogitsLoss()
    mu = Xtr.reshape(-1, Xtr.shape[-1]).mean(0)
    sd = Xtr.reshape(-1, Xtr.shape[-1]).std(0) + 1e-6
    Xt = torch.tensor((Xtr - mu) / sd)
    Xv = torch.tensor((Xva - mu) / sd)
    yt = torch.tensor(ytr, dtype=torch.float32)
    for _ in range(epochs):
        model.train()
        perm = torch.randperm(len(Xt))
        for i in range(0, len(Xt), 128):
            b = perm[i:i + 128]
            opt.zero_grad()
            lossf(model(Xt[b]), yt[b]).backward()
            opt.step()
    model.eval()
    with torch.no_grad():
        p = torch.sigmoid(torch.cat([model(Xv[i:i + 256]) for i in range(0, len(Xv), 256)])).numpy()
    return p, sum(x.numel() for x in model.parameters())


def score(p, y, cov=0.4):
    conf = np.abs(p - 0.5)
    k = max(1, int(len(p) * cov))
    top = np.argsort(-conf)[:k]
    return {"accuracy_top40": round(float(((p[top] > .5) == (y[top] > .5)).mean()), 3),
            "accuracy_all": round(float(((p > .5) == (y > .5)).mean()), 3),
            "brier": round(float(((p - y) ** 2).mean()), 4), "n": int(len(p))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--levels", required=True)
    ap.add_argument("--start", required=True, help="independently registered eligible cohort start (UTC)")
    ap.add_argument("--end", required=True, help="independently registered exclusive cohort end (UTC)")
    ap.add_argument("--horizon", type=int, default=60, help="BTC mid direction horizon (s) for pre-training")
    ap.add_argument("--step", type=int, default=10)
    ap.add_argument("--window", type=int, default=100)
    ap.add_argument("--max-samples", type=int, default=20000)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    try:
        lo, hi = cohort_range(a.start, a.end)
    except ValueError as exc:
        ap.error(str(exc))
    if a.horizon <= 0 or a.step <= 0 or a.window < 15 or a.window % 5 or a.max_samples < 1:
        ap.error("positive horizon/step/sample count and a window of at least 15 divisible by five required")
    ts, mids, lv = load_levels(a.levels, t0=lo, t1=hi)
    if len(ts) < 3600:
        print(json.dumps({"status": "INSUFFICIENT HISTORY", "snapshots": int(len(ts))}))
        return
    X, H, Y, T = [], [], [], []
    for T0 in np.arange(ts[0] + a.window, ts[-1] - a.horizon, a.step):
        x = tensor_at(ts, mids, lv, T0, a.window)
        if x is None:
            continue
        label = mid_direction(ts, mids, T0, a.horizon)
        if label is None:
            continue
        X.append(x)
        H.append(hand_features(x))
        Y.append(label)
        T.append(T0)
        if len(X) >= a.max_samples:
            break
    cut = int(len(X) * 0.7)
    if not cut or cut == len(X):
        print(json.dumps({"status": "INSUFFICIENT FRESH LABELS", "samples": len(X)}))
        return
    # Purge by timestamps rather than by a row count affected by data gaps.
    train_end = int(np.searchsorted(T, T[cut] - a.horizon, side="left"))
    if len(set(Y[:train_end])) != 2:
        print(json.dumps({"status": "INSUFFICIENT TRAINING CLASSES", "samples": len(X)}))
        return
    X, H, Y = np.stack(X), np.stack(H), np.array(Y, np.float32)
    rep = {"study": "Engine C (research) BTC mid direction pre-training", "samples": len(X), "horizon_s": a.horizon,
           "cohort": {"since": a.start, "until_exclusive": a.end}, "purged": cut - train_end,
           "span_hours": round((T[-1] - T[0]) / 3600, 1), "results": {}}
    from sklearn.linear_model import LogisticRegression
    lr = LogisticRegression(max_iter=500).fit(H[:train_end], Y[:train_end])
    rep["results"]["logistic_hand_features"] = score(lr.predict_proba(H[cut:])[:, 1], Y[cut:])
    for name in ("causal_tcn", "deeplob_lite", "tlob_lite", "lit_lite", "lobert_lite"):
        p, npar = train_eval(name, X[:train_end], Y[:train_end], X[cut:], Y[cut:])
        rep["results"][name] = dict(score(p, Y[cut:]), params=int(npar))
        print(name, rep["results"][name], flush=True)
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
