# Postmortem monolith-F09-seed1

provider: templated  (checker: 5/5 sentences grounded)

- The fault was injected: fault F09 started: message flood to aiperc's channel for 2.5 s [evt:E000799]
- 5743 ms after the fault started: vehicle stopped with 5.11 m margin [evt:E000802] [evt:E000799]
- Outcome: scenario ended: stopped, final gap 5.11 m [evt:E000801]
- Safety-loop deadline misses during the fault: 0 [metrics]
- The vehicle did not crash and stopped with a margin of 5.11 m [metrics]
