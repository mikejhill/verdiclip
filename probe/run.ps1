$ErrorActionPreference='Stop'
$d="$env:RUNNER_TEMP\files"; mkdir $d | Out-Null
uv run python -c "import sys;from PySide6.QtGui import QImage
for i in range(120):
    im=QImage(1600,900,QImage.Format.Format_RGB32); im.fill(i*1000); assert im.save(f'{sys.argv[1]}/{i:03}.vcprobe','PNG')" $d
$reg=@'
import sys,winreg
from pathlib import Path
from verdiclip.platform.associations import FileAssociations
from verdiclip.platform.launcher import tray_launch
c=tray_launch(Path(sys.executable),Path(sys.base_prefix)).command_line+' open "%1"'
print(c); FileAssociations().register(c,'x.ico')
winreg.SetValue(winreg.HKEY_CURRENT_USER,r'Software\Classes\.vcprobe',winreg.REG_SZ,'VerdiClip.Image')
'@
Set-Content probe/reg.py $reg; uv run python probe/reg.py
$k='HKCU:\Software\Classes\VerdiClip.Image\shell\open'
function Menu($n,[switch]$i){ pwsh -NoProfile -STA -File probe/menu.ps1 -Folder $d -Count $n -Invoke:$i }
"--- before (no MultiSelectModel)"; Remove-ItemProperty $k MultiSelectModel; foreach($n in 1,15,16){Menu $n}
"--- Player"; Set-ItemProperty $k MultiSelectModel Player; foreach($n in 1,15,16,100,101){Menu $n}
function Apps { @(Get-CimInstance Win32_Process | ? { $_.Name -like 'python*' -and $_.CommandLine -match 'verdiclip' }) }
$script:log=(Get-ChildItem $env:APPDATA,$env:LOCALAPPDATA -Directory -Filter VerdiClip -ea 0).FullName
foreach($n in ,100){
  "--- cold open of $n"
  $t=Get-Date; Menu $n -i
  $peak=0;$low=1e9
  do { Start-Sleep -Milliseconds 500; $c=(Apps).Count; $peak=[Math]::Max($peak,$c); $low=[Math]::Min($low,(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB); $s=((Get-Date)-$t).TotalSeconds } while(($c -gt 2 -or $s -lt 10) -and $s -lt 120)
  "settled after {0:n0}s, peak processes {1}, lowest free GB {2:n1}, left {3}" -f $s,$peak,$low,$c
  Apps | % { "$($_.ProcessId) parent $($_.ParentProcessId) $($_.CommandLine)" }
  $last=-1
  foreach($i in 1..14){
    $j = uv run verdiclip ctl list 2>&1 | Out-String
    $c=([regex]::Matches($j,'"path": "[^"]*\d{3}\.vcprobe') | % Value | Sort-Object -Unique).Count
    "{0:n0}s: documents {1}" -f ((Get-Date)-$t).TotalSeconds,$c
    if($c -ge $n){break}; if($c -eq 0){$j}; Start-Sleep 5
  }
  Apps | % { Stop-Process -Id $_.ProcessId -Force -ea 0 }; Start-Sleep 3
}
Get-ChildItem $env:APPDATA,$env:LOCALAPPDATA -Recurse -Filter verdiclip.log -ea 0 | % { Get-Content $_ | Select-String 'WARN|ERROR' | Select-Object -First 8 }
