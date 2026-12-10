# Postmortem bulkhead-F12-seed1

provider: templated  (checker: 8/8 sentences grounded)

- The fault was injected: fault F12 started: stack smash in a tenant [evt:E000331]
- 3 ms after the fault started: infotainment (pid 3327) died on signal 6 [evt:E000333] [evt:E000331]
- 3 ms after the fault started: restart of infotainment scheduled in 50 ms [evt:E000334] [evt:E000331]
- 84 ms after the fault started: infotainment is up and heartbeating (pid 3330) [evt:E000336] [evt:E000331]
- 5721 ms after the fault started: vehicle stopped with 5.12 m margin [evt:E000339] [evt:E000331]
- Outcome: scenario ended: stopped, final gap 5.12 m [evt:E000338]
- Safety-loop deadline misses during the fault: 1 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
