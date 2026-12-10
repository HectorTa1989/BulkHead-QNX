# Postmortem bulkhead-F04-seed1

provider: templated  (checker: 11/11 sentences grounded)

- The fault was injected: fault F04 started: memory leak [evt:E000137]
- 1647 ms after the fault started: allocation failed after leaking 224 MB (resource limit reached) [evt:E000138] [evt:E000137]
- 1665 ms after the fault started: aiperc (pid 3285) died on signal 6 [evt:E000139] [evt:E000137]
- 1665 ms after the fault started: restart of aiperc scheduled in 50 ms [evt:E000140] [evt:E000137]
- 1692 ms after the fault started: aiperc did not answer within 10 ms (3 consecutive); advice ignored, control loop unaffected [evt:E000141] [evt:E000137]
- 1734 ms after the fault started: aiperc answering again after 4 timeouts [evt:E000143] [evt:E000137]
- 1736 ms after the fault started: aiperc is up and heartbeating (pid 3290) [evt:E000144] [evt:E000137]
- 5700 ms after the fault started: vehicle stopped with 5.16 m margin [evt:E000148] [evt:E000137]
- Outcome: scenario ended: stopped, final gap 5.16 m [evt:E000147]
- Safety-loop deadline misses during the fault: 1 [metrics]
- The vehicle did not crash and stopped with a margin of 5.16 m [metrics]
