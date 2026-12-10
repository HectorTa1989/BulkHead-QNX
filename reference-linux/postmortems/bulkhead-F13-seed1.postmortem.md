# Postmortem bulkhead-F13-seed1

provider: templated  (checker: 5/5 sentences grounded)

- The fault was injected: fault F13 started: disk flood (up to 64 MB) [evt:E000362]
- 5760 ms after the fault started: vehicle stopped with 5.13 m margin [evt:E000366] [evt:E000362]
- Outcome: scenario ended: stopped, final gap 5.13 m [evt:E000365]
- Safety-loop deadline misses during the fault: 2 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
