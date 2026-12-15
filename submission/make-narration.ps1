Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SelectVoice('Microsoft Zira Desktop')
$voice.Rate = 0
$lines = @(
  'This is Bulkhead''s live dashboard connected to Q N X Neutrino eight in QEMU. The green banner identifies the running Q N X target.',
  'First, I choose the monolith and inject F zero five: an A I process segmentation fault during the approach.',
  'The one-process design loses control and the vehicle collides with the obstacle.',
  'Now I switch to Bulkhead and repeat the same fault with the same seed.',
  'The A I process fails, but the separate brake controller keeps running. The vehicle stops before the obstacle.',
  'This QEMU run uses software emulation and has no security policy loaded, so timing and policy denials are not claimed here.'
)
for ($i = 0; $i -lt $lines.Count; $i++) {
  $path = Join-Path $PSScriptRoot ('voice-{0}.wav' -f $i)
  $voice.SetOutputToWaveFile($path)
  $voice.Speak($lines[$i])
  $voice.SetOutputToNull()
}
$voice.Dispose()
