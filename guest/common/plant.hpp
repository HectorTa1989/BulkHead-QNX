// SPDX-License-Identifier: Apache-2.0
// Vehicle plant + AEB rule. Pure, deterministic given the seed, no OS calls: unit-tested on any host.
#pragma once
#include <algorithm>
#include <cmath>
#include <random>

#include "params.hpp"
#include "proto.hpp"

namespace bh {

struct PlantCfg { uint32_t seed = 1; bool cruise = false; double v0 = V0, gap0 = GAP0; };

class Plant {
public:
    int phase = PH_IDLE;
    double t_s = 0, x = 0, v = 0, a = 0, applied = 0, obs_x = 0, obs_v = 0, gap = RADAR_MAX_RANGE, min_gap = 1e9;
    bool cruise = false;

    void reset(const PlantCfg& c) {
        cfg_ = c; rng_.seed(c.seed); cruise = c.cruise;
        t_s = 0; x = 0; v = c.v0; a = 0; applied = 0; obs_v = 0;
        obs_x = c.cruise ? 1e9 : c.gap0;
        gap = obs_x - x; min_gap = gap; phase = PH_READY;
    }
    void start() { if (phase == PH_READY) { phase = PH_RUNNING; t_s = 0; } }

    // Advance by dt seconds with the given brake command (0..1). Frozen unless RUNNING.
    void step(double dt, double cmd) {
        if (phase != PH_RUNNING) return;
        cmd = std::min(1.0, std::max(0.0, cmd));
        applied += (cmd - applied) * std::min(1.0, dt / TAU_ACT);
        a = -applied * A_MAX;
        v = std::max(0.0, v + a * dt);
        x += v * dt; obs_x += obs_v * dt; t_s += dt;
        gap = obs_x - x; min_gap = std::min(min_gap, gap);
        if (!cruise) {
            if (gap <= 0) { phase = PH_CRASHED; }
            else if (v < 0.05) { phase = PH_STOPPED; v = 0; a = 0; }
        }
    }

    // Noisy radar measurement of the current state.
    void radar(float& range, float& closing, float& own_v) {
        std::normal_distribution<float> nr(0.0f, RADAR_SIGMA_RANGE), nc(0.0f, RADAR_SIGMA_CLOSING);
        double g = std::min<double>(gap, RADAR_MAX_RANGE);
        range = (float)std::max(0.1, g + nr(rng_));
        closing = (float)((v - obs_v) + nc(rng_));
        own_v = (float)v;
    }

private:
    PlantCfg cfg_; std::mt19937 rng_{1};
};

// ---- AEB: the independent rule-based "checker" (no AI) and the asymmetric-authority arbiter ----
inline float clampf(float x, float lo, float hi) { return x < lo ? lo : (x > hi ? hi : x); }

inline float rule_brake(float range, float closing) {
    float vc = closing > 0 ? closing : 0;
    if (range - R_SAFE < 0.5f && vc > 0.2f) return 1.0f;  // inside the safety distance and still closing: brake hard until stopped
    float a_req = vc * vc / (2.0f * std::max(range - R_SAFE, 0.5f));
    if (a_req >= 0.75f * A_MAX) return 1.0f;
    if (a_req < 0.45f * A_MAX) return 0.0f;
    return clampf(1.15f * a_req / A_MAX, 0.5f, 1.0f);
}
inline float ai_brake(float risk) { return clampf((risk - 0.5f) * 2.0f, 0.0f, 1.0f); }

// AI may only ADD braking, and never more than AI_CAP. It can never reduce the rule-based command.
inline float arbitrate(float rule, bool ai_fresh, float ai_risk) {
    float b = rule;
    if (ai_fresh) b = std::max(b, std::min(ai_brake(ai_risk), AI_CAP));
    return clampf(b, 0.0f, 1.0f);
}

}  // namespace bh
