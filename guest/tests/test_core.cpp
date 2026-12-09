// SPDX-License-Identifier: Apache-2.0
// Unit tests for the portable core (plant, AEB rule, arbiter, ring). No OS services needed.
#include <cassert>
#include <cstdio>

#include "../common/plant.hpp"

using namespace bh;

static int g_fail = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); ++g_fail; } } while (0)

// Closed loop at 5 ms with a given brake policy; returns the plant at the end.
template <class F> static Plant run(uint32_t seed, F policy, double max_t = 30.0) {
    Plant p; PlantCfg c; c.seed = seed; p.reset(c); p.start();
    for (double t = 0; t < max_t && p.phase == PH_RUNNING; t += 0.005) {
        float r, cl, ov; p.radar(r, cl, ov);
        for (int i = 0; i < 5; ++i) p.step(0.001, policy(r, cl));
    }
    return p;
}

int main() {
    // 1. No braking: the scenario ends in a crash (the AEB is needed).
    Plant n = run(1, [](float, float) { return 0.0f; });
    CHECK(n.phase == PH_CRASHED);

    // 2. Rule-only AEB stops with margin across many noise seeds.
    double worst = 1e9;
    for (uint32_t s = 1; s <= 50; ++s) {
        Plant p = run(s, [](float r, float c) { return rule_brake(r, c); });
        CHECK(p.phase == PH_STOPPED);
        if (p.gap < worst) worst = p.gap;
    }
    printf("rule-only AEB worst stopping margin over 50 seeds: %.2f m\n", worst);
    CHECK(worst > 1.0);

    // 3. If the controller dies when braking is needed (after 1.5 s of coasting, gap about 60 m), the comfort-limited
    //    failsafe level alone is NOT enough: the car crashes. (This is the model assumption behind F01/F05 in Monolith.)
    {
        Plant p; PlantCfg c; c.seed = 1; p.reset(c); p.start();
        for (int ms = 0; ms < 30000 && p.phase == PH_RUNNING; ++ms) p.step(0.001, ms < 1650 ? 0.0 : DEADMAN_BRAKE);
        CHECK(p.phase == PH_CRASHED);
    }

    // 4. Asymmetric authority: advice never reduces the rule command; it never exceeds AI_CAP on its own.
    for (float rule = 0; rule <= 1.0f; rule += 0.1f)
        for (float risk = -1; risk <= 2; risk += 0.1f) {
            float with = arbitrate(rule, true, risk), without = arbitrate(rule, false, risk);
            CHECK(with >= rule - 1e-6f);
            CHECK(without == rule);
            CHECK(with <= (rule > AI_CAP ? rule : AI_CAP) + 1e-6f);
        }
    CHECK(arbitrate(0.0f, true, 1.0f) <= AI_CAP + 1e-6f);

    // 5. Rule properties: no closing speed, no brake; hard brake close and closing; monotone in closing speed.
    CHECK(rule_brake(50.0f, 0.0f) == 0.0f);
    CHECK(rule_brake(50.0f, -5.0f) == 0.0f);
    CHECK(rule_brake(6.0f, 10.0f) == 1.0f);
    float prev = 0; for (float c = 0; c < 30; c += 0.5f) { float b = rule_brake(40.0f, c); CHECK(b >= prev - 1e-6f); prev = b; }

    // 6. Ring: push/pop order, overflow counts drops and never blocks.
    static Ring<int, 8> ring;
    for (int i = 0; i < 12; ++i) ring.push(i);
    CHECK(ring.dropped.load() == 4);
    int v, k = 0; while (ring.pop(v)) CHECK(v == k++);
    CHECK(k == 8);

    // 7. Determinism: same seed, same measurements.
    Plant a, b; PlantCfg c; c.seed = 7; a.reset(c); b.reset(c); a.start(); b.start();
    for (int i = 0; i < 100; ++i) { float r1, c1, o1, r2, c2, o2; a.radar(r1, c1, o1); b.radar(r2, c2, o2); CHECK(r1 == r2 && c1 == c2); a.step(0.005, 0.2); b.step(0.005, 0.2); }

    if (g_fail) { printf("%d failure(s)\n", g_fail); return 1; }
    printf("test_core: all checks passed\n");
    return 0;
}
