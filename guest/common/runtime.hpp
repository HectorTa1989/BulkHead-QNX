// SPDX-License-Identifier: Apache-2.0
// Shared-memory attach, event emission, tiny helpers. No allocation in emit().
#pragma once
#include <atomic>
#include <cstdarg>
#include <cstdio>
#include <string>

#include "proto.hpp"

namespace bh {

Shared* shared_create(const char* platform, const char* build);  // supervisor only: creates /bh_shared
Shared* shared();                                                  // attach (once per process)

// Emit a structured event into this producer's ring. detail must be a JSON object text (or empty).
// Safe to call from any thread that owns `src`'s ring. Never blocks.
void emit(Src src, const char* kind, int sev, const char* proc, const char* detail_json, const char* fmt, ...)
    __attribute__((format(printf, 6, 7)));

// Liveness heartbeat for the supervisor (hung-process detection). Uses the platform monotonic clock.
void beat(int slot);

void appendf(std::string& out, const char* fmt, ...) __attribute__((format(printf, 2, 3)));
void json_escape_append(std::string& out, const char* s);

}  // namespace bh
