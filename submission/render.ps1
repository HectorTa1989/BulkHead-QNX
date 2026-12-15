$root = $PSScriptRoot
$video = Join-Path $root '2026-12-15 05-56-29.mp4'
$out = Join-Path $root 'Bulkhead_QNX_walkthrough.mp4'
$inputs = @('-i', $video)
for ($i = 0; $i -lt 6; $i++) { $inputs += @('-i', (Join-Path $root ('voice-{0}.wav' -f $i))) }
$filter = '[0:v]tpad=stop_mode=clone:stop_duration=10,format=yuv420p[v];' +
  '[1:a]adelay=0|0[a0];[2:a]adelay=12000|12000[a1];' +
  '[3:a]adelay=22000|22000[a2];[4:a]adelay=29000|29000[a3];' +
  '[5:a]adelay=38000|38000[a4];[6:a]adelay=47000|47000[a5];' +
  '[a0][a1][a2][a3][a4][a5]amix=inputs=6:normalize=0,volume=1.0[a]'
& ffmpeg -y @inputs -filter_complex $filter -map '[v]' -map '[a]' -c:v libx264 -preset medium -crf 20 -r 30 -c:a aac -b:a 192k -movflags +faststart $out
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
