# Postmortem bulkhead-F03-seed1

provider: templated  (checker: 5/5 sentences grounded)

- The fault was injected: fault F03 started: fork bomb (bounded to 200 children) [evt:E000111]
- 5731 ms after the fault started: vehicle stopped with 5.12 m margin [evt:E000114] [evt:E000111]
- Outcome: scenario ended: stopped, final gap 5.12 m [evt:E000113]
- Safety-loop deadline misses during the fault: 0 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
