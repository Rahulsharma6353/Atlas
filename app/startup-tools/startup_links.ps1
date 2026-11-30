$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$atlasRequest = [Console]::In.ReadToEnd() | ConvertFrom-Json
$atlasShell = New-Object -ComObject WScript.Shell
function Read-AtlasLink([string]$atlasLinkPath) {
    $atlasLink = $atlasShell.CreateShortcut($atlasLinkPath)
    return @{path=$atlasLinkPath;target=$atlasLink.TargetPath;arguments=$atlasLink.Arguments;working_directory=$atlasLink.WorkingDirectory}
}
$atlasResult = switch ($atlasRequest.action) {
    'inventory' {
        $atlasLinks = @(Get-ChildItem -LiteralPath $atlasRequest.profile -Filter '*.lnk' -File | ForEach-Object { Read-AtlasLink $_.FullName })
        ,$atlasLinks
    }
    'read' { Read-AtlasLink $atlasRequest.path }
    'create' {
        $atlasLink = $atlasShell.CreateShortcut($atlasRequest.path)
        $atlasLink.TargetPath = $atlasRequest.target
        $atlasLink.Arguments = $atlasRequest.arguments
        $atlasLink.WorkingDirectory = $atlasRequest.root
        $atlasLink.IconLocation = (Join-Path $atlasRequest.root 'atlas-dashboard/desktop-app/atlas.ico') + ',0'
        $atlasLink.Description = 'Atlas personal assistant'
        $atlasLink.WindowStyle = 7
        $atlasLink.Save()
        Read-AtlasLink $atlasRequest.path
    }
    'observe' {
        $atlasProcesses = if ($atlasRequest.pid -gt 0) { @(Get-Process -Id $atlasRequest.pid -ErrorAction SilentlyContinue) } else { @(Get-Process -Name 'Atlas' -ErrorAction SilentlyContinue) }
        $atlasMatch = @($atlasProcesses | Where-Object { $_.Path -eq $atlasRequest.expected -and $_.MainWindowHandle -ne 0 }) | Select-Object -First 1
        if ($atlasMatch) { @{pid=$atlasMatch.Id;path=$atlasMatch.Path;visible=$true;started_at=([DateTimeOffset]$atlasMatch.StartTime.ToUniversalTime()).ToUnixTimeMilliseconds() / 1000.0} } else { @{pid=0;path='';visible=$false;started_at=0} }
    }
    default { throw 'Unsupported shortcut operation' }
}
ConvertTo-Json -InputObject $atlasResult -Depth 8 -Compress
