// SPDX-License-Identifier: Apache-2.0
//
// Unit test for guest/common/nn.hpp. No framework, no files read at run time.
//   g++     -std=c++17 -O2 -Wall -Wextra -Werror guest/tests/test_nn.cpp -o /tmp/test_nn && /tmp/test_nn
//   clang++ -std=c++17 -O2 -Wall -Wextra -Werror guest/tests/test_nn.cpp -o /tmp/test_nn_clang && /tmp/test_nn_clang
//
// 1. C++ output == Python float32 reference (golden vectors, nn_golden.inc) within 1e-5 for every head.
// 2. Held-out MAE on a freshly generated pseudo-random set (LCG below, NOT the Python data) is strictly
//    decreasing head1 > head2 > head3 with a clear ratio.
// 3. API contract: nn_begin/nn_step/nn_macs, nn_step returns false after stage 3, trivially copyable state,
//    closing clamp, NaN/inf robustness.
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <limits>
#include <type_traits>

#include "../common/nn.hpp"
#include "nn_golden.inc"

#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            std::fprintf(stderr, "CHECK FAILED: %s  (%s:%d)\n", #cond, __FILE__, __LINE__); \
            std::exit(1);                                                                \
        }                                                                                \
    } while (0)

static_assert(std::is_trivially_copyable<bh::NNState>::value, "NNState must be trivially copyable");
static_assert(sizeof(bh::NNState) == sizeof(float) * (bh::NN_MAX_HIDDEN + 2), "NNState has unexpected padding/fields");
static_assert(bh::NN_STAGES == 3, "three early-exit heads");

