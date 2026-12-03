# tv-check.ps1 -- a READ-ONLY check of the TV's voice input, for BHS Board. It installs nothing and changes
# nothing on the TV. It reads which voice service the TV has, then asks you to press Talk once, then reads the
# TV's own log of what happened and sends it to the board (behind a one-time code), where Claude reads it.
#
# On the laptop, in PowerShell (the code comes from Claude):
#   $env:BOARD_DIAG='code'; irm https://web-production-c790a.up.railway.app/apps/tv-check.ps1 | iex

& {
$ErrorActionPreference = 'Continue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$site = 'https://web-production-c790a.up.railway.app'
$pkg = 'com.bhs.board'

function Say([string]$t) { Write-Host "  $t" }
function Fail([string]$t) { Write-Host "  $t" -ForegroundColor Red }
# Shows exactly what is about to run and asks first. Returns $true only on y / yes.
function Ask([string]$what, [string]$command) {
  Write-Host ''
  Write-Host "  Next: $what" -ForegroundColor Yellow
  Write-Host "    $command" -ForegroundColor Cyan
  $a = Read-Host '  Run it? (y/n)'
  return ($a -match '^\s*(y|yes)\s*$')
}

function Find-Adb {
  $c = Get-Command adb -ErrorAction SilentlyContinue
  if ($c) { return $c.Source }
  $spots = @("$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe", "$env:LOCALAPPDATA\Microsoft\WinGet\Links\adb.exe")
  $spots += @(Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Filter adb.exe -Recurse -ErrorAction SilentlyContinue |
              ForEach-Object { $_.FullName })
  foreach ($p in $spots) { if ($p -and (Test-Path $p)) { return $p } }
  return $null
}

function Find-Tv([string]$adb) {
  # 1. A TV that ADB is already connected to.
  $known = @(& $adb devices 2>$null | Select-String -Pattern '^(\S+:5555)\s+device\b' |
             ForEach-Object { $_.Matches[0].Groups[1].Value })
  if ($known.Count -gt 0) { return $known[0] }
  # 2. An address given in TV_IP.
  if ($env:TV_IP) { return "$($env:TV_IP):5555" }
  # 3. Anything on the laptop's network answering on the ADB port.
  $nets = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and $_.PrefixLength -ge 16 } |
            ForEach-Object { ($_.IPAddress -split '\.')[0..2] -join '.' } | Select-Object -Unique)
  foreach ($net in $nets) {
    Say "Looking for the TV on $net.x ..."
    $tries = foreach ($i in 1..254) {
      $c = New-Object Net.Sockets.TcpClient
      try { $null = $c.BeginConnect("$net.$i", 5555, $null, $null) } catch { }
      [pscustomobject]@{ ip = "$net.$i"; c = $c }
    }
    Start-Sleep -Milliseconds 1500
    $hit = $tries | Where-Object { $_.c.Connected } | Select-Object -First 1
    $tries | ForEach-Object { try { $_.c.Close() } catch { } }
    if ($hit) { return "$($hit.ip):5555" }
  }
  return $null
}


Write-Host ''
Write-Host 'BHS Board -> TV voice check (read only)' -ForegroundColor Yellow
$code = "$env:BOARD_DIAG".Trim()
if (-not $code) { Fail 'No check code. Run the line Claude gave you (it starts with $env:BOARD_DIAG=).'; return }

$adb = Find-Adb
if (-not $adb) {
  if (-not (Ask 'install ADB (Google''s Android platform tools) on this laptop' 'winget install --id Google.PlatformTools -e')) { Fail 'Stopped: ADB is needed to reach the TV.'; return }
  winget install --id Google.PlatformTools -e --accept-source-agreements --accept-package-agreements --disable-interactivity | Out-Null
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
  $adb = Find-Adb
}
if (-not $adb) { Fail 'Could not find or install ADB.'; return }
Say "ADB: $adb"

$tv = Find-Tv $adb
if (-not $tv) { Fail 'No TV found. Is it on, on this network, with USB debugging on? (Or set $env:TV_IP and run this again.)'; return }
Say "TV: $tv"

