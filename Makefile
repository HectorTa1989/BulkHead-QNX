# SPDX-License-Identifier: Apache-2.0
# Bulkhead build.  Two platforms share every line of service code:
#   make linux   Linux REFERENCE build (development + logic tests; not QNX)
#   make qnx     QNX Neutrino 8.0 x86_64 build (needs your own SDP: `source ~/qnx800/qnxsdp-env.sh`)
PLATFORM ?= linux
BUILD    := build/$(PLATFORM)
GITREV   := $(shell git rev-parse --short HEAD 2>/dev/null || echo dev)

ifeq ($(PLATFORM),qnx)
  CXX      := qcc -Vgcc_ntox86_64 -lang-c++
  PLATFORM_FLAGS := -D_QNX_SOURCE
  PLATSRC  := guest/platform/plat_qnx.cpp
  LDLIBS   := -lsocket
else
  CXX      ?= g++
  PLATSRC  := guest/platform/plat_linux.cpp
  LDLIBS   := -lrt
endif
CXXFLAGS ?= -std=c++17 -O2 -g -Wall -Wextra -fstack-protector-strong -pthread -DBH_BUILD='"$(GITREV)"'

HDRS   := $(wildcard guest/common/*.hpp guest/common/*.h guest/platform/*.hpp)
COMMON := guest/common/runtime.cpp $(PLATSRC)
HOOKS  := guest/common/hooks.cpp
SVCS   := supervisor simhw brakectl aiperc infotainment chaos telemetry
BINS   := $(addprefix $(BUILD)/,$(SVCS) monolith)

.PHONY: all linux qnx test test-guest test-host clean
all: $(BINS)
linux:
	$(MAKE) PLATFORM=linux all
qnx:
	$(MAKE) PLATFORM=qnx all

$(BUILD)/supervisor: guest/supervisor/supervisor.cpp $(COMMON)
$(BUILD)/simhw: guest/simhw/simhw.cpp $(COMMON)
$(BUILD)/brakectl: guest/brakectl/brakectl.cpp $(COMMON)
$(BUILD)/aiperc: guest/aiperc/aiperc.cpp $(COMMON) $(HOOKS)
$(BUILD)/infotainment: guest/infotainment/infotainment.cpp $(COMMON) $(HOOKS)
$(BUILD)/chaos: guest/chaos/chaos.cpp $(COMMON)
$(BUILD)/telemetry: guest/telemetry/telemetry.cpp $(COMMON)
# Monolith: the same three service sources, compiled WITHOUT their own main(), plus one thin main().
$(BUILD)/monolith: guest/monolith/monolith.cpp guest/brakectl/brakectl.cpp guest/aiperc/aiperc.cpp guest/infotainment/infotainment.cpp $(COMMON) $(HOOKS) $(HDRS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(PLATFORM_FLAGS) -DBH_NO_MAIN -o $@ $(filter %.cpp,$^) $(LDLIBS)

$(BUILD)/%: $(HDRS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(PLATFORM_FLAGS) -o $@ $(filter %.cpp,$^) $(LDLIBS)

test: test-guest test-host
test-guest:
	@mkdir -p build/test
	g++ -std=c++17 -O2 -Wall -Wextra -Werror guest/tests/test_nn.cpp -o build/test/test_nn && build/test/test_nn
	g++ -std=c++17 -O2 -Wall -Wextra -Werror guest/tests/test_core.cpp -o build/test/test_core && build/test/test_core
test-host:
	cd host/training && python3 -m unittest -q
	cd host/bulkhead-gauntlet && python3 -m unittest discover -q -s tests -t .
	cd host/incident-commander && python3 -m unittest discover -q -s tests
	cd host/bulkhead-report && python3 -m unittest discover -q -s tests
	cd host/bulkhead-dashboard && python3 -m unittest discover -q -s tests
clean:
	rm -rf build
