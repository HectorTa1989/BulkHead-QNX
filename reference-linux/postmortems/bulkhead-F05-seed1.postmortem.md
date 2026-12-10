# Postmortem bulkhead-F05-seed1

provider: templated  (checker: 10/10 sentences grounded)

- The fault was injected: fault F05 started: segfault mid-transaction [evt:E000171]
- 2 ms after the fault started: aiperc (pid 3292) died on signal 11 [evt:E000173] [evt:E000171]
- 2 ms after the fault started: restart of aiperc scheduled in 50 ms [evt:E000174] [evt:E000171]
- 50 ms after the fault started: aiperc did not answer within 10 ms (3 consecutive); advice ignored, control loop unaffected [evt:E000175] [evt:E000171]
- 72 ms after the fault started: aiperc answering again after 3 timeouts [evt:E000177] [evt:E000171]
- 73 ms after the fault started: aiperc is up and heartbeating (pid 3296) [evt:E000178] [evt:E000171]
- 5740 ms after the fault started: vehicle stopped with 5.13 m margin [evt:E000180] [evt:E000171]
- Outcome: scenario ended: stopped, final gap 5.13 m [evt:E000179]
- Safety-loop deadline misses during the fault: 0 [metrics]
- The vehicle did not crash and stopped with a margin of 5.13 m [metrics]
