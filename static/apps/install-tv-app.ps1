# install-tv-app.ps1 -- puts the BHS Board app (things to do, things to buy) on the Android TV over Wi-Fi (ADB).
#
# On the laptop, in PowerShell (no admin needed):
#   irm https://web-production-c790a.up.railway.app/apps/install-tv-app.ps1 | iex
#
# The TV must be on, on the same network as the laptop, with USB debugging on
# (Settings > Device Preferences > About: press Build 7 times; then Developer options >
# USB debugging). The first time, the TV asks "Allow USB debugging?": tick Always allow,
# press OK. No cable is needed. Running it again updates the app.
# To skip the network search, set the TV's address first:  $env:TV_IP = '192.168.x.x'
#
# Leaves nothing on the laptop except ADB itself (the APK is downloaded to TEMP and deleted).
#
# Safety (Brian's Android TV ADB guide): every command that changes the TV, and installing
# ADB itself, is printed first and runs only after a "y". Only the BHS Board app
# (com.bhs.board) is installed, replaced or started. The one other change it offers (a "y" again)
# is making the board the TV's screen saver; it says how to undo that.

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
Write-Host 'BHS Board -> the TV' -ForegroundColor Yellow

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

$apk = Join-Path $env:TEMP 'BHSBoard.apk'
Say 'Downloading the app ...'
try { Invoke-WebRequest "$site/apps/BHSBoard.apk" -OutFile $apk -UseBasicParsing }
catch { Fail "Download failed: $($_.Exception.Message)"; return }

if (-not (Ask 'install (or update) the BHS Board app on the TV' "adb -s $tv install -r BHSBoard.apk")) { Remove-Item $apk -Force -ErrorAction SilentlyContinue; Fail 'Stopped.'; return }
$out = & $adb -s $tv install -r $apk 2>&1 | Out-String
if ($out -match 'UPDATE_INCOMPATIBLE|signatures do not match|INCONSISTENT_CERTIFICATES') {
  Say 'The BHS Board app on the TV was built with a different key, so it has to be removed before the new one goes on.'
  Say 'Only BHS Board is removed. The TV shows a new code to connect once more after.'
  if (Ask 'remove the old BHS Board app from the TV' "adb -s $tv uninstall $pkg") {
    $null = & $adb -s $tv uninstall $pkg 2>&1
    $out = & $adb -s $tv install $apk 2>&1 | Out-String
  }
}
Remove-Item $apk -Force -ErrorAction SilentlyContinue
if ($out -notmatch 'Success') { Fail "The install did not work:`n$out"; return }

# The floating window (over the PS5) and the remote's mic: each a one-time permission, asked first.
if (Ask 'let BHS Board float a window over other screens (the PS5 build helper)' "adb -s $tv shell appops set $pkg SYSTEM_ALERT_WINDOW allow") {
  $null = & $adb -s $tv shell appops set $pkg SYSTEM_ALERT_WINDOW allow 2>&1
  Say 'Floating window allowed. (Undo: Settings > Apps > Special app access > Display over other apps.)'
}
if (Ask 'let BHS Board use the remote''s microphone (talking to the board)' "adb -s $tv shell pm grant $pkg android.permission.RECORD_AUDIO") {
  $null = & $adb -s $tv shell pm grant $pkg android.permission.RECORD_AUDIO 2>&1
  Say 'Microphone allowed.'
}

$dream = "$pkg/.BoardDream"
$oldDream = (& $adb -s $tv shell settings get secure screensaver_components 2>&1 | Out-String).Trim()
if ($oldDream -ne $dream) {
  Say ''
  Say 'Optional: make the board the TV''s screen saver, so it shows by itself whenever the TV sits idle.'
  if ($oldDream -and $oldDream -ne 'null') { Say "To undo later, run:  adb -s $tv shell settings put secure screensaver_components $oldDream" }
  if (Ask 'make BHS Board the TV''s screen saver' "adb -s $tv shell settings put secure screensaver_components $dream") {
    $null = & $adb -s $tv shell settings put secure screensaver_components $dream 2>&1
    $null = & $adb -s $tv shell settings put secure screensaver_enabled 1 2>&1
    Say 'Screen saver set. (The TV''s own Settings > Device Preferences > Screen saver can change it back.)'
  }
}

if (Ask 'open BHS Board on the TV now' "adb -s $tv shell am start -n $pkg/.MainActivity") {
  $null = & $adb -s $tv shell am start -n "$pkg/.MainActivity" 2>&1
}
Write-Host ''
Write-Host '  Done. BHS Board is on the TV, in its app row.' -ForegroundColor Green
Say 'First time only: the TV shows a 6-digit number. On your phone open the Action Board,'
Say 'tap the gear, Connect a TV, and type the number.'
Say 'On the TV: arrows move, OK ticks a thing off (OK again puts it back). Hold Back for the app menu.'
Say 'Floating window: hold Back on the board -> "Float the Tacoma build over the TV", then switch the TV to the PS5.'
Say '  In the window: arrows = next / previous row, hold OK = move, again = size, Back = done / hide.'
}
