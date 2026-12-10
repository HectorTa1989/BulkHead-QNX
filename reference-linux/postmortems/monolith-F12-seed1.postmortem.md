# Postmortem monolith-F12-seed1

provider: templated  (checker: 7/7 sentences grounded)

- The fault was injected: fault F12 started: stack smash in a tenant [evt:E000832]
- 12 ms after the fault started: monolith (pid 3610) died on signal 6 [evt:E000834] [evt:E000832]
- 148 ms after the fault started: dead-man watchdog tripped: no brake command for 150 ms, applying failsafe brake 0.30 [evt:E000839] [evt:E000832]
- 4722 ms after the fault started: collision: gap -0.01 m, speed 9.16 m/s [evt:E000932] [evt:E000832]
- Outcome: scenario ended: crashed, final gap -0.01 m [evt:E000931]
- Safety-loop deadline misses during the fault: 800 [metrics]
- The vehicle crashed into the obstacle [metrics]
