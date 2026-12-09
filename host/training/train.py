#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Train the Bulkhead "anytime" collision-risk estimator (NumPy only, seeded, deterministic).

The network is 3 -> h1 -> h2 -> h3 (ReLU) with three early-exit heads, head k being
Linear(h_k -> 1) followed by clamp to [0, 1]. All heads are trained jointly (sum of the
three MSE losses) with Adam, implemented here in NumPy.

Task (docs/PROTOCOL.md section 2): from noisy radar measurements (range, own_v, closing)
estimate the noise-free label
    risk_true = clamp((vc^2 / (2*max(range, 0.5))) / A_MAX, 0, 1),    vc = max(closing, 0)
Inputs are normalised as range/100, own_v/30, vc/30.

Outputs (paths are repo-relative, override with the CLI flags):
    guest/common/nn_weights.h      float32 weights as `static constexpr float` arrays
    guest/tests/nn_golden.inc      golden vectors for guest/tests/test_nn.cpp
    host/training/out/golden.json  the same golden vectors, machine readable
    host/training/out/metrics.json held-out metrics, exactly as measured

Usage:
    python3 host/training/train.py                 # full run with the committed config
    python3 host/training/train.py --seed 7        # different seed (also changes config hash)
"""
import os

# Single-threaded BLAS keeps matmul reduction order fixed between runs on one machine.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import dataclasses
import hashlib
import json
import math
import platform
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]

# --- constants mirrored from docs/PROTOCOL.md section 2 ------------------------------------
A_MAX = 8.0            # m/s^2
SIGMA_RANGE = 0.2      # m
SIGMA_CLOSING = 0.1    # m/s
R_NORM = 100.0
V_NORM = 30.0
N_IN = 3
N_HEADS = 3

# Minimum ratio MAE(head k) / MAE(head k+1) required by check_ordering().
MIN_MARGIN_RATIO = 1.25

PARAM_ORDER = ("W1", "b1", "W2", "b2", "W3", "b3", "HW1", "HB1", "HW2", "HB2", "HW3", "HB3")


@dataclasses.dataclass(frozen=True)
class Config:
    seed: int = 1
    hidden: tuple = (8, 16, 32)
    epochs: int = 120
    batch_size: int = 256
    lr: float = 3e-3
    lr_final_frac: float = 0.01
    warmup_steps: int = 200
    adam_beta1: float = 0.9
    adam_beta2: float = 0.999
    adam_eps: float = 1e-8
    n_train: int = 200_000
    n_val: int = 20_000
    n_test: int = 100_000
    p_stationary: float = 0.7      # share with vc == own_v (stationary obstacle); rest: vc ~ U(0, own_v)
    range_min: float = 2.0
    range_max: float = 120.0
    own_v_min: float = 0.0
    own_v_max: float = 30.0
    sigma_range: float = SIGMA_RANGE
    sigma_closing: float = SIGMA_CLOSING
    a_max: float = A_MAX
    n_golden_random: int = 52


def config_dict(cfg):
    d = dataclasses.asdict(cfg)
    d["hidden"] = list(cfg.hidden)
    return d


def config_sha256(cfg):
    blob = json.dumps(config_dict(cfg), sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


# --- task definition -----------------------------------------------------------------------
def risk_label(range_m, vc, a_max=A_MAX):
    """Noise-free training target (PROTOCOL.md section 2)."""
    vc = np.maximum(vc, 0.0)
    return np.clip((vc * vc / (2.0 * np.maximum(range_m, 0.5))) / a_max, 0.0, 1.0)


def features(range_m, own_v, closing):
    """Normalised network inputs, shape (n, 3). closing is clamped at 0 (vc = max(closing, 0))."""
    return np.stack([range_m / R_NORM, own_v / V_NORM, np.maximum(closing, 0.0) / V_NORM], axis=1)


def sample_clean(rng, n, cfg):
    r = rng.uniform(cfg.range_min, cfg.range_max, n)
    v = rng.uniform(cfg.own_v_min, cfg.own_v_max, n)
    stationary = rng.random(n) < cfg.p_stationary
    vc = np.where(stationary, v, rng.uniform(0.0, 1.0, n) * v)
    return r, v, vc, stationary


def add_noise(rng, r, v, vc, cfg):
    """Seeded Gaussian radar noise on range and closing speed (own_v is not noisy)."""
    rn = r + rng.normal(0.0, cfg.sigma_range, r.shape)
    vcn = vc + rng.normal(0.0, cfg.sigma_closing, vc.shape)
    return rn, v, vcn


# --- float64 trainer -----------------------------------------------------------------------
def init_params(rng, hidden):
    dims = (N_IN,) + tuple(hidden)
    p = {}
    for k in range(1, N_HEADS + 1):
        fan_in, fan_out = dims[k - 1], dims[k]
        p[f"W{k}"] = rng.normal(0.0, math.sqrt(2.0 / fan_in), (fan_out, fan_in))
        p[f"b{k}"] = rng.uniform(-0.3, 0.3, fan_out)
        p[f"HW{k}"] = rng.normal(0.0, math.sqrt(1.0 / fan_out), fan_out)
        p[f"HB{k}"] = np.full(1, 0.1)
    return p


def forward64(p, x):
    """Returns (cache, [pred1, pred2, pred3]); pred_k is clamped to [0,1]."""
    cache = {"x": x}
    h = x
    preds = []
    for k in range(1, N_HEADS + 1):
        z = h @ p[f"W{k}"].T + p[f"b{k}"]
        h = np.maximum(z, 0.0)
        o = h @ p[f"HW{k}"] + p[f"HB{k}"][0]
        cache[f"z{k}"], cache[f"h{k}"], cache[f"o{k}"] = z, h, o
        preds.append(np.clip(o, 0.0, 1.0))
    return cache, preds


def loss_and_grads(p, x, y):
    """Sum over heads of mean((clamp(o_k) - y)^2). The clamp is differentiated straight-through
    (gradient of the loss w.r.t. the pre-clamp output o_k is 2*(clamp(o_k) - y)/B), so a head
    whose pre-clamp output sits outside [0,1] is still pulled back instead of going dead."""
    cache, preds = forward64(p, x)
    b = x.shape[0]
    loss = 0.0
    g = {}
    dh_next = None  # gradient arriving at h_k from layer k+1
    d_head = []
    for k in range(1, N_HEADS + 1):
        err = preds[k - 1] - y
        loss += float(np.mean(err * err))
        d_head.append(2.0 * err / b)
    for k in range(N_HEADS, 0, -1):
        h = cache[f"h{k}"]
        h_prev = cache["x"] if k == 1 else cache[f"h{k - 1}"]
        do = d_head[k - 1]
        g[f"HW{k}"] = h.T @ do
        g[f"HB{k}"] = np.array([do.sum()])
        dh = np.outer(do, p[f"HW{k}"])
        if dh_next is not None:
            dh = dh + dh_next
        dz = dh * (cache[f"z{k}"] > 0.0)
        g[f"W{k}"] = dz.T @ h_prev
        g[f"b{k}"] = dz.sum(axis=0)
        dh_next = dz @ p[f"W{k}"]
    return loss, g


class Adam:
    def __init__(self, params, cfg):
        self.cfg = cfg
        self.m = {k: np.zeros_like(v) for k, v in params.items()}
        self.v = {k: np.zeros_like(v) for k, v in params.items()}
        self.t = 0

    def step(self, params, grads, lr):
        c = self.cfg
        self.t += 1
        bc1 = 1.0 - c.adam_beta1 ** self.t
        bc2 = 1.0 - c.adam_beta2 ** self.t
        for k in params:
            self.m[k] = c.adam_beta1 * self.m[k] + (1.0 - c.adam_beta1) * grads[k]
            self.v[k] = c.adam_beta2 * self.v[k] + (1.0 - c.adam_beta2) * grads[k] * grads[k]
            params[k] -= lr * (self.m[k] / bc1) / (np.sqrt(self.v[k] / bc2) + c.adam_eps)


def lr_at(step, total_steps, cfg):
    if step < cfg.warmup_steps:
        return cfg.lr * (step + 1) / cfg.warmup_steps
    frac = (step - cfg.warmup_steps) / max(total_steps - cfg.warmup_steps, 1)
    cos = 0.5 * (1.0 + math.cos(math.pi * min(frac, 1.0)))
    return cfg.lr * (cfg.lr_final_frac + (1.0 - cfg.lr_final_frac) * cos)


# --- float32 reference forward (what the C++ must reproduce) -------------------------------
def to_f32(p):
    return {k: np.asarray(v, dtype=np.float32) for k, v in p.items()}


def forward_f32(p32, range_m, own_v, closing):
    """Float32 reference for nn.hpp. Same operation order as the C++ (bias first, then inputs in
    ascending index, one rounding per multiply and per add) so results agree to ~1e-7.
    Inputs are float arrays of equal length; returns array (n, 3) of float32 head outputs."""
    r = np.asarray(range_m, dtype=np.float32)
    v = np.asarray(own_v, dtype=np.float32)
    c = np.asarray(closing, dtype=np.float32)
    c = np.where(c > np.float32(0.0), c, np.float32(0.0)).astype(np.float32)
    h = np.stack([r / np.float32(R_NORM), v / np.float32(V_NORM), c / np.float32(V_NORM)], axis=1)
    h = h.astype(np.float32)
    n = h.shape[0]
    outs = []
    for k in range(1, N_HEADS + 1):
        w, b = p32[f"W{k}"], p32[f"b{k}"]
        acc = np.broadcast_to(b, (n, b.shape[0])).astype(np.float32).copy()
        for i in range(w.shape[1]):
            acc = (acc + h[:, i:i + 1] * w[:, i][None, :]).astype(np.float32)
        h = np.where(acc > np.float32(0.0), acc, np.float32(0.0)).astype(np.float32)
        hw, hb = p32[f"HW{k}"], p32[f"HB{k}"]
        o = np.full(n, hb[0], dtype=np.float32)
        for j in range(h.shape[1]):
            o = (o + h[:, j] * hw[j]).astype(np.float32)
        o = np.where(o > np.float32(0.0), o, np.float32(0.0))
        o = np.where(o > np.float32(1.0), np.float32(1.0), o).astype(np.float32)
        outs.append(o)
    return np.stack(outs, axis=1)


def weights_sha256(p32):
    h = hashlib.sha256()
    for k in PARAM_ORDER:
        h.update(np.ascontiguousarray(p32[k], dtype="<f4").tobytes())
    return h.hexdigest()


# --- training driver -----------------------------------------------------------------------
def make_rngs(seed):
    # append-only: spawn() children are indexed, so adding names at the end keeps earlier streams
    names = ("init", "train_clean", "val_clean", "test_clean", "train_noise", "val_noise",
             "test_noise", "shuffle", "golden", "confirm_clean", "confirm_noise")
    kids = np.random.SeedSequence(seed).spawn(len(names))
    return {n: np.random.default_rng(s) for n, s in zip(names, kids)}


def make_eval_set(rng_clean, rng_noise, n, cfg):
    r, v, vc, stationary = sample_clean(rng_clean, n, cfg)
    rn, vn, vcn = add_noise(rng_noise, r, v, vc, cfg)
    return {"r": r, "v": v, "vc": vc, "stationary": stationary,
            "rn": rn, "vn": vn, "vcn": vcn, "y": risk_label(r, vc, cfg.a_max)}


def head_mae(p32, ds):
    out = forward_f32(p32, ds["rn"], ds["vn"], ds["vcn"])
    return [float(np.mean(np.abs(out[:, k].astype(np.float64) - ds["y"]))) for k in range(N_HEADS)]


def train(cfg, verbose=False):
    """Returns (params float64, history list, rngs). Fully determined by cfg."""
    rngs = make_rngs(cfg.seed)
    params = init_params(rngs["init"], cfg.hidden)
    r, v, vc, _ = sample_clean(rngs["train_clean"], cfg.n_train, cfg)
    y_all = risk_label(r, vc, cfg.a_max)
    val = make_eval_set(rngs["val_clean"], rngs["val_noise"], cfg.n_val, cfg)
    opt = Adam(params, cfg)
    steps_per_epoch = cfg.n_train // cfg.batch_size
    total_steps = steps_per_epoch * cfg.epochs
    step = 0
    history = []
    t0 = time.time()
    for epoch in range(cfg.epochs):
        # fresh seeded noise every epoch: the net never sees the same noisy sample twice
        rn, vn, vcn = add_noise(rngs["train_noise"], r, v, vc, cfg)
        x_all = features(rn, vn, vcn)
        perm = rngs["shuffle"].permutation(cfg.n_train)
        epoch_loss = 0.0
        for s in range(steps_per_epoch):
            idx = perm[s * cfg.batch_size:(s + 1) * cfg.batch_size]
            loss, grads = loss_and_grads(params, x_all[idx], y_all[idx])
            opt.step(params, grads, lr_at(step, total_steps, cfg))
            epoch_loss += loss
            step += 1
        val_mae = head_mae(to_f32(params), val)
        history.append({"epoch": epoch + 1, "train_loss": epoch_loss / max(steps_per_epoch, 1),
                        "val_mae": val_mae})
        if verbose:
            print(f"epoch {epoch + 1:3d}/{cfg.epochs}  loss {history[-1]['train_loss']:.6f}  "
                  f"val MAE h1 {val_mae[0]:.5f} h2 {val_mae[1]:.5f} h3 {val_mae[2]:.5f}  "
                  f"({time.time() - t0:.0f}s)", flush=True)
    return params, history, rngs


# --- metrics -------------------------------------------------------------------------------
def _stats(pred, y):
    e = np.abs(pred.astype(np.float64) - y)
    return {"mae": float(np.mean(e)), "rmse": float(np.sqrt(np.mean(e * e))),
            "p95_abs_err": float(np.percentile(e, 95)), "max_abs_err": float(np.max(e))}


def evaluate(p32, cfg, rngs):
    test = make_eval_set(rngs["test_clean"], rngs["test_noise"], cfg.n_test, cfg)
    out = forward_f32(p32, test["rn"], test["vn"], test["vcn"])
    y = test["y"]
    stat, lead, hi = test["stationary"], ~test["stationary"], y >= 0.5
    heads = {}
    for k in range(N_HEADS):
        pk = out[:, k]
        d = _stats(pk, y)
        d["mae_stationary_obstacle"] = float(np.mean(np.abs(pk[stat].astype(np.float64) - y[stat])))
        d["mae_lead_vehicle"] = float(np.mean(np.abs(pk[lead].astype(np.float64) - y[lead])))
        d["mae_risk_true_ge_0p5"] = float(np.mean(np.abs(pk[hi].astype(np.float64) - y[hi])))
        d["agree_with_label_on_risk_gt_0p5"] = float(np.mean((pk > 0.5) == (y > 0.5)))
        heads[f"head{k + 1}"] = d
    # reference points so the head numbers can be read in context
    y_train_med = float(np.median(risk_label(*sample_clean(make_rngs(cfg.seed)["train_clean"],
                                                           cfg.n_train, cfg)[:3:2], cfg.a_max)))
    plug_in = risk_label(test["rn"], test["vcn"], cfg.a_max)
    baselines = {
        "predict_zero_mae": float(np.mean(np.abs(y))),
        "predict_train_median_mae": float(np.mean(np.abs(y_train_med - y))),
        "formula_on_noisy_inputs_mae": float(np.mean(np.abs(plug_in - y))),
    }
    # second held-out set, drawn after the epoch count was fixed and never used to choose anything
    confirm = make_eval_set(rngs["confirm_clean"], rngs["confirm_noise"], cfg.n_test, cfg)
    return {
        "n_test": int(cfg.n_test),
        "confirmation_set_mae_per_head": head_mae(p32, confirm),
        "test_label_mean": float(np.mean(y)),
        "test_share_risk_true_ge_0p5": float(np.mean(hi)),
        "test_share_stationary_obstacle": float(np.mean(stat)),
        "heads": heads,
        "baselines": baselines,
    }, out


def head_maes(metrics):
    return [metrics["heads"][f"head{k}"]["mae"] for k in range(1, N_HEADS + 1)]


def check_ordering(metrics, min_ratio=MIN_MARGIN_RATIO):
    """Raise AssertionError unless MAE(h1) > MAE(h2) > MAE(h3) with MAE(h_k) >= min_ratio*MAE(h_k+1)."""
    m = head_maes(metrics)
    for k in range(N_HEADS - 1):
        if not m[k] >= min_ratio * m[k + 1]:
            raise AssertionError(
                f"head{k + 1} MAE {m[k]!r} is not >= {min_ratio} x head{k + 2} MAE {m[k + 1]!r}")


# --- golden vectors ------------------------------------------------------------------------
HAND_PICKED = [
    # (range, own_v, closing, why)
    (90.0, 20.0, 20.0),     # PROTOCOL scenario start (GAP0, V0)
    (5.0, 20.0, 20.0),      # at R_SAFE, full speed
    (2.0, 0.0, 0.0),        # corner: min range, standing
    (120.0, 30.0, 30.0),    # corner: max range, max speed
    (2.0, 30.0, 30.0),
    (120.0, 0.0, 0.0),
    (50.0, 0.0, 0.0),
    (30.0, 15.0, 15.0),
    (10.0, 10.0, 10.0),
    (60.0, 12.0, 3.0),      # lead vehicle
    (45.0, 25.0, -0.05),    # noisy closing slightly negative: clamped to 0
    (100.0, 30.0, 30.0),
    (7.5, 4.0, 4.0),
    (1.0, 5.0, 5.0),        # below the training range
    (150.0, 31.0, 31.0),    # above the training range
    (35.0, 18.0, 2.0),      # lead vehicle, slow closing
]


def make_golden(p32, cfg, rngs):
    rng = rngs["golden"]
    r, v, vc, _ = sample_clean(rng, cfg.n_golden_random, cfg)
    rn, vn, vcn = add_noise(rng, r, v, vc, cfg)
    hp = np.array(HAND_PICKED, dtype=np.float64)
    ins = np.concatenate([hp, np.stack([rn, vn, vcn], axis=1)], axis=0).astype(np.float32)
    out = forward_f32(p32, ins[:, 0], ins[:, 1], ins[:, 2])
    vectors = []
    for i in range(ins.shape[0]):
        rr, vv, cc = (float(ins[i, 0]), float(ins[i, 1]), float(ins[i, 2]))
        vectors.append({
            "range": rr, "own_v": vv, "closing": cc,
            "risk_true": float(risk_label(np.float64(rr), np.float64(cc), cfg.a_max)),
            "head": [float(out[i, 0]), float(out[i, 1]), float(out[i, 2])],
        })
    return vectors


# --- exporters -----------------------------------------------------------------------------
def fmt_f32(x):
    x = np.float32(x)
    if not np.isfinite(x):
        raise ValueError("non-finite value in export")
    s = "%.9g" % float(x)
    if not any(ch in s for ch in ".e"):
        s += ".0"
    return s + "f"


def _fmt_array(name, dims_expr, flat, per_line):
    lines = [f"static constexpr float {name}[{dims_expr}] = {{"]
    for i in range(0, len(flat), per_line):
        lines.append("    " + ", ".join(fmt_f32(v) for v in flat[i:i + per_line]) + ",")
    lines.append("};")
    return "\n".join(lines)


def render_header(p32, cfg):
    h1, h2, h3 = cfg.hidden
    out = [
        "// SPDX-License-Identifier: Apache-2.0",
        "// GENERATED by host/training/train.py -- DO NOT EDIT BY HAND.",
        "// Regenerate with: python3 host/training/train.py",
        f"// seed:           {cfg.seed}",
        f"// config_sha256:  {config_sha256(cfg)}",
        f"// weights_sha256: {weights_sha256(p32)}",
        f"// architecture:   3 -> {h1} -> {h2} -> {h3} (ReLU), 3 early-exit heads, clamp [0,1]",
        "// layout:         row-major, W[out][in] flattened as W[o*IN + i]; head k = HW_k . h_k + HB_k",
        "// inputs:         range/100, own_v/30, max(closing,0)/30",
        "#ifndef BULKHEAD_NN_WEIGHTS_H",
        "#define BULKHEAD_NN_WEIGHTS_H",
        "",
        "namespace bh {",
        "",
        "constexpr int NN_IN = 3;",
        f"constexpr int NN_H1 = {h1};",
        f"constexpr int NN_H2 = {h2};",
        f"constexpr int NN_H3 = {h3};",
        f"constexpr unsigned NN_SEED = {cfg.seed}u;",
        "",
    ]
    dims = {1: ("NN_H1", "NN_IN", cfg.hidden[0], N_IN), 2: ("NN_H2", "NN_H1", cfg.hidden[1], cfg.hidden[0]),
            3: ("NN_H3", "NN_H2", cfg.hidden[2], cfg.hidden[1])}
    for k in (1, 2, 3):
        o_sym, i_sym, o_n, i_n = dims[k]
        out.append(_fmt_array(f"NN_W{k}", f"{o_sym} * {i_sym}", p32[f"W{k}"].reshape(-1), i_n))
        out.append(_fmt_array(f"NN_B{k}", o_sym, p32[f"b{k}"], 8))
        out.append(_fmt_array(f"NN_HW{k}", o_sym, p32[f"HW{k}"], 8))
        out.append(_fmt_array(f"NN_HB{k}", "1", p32[f"HB{k}"], 1))
        out.append("")
    out += ["}  // namespace bh", "", "#endif  // BULKHEAD_NN_WEIGHTS_H", ""]
    return "\n".join(out)


def render_golden_inc(vectors, cfg, p32):
    lines = [
        "// SPDX-License-Identifier: Apache-2.0",
        "// GENERATED by host/training/train.py -- DO NOT EDIT BY HAND.",
        f"// seed: {cfg.seed}  config_sha256: {config_sha256(cfg)}",
        f"// weights_sha256: {weights_sha256(p32)}",
        "// columns: range_m, own_v, closing, head1, head2, head3 (float32 Python reference)",
        f"static constexpr int NN_GOLDEN_N = {len(vectors)};",
        "static constexpr float NN_GOLDEN[NN_GOLDEN_N][6] = {",
    ]
    for v in vectors:
        cols = [v["range"], v["own_v"], v["closing"]] + list(v["head"])
        lines.append("    {" + ", ".join(fmt_f32(c) for c in cols) + "},")
    lines += ["};", ""]
    return "\n".join(lines)


def golden_json(vectors, cfg, p32):
    return {
        "schema": "bulkhead.nn_golden/1",
        "seed": cfg.seed,
        "config_sha256": config_sha256(cfg),
        "weights_sha256": weights_sha256(p32),
        "dtype": "float32",
        "feature_norm": {"range": R_NORM, "own_v": V_NORM, "closing": V_NORM},
        "note": "closing is clamped at 0 before normalisation; head outputs are clamped to [0,1]",
        "vectors": vectors,
    }


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def run(cfg, header_path, golden_inc_path, out_dir, verbose=True, enforce=True):
    t0 = time.time()
    params, history, rngs = train(cfg, verbose=verbose)
    p32 = to_f32(params)
    metrics, _ = evaluate(p32, cfg, rngs)
    vectors = make_golden(p32, cfg, rngs)
    full = {
        "schema": "bulkhead.nn_metrics/1",
        "what": "held-out MAE of each early-exit head against the noise-free risk label, "
                "noisy radar inputs, float32 reference forward pass",
        "seed": cfg.seed,
        "config": config_dict(cfg),
        "config_sha256": config_sha256(cfg),
        "weights_sha256": weights_sha256(p32),
        "min_margin_ratio_required": MIN_MARGIN_RATIO,
        "mae_per_head": head_maes(metrics),
        "metrics": metrics,
        "history": history,
        "provenance": {"numpy": np.__version__, "python": platform.python_version(),
                       "train_seconds": round(time.time() - t0, 1)},
    }
    write_text(header_path, render_header(p32, cfg))
    write_text(golden_inc_path, render_golden_inc(vectors, cfg, p32))
    out_dir = Path(out_dir)
    write_text(out_dir / "golden.json", json.dumps(golden_json(vectors, cfg, p32), indent=1) + "\n")
    write_text(out_dir / "metrics.json", json.dumps(full, indent=1) + "\n")
    if enforce:
        check_ordering(metrics)
    return full


def parse_args(argv):
    d = Config()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=d.seed)
    ap.add_argument("--epochs", type=int, default=d.epochs)
    ap.add_argument("--hidden", type=int, nargs=3, default=list(d.hidden), metavar=("H1", "H2", "H3"))
    ap.add_argument("--header", default=str(REPO_ROOT / "guest/common/nn_weights.h"))
    ap.add_argument("--golden-inc", default=str(REPO_ROOT / "guest/tests/nn_golden.inc"))
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "host/training/out"))
    ap.add_argument("--quiet", action="store_true")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(sys.argv[1:] if argv is None else argv)
    cfg = Config(seed=a.seed, epochs=a.epochs, hidden=tuple(a.hidden))
    try:
        full = run(cfg, a.header, a.golden_inc, a.out_dir, verbose=not a.quiet)
    except AssertionError as e:
        print(f"FAIL: head ordering/margin check: {e}", file=sys.stderr)
        return 1
    m = full["mae_per_head"]
    print(f"held-out MAE  head1 {m[0]!r}  head2 {m[1]!r}  head3 {m[2]!r}")
    print(f"weights_sha256 {full['weights_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
