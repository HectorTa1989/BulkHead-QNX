# Postmortem bulkhead-F06-seed1

provider: templated  (checker: 11/12 sentences grounded)

- The fault was injected: fault F06 started: deadlock / hang [evt:E000204]
- 56 ms after the fault started: aiperc did not answer within 10 ms (3 consecutive); advice ignored, control loop unaffected [evt:E000205] [evt:E000204]
- 508 ms after the fault started: aiperc heartbeat stale for 508 ms (limit 500 ms) [evt:E000206] [evt:E000204]
- 518 ms after the fault started: aiperc (pid 3298) died on signal 9 [evt:E000208] [evt:E000204]
- 518 ms after the fault started: restart of aiperc scheduled in 50 ms [evt:E000209] [evt:E000204]
- 589 ms after the fault started: aiperc answering again after 29 timeouts [evt:E000211] [evt:E000204]
- 589 ms after the fault started: aiperc is up and heartbeating (pid 3303) [evt:E000212] [evt:E000204]
- 5748 ms after the fault started: vehicle stopped with 5.09 m margin [evt:E000215] [evt:E000204]
- Outcome: scenario ended: stopped, final gap 5.09 m [evt:E000214]
- Safety-loop deadline misses during the fault: 0 [metrics]
- The vehicle did not crash and stopped with a margin of 5.09 m [metrics]

## Rejected by the checker
- 508 ms after the fault started: killing hung aiperc so it can be restarted [evt:E000207] [evt:E000204] (restart/recovery claim needs a proc_start/proc_ready/restart event)
