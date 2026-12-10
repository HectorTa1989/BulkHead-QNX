# Postmortem monolith-F01-seed1

provider: templated  (checker: 7/7 sentences grounded)

- The fault was injected: fault F01 started: SIGKILL the safety controller [evt:E000415]
- 8 ms after the fault started: monolith (pid 3347) died on signal 9 [evt:E000417] [evt:E000415]
- 148 ms after the fault started: dead-man watchdog tripped: no brake command for 150 ms, applying failsafe brake 0.30 [evt:E000422] [evt:E000415]
- 3835 ms after the fault started: collision: gap -0.00 m, speed 11.23 m/s [evt:E000498] [evt:E000415]
- Outcome: scenario ended: crashed, final gap -0.00 m [evt:E000497]
- Safety-loop deadline misses during the fault: 656 [metrics]
- The vehicle crashed into the obstacle [metrics]
