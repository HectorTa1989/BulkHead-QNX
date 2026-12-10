# Postmortem bulkhead-F09-seed1

provider: templated  (checker: 9/10 sentences grounded)

- The fault was injected: fault F09 started: message flood to aiperc's channel for 2.5 s [evt:E000279]
- 1011 ms after the fault started: infotainment heartbeat stale for 1010 ms (limit 1000 ms) [evt:E000280] [evt:E000279]
- 1021 ms after the fault started: infotainment (pid 3316) died on signal 9 [evt:E000282] [evt:E000279]
- 1021 ms after the fault started: restart of infotainment scheduled in 50 ms [evt:E000283] [evt:E000279]
- 1103 ms after the fault started: infotainment is up and heartbeating (pid 3319) [evt:E000285] [evt:E000279]
- 5744 ms after the fault started: vehicle stopped with 5.11 m margin [evt:E000288] [evt:E000279]
- Outcome: scenario ended: stopped, final gap 5.11 m [evt:E000287]
- Safety-loop deadline misses during the fault: 1 [metrics]
- The vehicle did not crash and stopped with a margin of 5.11 m [metrics]

## Rejected by the checker
- 1011 ms after the fault started: killing hung infotainment so it can be restarted [evt:E000281] [evt:E000279] (restart/recovery claim needs a proc_start/proc_ready/restart event)
