# Postmortem monolith-F05-seed1

provider: templated  (checker: 7/7 sentences grounded)

- The fault was injected: fault F05 started: segfault mid-transaction [evt:E000602]
- 4 ms after the fault started: monolith (pid 3573) died on signal 11 [evt:E000604] [evt:E000602]
- 147 ms after the fault started: dead-man watchdog tripped: no brake command for 150 ms, applying failsafe brake 0.30 [evt:E000609] [evt:E000602]
- 4722 ms after the fault started: collision: gap -0.01 m, speed 9.16 m/s [evt:E000702] [evt:E000602]
- Outcome: scenario ended: crashed, final gap -0.01 m [evt:E000701]
- Safety-loop deadline misses during the fault: 803 [metrics]
- The vehicle crashed into the obstacle [metrics]
