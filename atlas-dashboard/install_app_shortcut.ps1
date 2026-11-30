$ErrorActionPreference = 'Stop'
$root = 'D:\Atlas\atlas-dashboard'
$shell = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('Desktop')
$shortcut = $shell.CreateShortcut((Join-Path $desktop 'Atlas Dashboard.lnk'))
$shortcut.TargetPath = 'C:\Users\User\AppData\Local\hermes\hermes-agent\venv\Scripts\pythonw.exe'
$shortcut.Arguments = '"D:\Atlas\atlas-dashboard\open_at_login.py"'
$shortcut.WorkingDirectory = $root
$shortcut.Description = 'Atlas Dashboard - dedicated local HUD application'
$shortcut.IconLocation = "$root\desktop-app\atlas.ico,0"
$shortcut.WindowStyle = 1
$shortcut.Save()
$verify = $shell.CreateShortcut((Join-Path $desktop 'Atlas Dashboard.lnk'))
[PSCustomObject]@{Path=(Join-Path $desktop 'Atlas Dashboard.lnk');Target=$verify.TargetPath;Arguments=$verify.Arguments;Icon=$verify.IconLocation} | ConvertTo-Json
