# Postmortem monolith-F03-seed1

provider: templated  (checker: 5/5 sentences grounded)

- The fault was injected: fault F03 started: fork bomb (bounded to 200 children) [evt:E000560]
- 5734 ms after the fault started: vehicle stopped with 5.12 m margin [evt:E000564] [evt:E000560]
- Outcome: scenario ended: stopped, final gap 5.12 m [evt:E000563]
- Safety-loop deadline misses during the fault: 1 [metrics]
- The vehicle did not crash and stopped with a margin of 5.12 m [metrics]
