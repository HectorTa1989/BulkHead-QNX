// SPDX-License-Identifier: Apache-2.0
// Plant and controller parameters. Mirrors docs/PROTOCOL.md section 2: change both together.
#pragma once
#include <cstdint>

namespace bh {

constexpr float A_MAX = 8.0f;          // m/s^2 at brake = 1
constexpr double TAU_ACT = 0.06;       // s, actuator lag
constexpr float V0 = 20.0f;            // m/s
constexpr float GAP0 = 90.0f;          // m
constexpr float R_SAFE = 5.0f;         // m
constexpr int DEADMAN_MS = 150;        // simhw failsafe timeout
constexpr float DEADMAN_BRAKE = 0.30f; // comfort-limited failsafe, NOT an emergency stop
constexpr float AI_CAP = 0.35f;
constexpr int AI_STALE_MS = 100;
constexpr float RADAR_SIGMA_RANGE = 0.2f;
constexpr float RADAR_SIGMA_CLOSING = 0.1f;
constexpr float RADAR_MAX_RANGE = 150.0f;

constexpr int LOOP_PERIOD_US_DEFAULT = 5000;
constexpr int TELEMETRY_PORT = 7700;
constexpr int CONTROL_PORT = 7701;

// Priorities (QNX 0..255 for FIFO user threads; 63 is the usual user maximum). Final values are decided by
// spike V3; keep them in one place. Linux reference clamps to what the host allows.
constexpr int PRIO_SAFETY = 60;
constexpr int PRIO_SIMHW = 58;
constexpr int PRIO_TELEMETRY = 30;
constexpr int PRIO_AI = 20;       // normal priority of aiperc worker (sporadic high priority)
constexpr int PRIO_AI_LOW = 5;    // sporadic low priority once the budget is spent
constexpr int PRIO_TENANT = 10;
constexpr int PRIO_HARNESS = 40;
constexpr int CPU_SAFETY = 3;     // runmask: the safety loop owns this vCPU (QEMU --cpu=4); Linux ref: last core

}  // namespace bh
