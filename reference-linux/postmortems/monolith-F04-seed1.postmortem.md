# Postmortem monolith-F04-seed1

provider: templated  (checker: 5/5 sentences grounded)

- The fault was injected: fault F04 started: memory leak [evt:E000581]
- 5715 ms after the fault started: vehicle stopped with 5.12 m margin [evt:E000585] [evt:E000581]
- Outcome: scenario ended: stopped, final gap 5.12 m [evt:E000584]
- Safety-loop deadline misses during the fault: 2 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