if (-not (Ask "connect to the TV over Wi-Fi (debugging link, changes nothing on it)" "adb connect $tv")) { Fail 'Stopped.'; return }
$null = & $adb connect $tv 2>&1
$state = ''
for ($i = 0; $i -lt 45; $i++) {
  $state = (& $adb -s $tv get-state 2>&1 | Out-String).Trim()
  if ($state -eq 'device') { break }
  if ($i -eq 1) { Say 'If the TV asks "Allow USB debugging?", tick Always allow and press OK.' }
  Start-Sleep -Seconds 1
  if ($i % 10 -eq 9) { $null = & $adb connect $tv 2>&1 }
}
if ($state -ne 'device') { Fail "The TV did not let the laptop in: $state"; return }
if ($state -ne 'device') { Fail "The TV did not let the laptop in: $state"; return }
Say 'Connected. Reading the TV (nothing is changed)...'

$report = New-Object System.Text.StringBuilder
function Note([string]$title, [string]$text) {
  $null = $report.AppendLine("=== $title ===")
  $null = $report.AppendLine($text.TrimEnd())
  $null = $report.AppendLine('')
}
function Shell([string]$title, [string]$command, [string]$keep = '') {
  $out = (& $adb -s $tv shell $command 2>&1 | Out-String)
  if ($keep) { $out = (($out -split "`r?`n") | Select-String -Pattern $keep | ForEach-Object { $_.Line }) -join "`n" }
  Note $title $out
}

Shell 'TV model' 'getprop ro.product.model'
Shell 'Android version' 'getprop ro.build.version.release'
Shell 'Build' 'getprop ro.build.fingerprint'
Shell 'Google voice app (katniss)' 'dumpsys package com.google.android.katniss' 'versionName|versionCode|lastUpdateTime|enabled='
Shell 'Google app (velvet)' 'dumpsys package com.google.android.googlequicksearchbox' 'versionName|versionCode'
Shell 'Who answers RECOGNIZE_SPEECH' 'cmd package query-activities -a android.speech.action.RECOGNIZE_SPEECH'
Shell 'Voice recognition service' 'settings get secure voice_recognition_service'
Shell 'Voice interaction service' 'settings get secure voice_interaction_service'
Shell 'Assistant' 'settings get secure assistant'
Shell 'BHS Board app' 'dumpsys package com.bhs.board' 'versionName|RECORD_AUDIO|SYSTEM_ALERT_WINDOW'
Shell 'Audio inputs' 'dumpsys media.audio_policy' 'Input|input|IN_|source'

$tvTime = (& $adb -s $tv shell "date '+%m-%d %H:%M:%S.000'" 2>&1 | Out-String).Trim()
Note 'TV clock at start' $tvTime

Write-Host ''
Write-Host '  Now on the TV:' -ForegroundColor Yellow
Say '1. On the board, press Talk.'
Say '2. When Google''s listening screen comes up, say: add milk'
Say '3. Wait about 30 seconds. If it is stuck on "listening", press Back.'
$null = Read-Host '  Then come back here and press Enter'
$saw = Read-Host '  In a few words, what did the TV screen do'
Note 'What Brian saw' $saw

Say 'Reading the TV''s log from those moments...'
$log = @(& $adb -s $tv logcat -d -v time -T "$tvTime" 2>&1 | ForEach-Object { "$_" })
Note 'Log size' ("{0} lines since the start" -f $log.Count)
$pick = 'katniss|tvsearch|voice|speech|recogni|com\.bhs\.board|BHSBoard|AudioRecord|AudioFlinger|audio_hw|assist|search|ActivityTaskManager|ActivityManager|hotword|remote|bluetooth|atv|mic'
$picked = @($log | Select-String -Pattern $pick | Select-Object -First 3000 | ForEach-Object { $_.Line })
Note 'Log: voice, audio and app lines' ($picked -join "`n")
Note 'Log: last 400 lines, everything' (($log | Select-Object -Last 400) -join "`n")

$body = @{ code = $code; text = $report.ToString() } | ConvertTo-Json -Compress
try {
  $bytes = [Text.Encoding]::UTF8.GetBytes($body)
  $null = Invoke-RestMethod -Uri "$site/api/diag" -Method Post -ContentType 'application/json; charset=utf-8' -Body $bytes
  Write-Host ''
  Write-Host '  Sent. Tell Claude: sent.' -ForegroundColor Green
} catch {
  $file = Join-Path ([Environment]::GetFolderPath('Desktop')) 'tv-check.txt'
  $report.ToString() | Out-File -FilePath $file -Encoding utf8
  Fail "Could not send it ($($_.Exception.Message)). It is saved on the Desktop as tv-check.txt."
}
}