namespace {

// 64-bit LCG (Knuth MMIX constants); top 24 bits -> uniform in [0,1).
struct Lcg {
    std::uint64_t s;
    explicit Lcg(std::uint64_t seed) : s(seed) {}
    double uni() {
        s = s * 6364136223846793005ULL + 1442695040888963407ULL;
        return static_cast<double>(s >> 40) / 16777216.0;
    }
    double uni(double lo, double hi) { return lo + (hi - lo) * uni(); }
    double gauss() {  // Irwin-Hall: sum of 12 uniforms - 6 ~ N(0,1), no libm needed
        double a = 0.0;
        for (int i = 0; i < 12; ++i) a += uni();
        return a - 6.0;
    }
};

double risk_true(double range, double vc) {
    if (vc < 0.0) vc = 0.0;
    const double r = range > 0.5 ? range : 0.5;
    double x = (vc * vc / (2.0 * r)) / 8.0;  // A_MAX = 8 m/s^2 (PROTOCOL.md section 2)
    if (x < 0.0) x = 0.0;
    if (x > 1.0) x = 1.0;
    return x;
}

double dabs(double x) { return x < 0.0 ? -x : x; }

void test_golden() {
    CHECK(NN_GOLDEN_N >= 50);
    double worst = 0.0;
    for (int i = 0; i < NN_GOLDEN_N; ++i) {
        bh::NNState s;
        bh::nn_begin(s, NN_GOLDEN[i][0], NN_GOLDEN[i][1], NN_GOLDEN[i][2]);
        CHECK(s.stage == 0);
        CHECK(s.risk == -1.0f);
        for (int k = 0; k < bh::NN_STAGES; ++k) {
            CHECK(bh::nn_step(s));
            CHECK(s.stage == k + 1);
            const double d = dabs(static_cast<double>(s.risk) - static_cast<double>(NN_GOLDEN[i][3 + k]));
            if (d > worst) worst = d;
            if (!(d <= 1e-5)) {
                std::fprintf(stderr, "golden %d head %d: C++ %.9g vs Python %.9g (|d|=%.3g)\n", i, k + 1,
                             static_cast<double>(s.risk), static_cast<double>(NN_GOLDEN[i][3 + k]), d);
            }
            CHECK(d <= 1e-5);
        }
    }
    std::printf("golden: %d vectors x 3 heads, max |C++ - Python| = %.3g (limit 1e-5)\n", NN_GOLDEN_N, worst);
}

void test_mae_improves_with_depth() {
    const int N = 100000;
    Lcg rng(0x5EEDB01DULL);
    double sum[bh::NN_STAGES] = {0.0, 0.0, 0.0};
    for (int n = 0; n < N; ++n) {
        const double r = rng.uni(2.0, 120.0);
        const double v = rng.uni(0.0, 30.0);
        const bool stationary = rng.uni() < 0.7;  // same mix as the training distribution
        const double vc = stationary ? v : rng.uni() * v;
        const double y = risk_true(r, vc);
        // noisy radar: sigma 0.2 m on range, 0.1 m/s on closing speed (PROTOCOL.md section 2)
        const double rn = r + 0.2 * rng.gauss();
        const double vcn = vc + 0.1 * rng.gauss();
        bh::NNState s;
        bh::nn_begin(s, static_cast<float>(rn), static_cast<float>(v), static_cast<float>(vcn));
        for (int k = 0; k < bh::NN_STAGES; ++k) {
            CHECK(bh::nn_step(s));
            CHECK(s.risk >= 0.0f && s.risk <= 1.0f);
            sum[k] += dabs(static_cast<double>(s.risk) - y);
        }
    }
    const double m1 = sum[0] / N, m2 = sum[1] / N, m3 = sum[2] / N;
    std::printf("fresh LCG set (n=%d): MAE head1 %.6f  head2 %.6f  head3 %.6f  ratios %.3f %.3f\n", N, m1, m2, m3,
                m1 / m2, m2 / m3);
    CHECK(m1 > m2);
    CHECK(m2 > m3);
    CHECK(m1 > 1.2 * m2);  // clear margin, not just strictly greater
    CHECK(m2 > 1.2 * m3);
    CHECK(m1 < 0.02);      // absolute sanity: 'predict zero' scores ~0.30 on this distribution
    CHECK(m3 < 0.01);
}

void test_api() {
    // macs: hidden layer + head, per stage
    CHECK(bh::nn_macs(0) == static_cast<long>(bh::NN_IN) * bh::NN_H1 + bh::NN_H1);
    CHECK(bh::nn_macs(1) == static_cast<long>(bh::NN_H1) * bh::NN_H2 + bh::NN_H2);
    CHECK(bh::nn_macs(2) == static_cast<long>(bh::NN_H2) * bh::NN_H3 + bh::NN_H3);
    CHECK(bh::nn_macs(0) < bh::nn_macs(1) && bh::nn_macs(1) < bh::nn_macs(2));
    CHECK(bh::nn_macs(-1) == 0 && bh::nn_macs(3) == 0);
    std::printf("nn_macs: stage0 %ld  stage1 %ld  stage2 %ld  (cumulative %ld)\n", bh::nn_macs(0), bh::nn_macs(1),
                bh::nn_macs(2), bh::nn_macs(0) + bh::nn_macs(1) + bh::nn_macs(2));

    // nn_step returns false after stage 3 and leaves the state untouched
    bh::NNState s;
    bh::nn_begin(s, 90.0f, 20.0f, 20.0f);
    CHECK(s.stage == 0 && s.risk == -1.0f);
    CHECK(bh::nn_step(s));
    CHECK(bh::nn_step(s));
    CHECK(bh::nn_step(s));
    CHECK(s.stage == bh::NN_STAGES);
    bh::NNState before;
    std::memcpy(&before, &s, sizeof(s));
    CHECK(!bh::nn_step(s));
    CHECK(!bh::nn_step(s));
    CHECK(std::memcmp(&before, &s, sizeof(s)) == 0);

    // nn_begin fully rewinds a used state
    bh::nn_begin(s, 90.0f, 20.0f, 20.0f);
    CHECK(s.stage == 0 && s.risk == -1.0f);
    CHECK(bh::nn_step(s));

    // copying the state mid-inference (anytime hand-off) continues identically
    bh::NNState a;
    bh::nn_begin(a, 40.0f, 18.0f, 18.0f);
    CHECK(bh::nn_step(a));
    bh::NNState b = a;
    CHECK(bh::nn_step(a));
    CHECK(bh::nn_step(a));
    CHECK(bh::nn_step(b));
    CHECK(bh::nn_step(b));
    CHECK(std::memcmp(&a, &b, sizeof(a)) == 0);

    // closing speed is clamped at 0: slightly negative noisy closing == 0
    bh::NNState c0, c1;
    bh::nn_begin(c0, 45.0f, 25.0f, 0.0f);
    bh::nn_begin(c1, 45.0f, 25.0f, -0.05f);
    while (bh::nn_step(c0)) {}
    while (bh::nn_step(c1)) {}
    CHECK(c0.risk == c1.risk);

    // sanity of the physics at the PROTOCOL scenario start (range 90, v 20 -> risk_true 0.2778)
    bh::NNState p;
    bh::nn_begin(p, 90.0f, 20.0f, 20.0f);
    while (bh::nn_step(p)) {}
    CHECK(dabs(static_cast<double>(p.risk) - risk_true(90.0, 20.0)) < 0.02);
    bh::NNState q;
    bh::nn_begin(q, 5.0f, 20.0f, 20.0f);  // at R_SAFE, full speed: certain collision risk
    while (bh::nn_step(q)) {}
    CHECK(q.risk > 0.99f);
    bh::NNState z;
    bh::nn_begin(z, 100.0f, 0.0f, 0.0f);  // standing still: no risk
    while (bh::nn_step(z)) {}
    CHECK(z.risk < 0.02f);
}

void test_nonfinite_inputs() {
    const float nanv = std::numeric_limits<float>::quiet_NaN();
    const float inf = std::numeric_limits<float>::infinity();
    const float bad[][3] = {{nanv, 20.0f, 20.0f}, {50.0f, nanv, 20.0f}, {50.0f, 20.0f, nanv},
                            {inf, 20.0f, 20.0f},  {-inf, 20.0f, 20.0f}, {50.0f, inf, inf},
                            {0.0f, 0.0f, 0.0f},   {-10.0f, 20.0f, 20.0f}, {1e30f, 1e30f, 1e30f}};
    for (const auto& in : bad) {
        bh::NNState s;
        bh::nn_begin(s, in[0], in[1], in[2]);
        while (bh::nn_step(s)) {
            CHECK(s.risk >= 0.0f && s.risk <= 1.0f);  // false for NaN, so NaN would fail here
        }
        CHECK(s.stage == bh::NN_STAGES);
    }
    std::printf("non-finite / out-of-range inputs: risk always in [0,1]\n");
}

}  // namespace

int main() {
    test_golden();
    test_mae_improves_with_depth();
    test_api();
    test_nonfinite_inputs();
    std::printf("test_nn: ALL PASSED\n");
    return 0;
}
