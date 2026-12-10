# Postmortem bulkhead-F01-seed1

provider: templated  (checker: 9/9 sentences grounded)

- The fault was injected: fault F01 started: SIGKILL the safety controller [evt:E000059]
- 7 ms after the fault started: brakectl (pid 3066) died on signal 9 [evt:E000061] [evt:E000059]
- 7 ms after the fault started: restart of brakectl scheduled in 50 ms [evt:E000062] [evt:E000059]
- 65 ms after the fault started: brake device written by a non-safety writer (pid 3071, tag 1); 2 writers active [evt:E000065] [evt:E000059]
- 78 ms after the fault started: brakectl is up and heartbeating (pid 3071) [evt:E000066] [evt:E000059]
- 5284 ms after the fault started: vehicle stopped with 5.11 m margin [evt:E000068] [evt:E000059]
- Outcome: scenario ended: stopped, final gap 5.11 m [evt:E000067]
- Safety-loop deadline misses during the fault: 9 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
