// SPDX-License-Identifier: Apache-2.0
// Binary wire structs and shared-memory layout. See docs/PROTOCOL.md sections 2-3 for the contract.
#pragma once
#include <atomic>
#include <cstdint>
#include <cstring>

namespace bh {

// Event/ring producers. One ring per producing thread (SPSC), so no producer ever blocks another.
enum Src : uint8_t { SRC_SIMHW, SRC_SIMHW_IO, SRC_BRAKECTL, SRC_BRAKECTL_AI, SRC_AIPERC, SRC_INFO, SRC_CHAOS, SRC_SUP, SRC_COUNT };

enum Phase : int32_t { PH_IDLE, PH_READY, PH_RUNNING, PH_STOPPED, PH_CRASHED };
enum ProcState : int32_t { PS_DOWN, PS_STARTING, PS_UP, PS_HUNG, PS_RESTARTING, PS_DISABLED };
enum Mode : int32_t { MODE_BULKHEAD = 0, MODE_MONOLITH = 1 };

#pragma pack(push, 1)
struct RadarFrame { int64_t ts_ns; uint32_t seq; float range_m, closing_mps, own_v_mps; uint32_t phase; };
struct BrakeCmd { int64_t ts_ns; uint32_t seq; float brake; uint32_t tag; };  // tag: 1 brakectl, other = not the safety controller
struct StatusFrame {
    int32_t phase; uint32_t flags;  // flags: bit0 deadman tripped
    double t_s, car_x, car_v, car_a, obs_x, obs_v, gap, min_gap;
    float brake_cmd, brake_applied; int32_t brake_src; int32_t writers;  // src: 0 none 1 brakectl 2 deadman 3 other
    int32_t deadman_ms_left; int32_t pad;
};
struct CtlCmd { uint32_t op; uint32_t seed; uint32_t kind; float v0, gap0; };  // op 1 config, 2 reset, 3 start; kind 0 approach, 1 cruise
#pragma pack(pop)
enum : uint32_t { CTL_CONFIG = 1, CTL_RESET = 2, CTL_START = 3 };
constexpr uint32_t BRAKE_TAG_SAFETY = 1;

// Message-passing payloads (first word is the type).
enum : uint32_t { MSG_ADVICE = 1, MSG_CHAOS = 2, MSG_PING = 3 };
struct AdviceReq { uint32_t type; uint32_t seq; float range_m, own_v, closing; uint32_t budget_us; };
struct AdviceResp { uint32_t type; uint32_t seq; float risk; int32_t stage; uint32_t svc_us; };
enum ChaosOp : int32_t { OP_CRASH = 1, OP_HANG, OP_LEAK, OP_SPIN, OP_STACK_SMASH, OP_FORK, OP_SET_CLOCK, OP_DISK, OP_FLOOD, OP_OPEN_BRAKE, OP_CONNECT_SAFETY };
struct ChaosReq { uint32_t type; int32_t op; int32_t a, b; };  // a,b: op-specific parameters
struct ChaosResp { uint32_t type; int32_t status; int32_t err; int32_t n; };  // status 0 = done/blocked-info below

struct LatRec { int64_t release_ns; uint32_t resp_us; uint32_t flags; };
struct EventRec {
    int64_t ts_ns; uint8_t sev; uint8_t src; uint8_t pad[6];
    char kind[24]; char proc[16]; char msg[96]; char detail[224];
};

template <class T, uint32_t N>
struct Ring {  // single-producer single-consumer, lock-free, never blocks the producer
    static_assert((N & (N - 1)) == 0, "power of two");
    std::atomic<uint32_t> head{0}, tail{0}, dropped{0};
    T buf[N];
    bool push(const T& v) {
        uint32_t h = head.load(std::memory_order_relaxed);
        if (h - tail.load(std::memory_order_acquire) >= N) { dropped.fetch_add(1, std::memory_order_relaxed); return false; }
        buf[h & (N - 1)] = v;
        head.store(h + 1, std::memory_order_release);
        return true;
    }
    bool pop(T& v) {
        uint32_t t = tail.load(std::memory_order_relaxed);
        if (t == head.load(std::memory_order_acquire)) return false;
        v = buf[t & (N - 1)];
        tail.store(t + 1, std::memory_order_release);
        return true;
    }
};

struct Heartbeat { std::atomic<int64_t> last_ns{0}; std::atomic<uint64_t> count{0}; std::atomic<int32_t> pid{0}; };
enum HbSlot { HB_SIMHW, HB_BRAKECTL, HB_AIPERC, HB_INFO, HB_TELEMETRY, HB_CHAOS, HB_MONOLITH, HB_COUNT };

struct ProcEntry {
    char name[16]; char type[24];
    std::atomic<int32_t> pid{0}, state{PS_DOWN}, restarts{0};
    int32_t prio = 0, cpu = -1;
};
constexpr int MAX_PROCS = 10;

struct ArmRec {  // written by supervisor (control channel), read by chaos
    std::atomic<uint32_t> seq{0};
    int32_t fault = 0; float at_s = 1.0f; int32_t when = 0;  // when: 0 time, 1 brake_onset
    int32_t params[4] = {0, 0, 0, 0};
};

struct SvcEntry { char name[16]; std::atomic<int32_t> pid{0}, chid{0}; };  // QNX service directory (ChannelCreate ids)

struct AiStat { std::atomic<int32_t> state{0}, stage{0}, budget_pct{100}; std::atomic<float> risk{0}; std::atomic<int64_t> last_ns{0}; };  // state 0 none 1 ok 2 stale

struct Shared {
    uint32_t magic;
    std::atomic<uint32_t> deadline_us{2500}, period_us{5000};
    std::atomic<int32_t> mode{MODE_BULKHEAD}, ai_budget_pct{100};
    std::atomic<int64_t> t_start_ns{0};
    char platform[16]; char build[40];
    Heartbeat hb[HB_COUNT];
    ProcEntry procs[MAX_PROCS];
    std::atomic<uint32_t> procs_version{0};
    ArmRec arm;
    SvcEntry svc[6];
    AiStat ai;
    Ring<LatRec, 4096> lat;
    Ring<EventRec, 256> ev[SRC_COUNT];
};
constexpr uint32_t SHARED_MAGIC = 0xB01DBEAD;
static_assert(std::atomic<int64_t>::is_always_lock_free && std::atomic<float>::is_always_lock_free, "shared atomics must be lock-free");

}  // namespace bh
