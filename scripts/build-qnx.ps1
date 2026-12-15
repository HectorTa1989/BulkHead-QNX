# Cross-build with the Windows QNX SDP 8.0 host tools.
$ErrorActionPreference = 'Stop'
Set-Location (Resolve-Path (Join-Path $PSScriptRoot '..'))
$sdp = if ($env:QNX_BASE) { $env:QNX_BASE } else { Join-Path $HOME 'qnx800' }
$sdp = $sdp.Replace('\\', '/')
$env:QNX_HOST = "$sdp/host/win64/x86_64"
$env:QNX_TARGET = "$sdp/target/qnx"
$env:QNX_CONFIGURATION = if ($env:QNX_CONFIGURATION) { $env:QNX_CONFIGURATION } else { "$HOME/.qnx".Replace('\\', '/') }
$qcc = Join-Path $env:QNX_HOST 'usr/bin/qcc.exe'
if (-not (Test-Path $qcc)) { throw "QNX compiler missing: $qcc" }
New-Item -ItemType Directory -Force 'build/qnx' | Out-Null
$common = @('guest/common/runtime.cpp', 'guest/platform/plat_qnx.cpp')
$services = @{
  supervisor = @('guest/supervisor/supervisor.cpp')
  simhw = @('guest/simhw/simhw.cpp')
  brakectl = @('guest/brakectl/brakectl.cpp')
  aiperc = @('guest/aiperc/aiperc.cpp', 'guest/common/hooks.cpp')
  infotainment = @('guest/infotainment/infotainment.cpp', 'guest/common/hooks.cpp')
  chaos = @('guest/chaos/chaos.cpp')
  telemetry = @('guest/telemetry/telemetry.cpp')
  monolith = @('guest/monolith/monolith.cpp', 'guest/brakectl/brakectl.cpp', 'guest/aiperc/aiperc.cpp', 'guest/infotainment/infotainment.cpp', 'guest/common/hooks.cpp')
}
foreach ($name in @('supervisor', 'simhw', 'brakectl', 'aiperc', 'infotainment', 'chaos', 'telemetry', 'monolith')) {
  $args = @('-Vgcc_ntox86_64', '-lang-c++', '-D_QNX_SOURCE', '-std=c++17', '-O2', '-g', '-Wall', '-Wextra', '-fstack-protector-strong')
  if ($name -eq 'monolith') { $args += '-DBH_NO_MAIN' }
  $args += @('-o', "build/qnx/$name") + $services[$name] + $common + @('-lsocket')
  Write-Host "Building $name"
  & $qcc @args
  if ($LASTEXITCODE -ne 0) { throw "QNX build failed: $name (exit $LASTEXITCODE)" }
}
