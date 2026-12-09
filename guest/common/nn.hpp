// SPDX-License-Identifier: Apache-2.0
//
// Anytime neural collision-risk estimator: header-only C++17 inference for the network trained by
// host/training/train.py (weights in nn_weights.h, GENERATED).
//
//   3 -> NN_H1 -> NN_H2 -> NN_H3, ReLU hidden layers, one early-exit head after every hidden layer:
//   head k = clamp(HW_k . h_k + HB_k, 0, 1).
//
// "Anytime": the caller runs nn_step() as many times as its time budget allows (1..NN_STAGES) and
// reads state.risk, which is the output of the most recently completed head. Deeper stage = lower
// held-out error (see host/training/out/metrics.json), but more multiply-accumulates (nn_macs()).
//
// Properties: no heap, no exceptions, no iostream, no <cmath>, no std::function, no globals that
// change. NNState is trivially copyable. All functions are pure apart from the NNState they are given,
// so they are thread-safe as long as each thread uses its own NNState.
//
// Inputs are RADAR measurements (PROTOCOL.md section 2). Features: range/100, own_v/30,
// max(closing, 0)/30. A NaN/inf input never produces UB; a NaN risk collapses to 0.0 (the clamp
// treats NaN as "no risk advice"), which can only mean "AI adds no braking".
#ifndef BULKHEAD_NN_HPP
#define BULKHEAD_NN_HPP

#include "nn_weights.h"

namespace bh {

constexpr int NN_STAGES = 3;

constexpr int nn_max3(int a, int b, int c) {
    return (a > b ? (a > c ? a : c) : (b > c ? b : c));
}
constexpr int NN_MAX_HIDDEN = nn_max3(NN_H1, NN_H2, NN_H3);
static_assert(NN_MAX_HIDDEN >= NN_IN, "act[] also holds the 3 normalised inputs before stage 0");

struct NNState {
    float act[NN_MAX_HIDDEN];  // before stage 0: act[0..2] = normalised inputs; then the last hidden layer
    int stage;                 // number of completed stages, 0..NN_STAGES
    float risk;                // risk of the most recently completed head, [0,1]; -1 before stage 1
};

namespace nn_detail {

inline float relu(float x) { return x > 0.0f ? x : 0.0f; }  // NaN -> 0

inline float clamp01(float x) {
    if (!(x > 0.0f)) return 0.0f;  // also catches NaN
    if (x > 1.0f) return 1.0f;
    return x;
}

// out[o] = relu(b[o] + sum_i w[o*IN + i] * in[i]); accumulation order is fixed (bias, then i = 0..IN-1)
// and is mirrored by train.py's float32 reference, so results agree to float rounding.
template <int IN, int OUT>
inline void dense_relu(const float* w, const float* b, const float* in, float* out) {
    for (int o = 0; o < OUT; ++o) {
        float acc = b[o];
        for (int i = 0; i < IN; ++i) acc += w[o * IN + i] * in[i];
        out[o] = relu(acc);
    }
}

template <int N>
inline float head(const float* hw, float hb, const float* h) {
    float acc = hb;
    for (int j = 0; j < N; ++j) acc += hw[j] * h[j];
    return clamp01(acc);
}

}  // namespace nn_detail

// Stores the normalised inputs and rewinds the state: stage = 0, risk = -1.
inline void nn_begin(NNState& s, float range_m, float own_v, float closing_mps) {
    for (int i = 0; i < NN_MAX_HIDDEN; ++i) s.act[i] = 0.0f;
    const float vc = closing_mps > 0.0f ? closing_mps : 0.0f;  // vc = max(closing, 0)
    s.act[0] = range_m / 100.0f;
    s.act[1] = own_v / 30.0f;
    s.act[2] = vc / 30.0f;
    s.stage = 0;
    s.risk = -1.0f;
}

// Runs the next hidden layer and its exit head. Updates s.risk and s.stage and returns true; returns
// false (state untouched) if all NN_STAGES were already done (or stage is out of range).
inline bool nn_step(NNState& s) {
    if (s.stage < 0 || s.stage >= NN_STAGES) return false;
    float out[NN_MAX_HIDDEN] = {};
    float r = 0.0f;
    switch (s.stage) {
        case 0:
            nn_detail::dense_relu<NN_IN, NN_H1>(NN_W1, NN_B1, s.act, out);
            r = nn_detail::head<NN_H1>(NN_HW1, NN_HB1[0], out);
            break;
        case 1:
            nn_detail::dense_relu<NN_H1, NN_H2>(NN_W2, NN_B2, s.act, out);
            r = nn_detail::head<NN_H2>(NN_HW2, NN_HB2[0], out);
            break;
        default:
            nn_detail::dense_relu<NN_H2, NN_H3>(NN_W3, NN_B3, s.act, out);
            r = nn_detail::head<NN_H3>(NN_HW3, NN_HB3[0], out);
            break;
    }
    for (int i = 0; i < NN_MAX_HIDDEN; ++i) s.act[i] = out[i];
    s.risk = r;
    ++s.stage;
    return true;
}

// Multiply-accumulates for stage `stage` (0-based): hidden layer (IN*OUT) plus its exit head (OUT).
// Biases, ReLU and clamp are not counted. Returns 0 for an out-of-range stage.
inline long nn_macs(int stage) {
    switch (stage) {
        case 0: return static_cast<long>(NN_IN) * NN_H1 + NN_H1;
        case 1: return static_cast<long>(NN_H1) * NN_H2 + NN_H2;
        case 2: return static_cast<long>(NN_H2) * NN_H3 + NN_H3;
        default: return 0;
    }
}

}  // namespace bh

#endif  // BULKHEAD_NN_HPP
