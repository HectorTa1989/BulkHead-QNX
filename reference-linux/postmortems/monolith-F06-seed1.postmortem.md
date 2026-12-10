# Postmortem monolith-F06-seed1

provider: templated  (checker: 6/6 sentences grounded)

- The fault was injected: fault F06 started: deadlock / hang [evt:E000750]
- 51 ms after the fault started: aiperc did not answer within 10 ms (3 consecutive); advice ignored, control loop unaffected [evt:E000751] [evt:E000750]
- 5749 ms after the fault started: vehicle stopped with 5.10 m margin [evt:E000754] [evt:E000750]
- Outcome: scenario ended: stopped, final gap 5.10 m [evt:E000753]
- Safety-loop deadline misses during the fault: 0 [metrics]
- The vehicle did not crash and stopped with a margin of 5.10 m [metrics]
