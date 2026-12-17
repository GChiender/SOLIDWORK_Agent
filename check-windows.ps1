param([string]$Peer)

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    [Console]::Error.WriteLine('Windows required.')
    exit 2
}

$ErrorActionPreference = 'Stop'
$ProgressPreference = $WarningPreference = $InformationPreference = 'SilentlyContinue'
$result = [ordered]@{
    sshd_installed = 'unknown'
    sshd_running = 'unknown'
    ssh_listening = 'unknown'
    codex_cli = 'unknown'
    codex_logged_in = 'unknown'
    solidworks_registered = 'unknown'
    autocad_registered = 'unknown'
    linux_reachable = 'unknown'
}

# Only report a listener owned by the running OpenSSH service.
try {
    $service = Get-CimInstance -ClassName Win32_Service -Filter "Name='sshd'"
    $result.sshd_installed = if ($service) { 'yes' } else { 'no' }
    if ($service.State -eq 'Running') {
        $result.sshd_running = 'yes'
        if ($service.ProcessId -gt 0) {
            $listener = Get-NetTCPConnection -State Listen | Where-Object {
                $_.LocalPort -eq 22 -and $_.OwningProcess -eq $service.ProcessId
            }
            $result.ssh_listening = if ($listener) { 'yes' } else { 'no' }
        }
    } else {
        $result.sshd_running = $result.ssh_listening = 'no'
    }
} catch {}

# Query the registry only. Never instantiate a CAD COM object.
function Get-CadRegistration([string]$ProgId) {
    try {
        $key = Get-Item -LiteralPath "Registry::HKEY_CLASSES_ROOT\$ProgId\CLSID"
        if ($key.GetValue('') -as [guid]) { return 'yes' }
        return 'no'
    } catch [System.Management.Automation.ItemNotFoundException] {
        return 'no'
    } catch { return 'unknown' }
}
$result.solidworks_registered = Get-CadRegistration 'SldWorks.Application'
$result.autocad_registered = Get-CadRegistration 'AutoCAD.Application'

# Both absent credentials and errors can produce exit 1. Discard both streams.
$process = $null
try {
    $cli = Get-Command -Name codex.exe,codex.cmd -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $result.codex_cli = if ($cli) { 'yes' } else { 'no' }
    if ($cli) {
        $process = [System.Diagnostics.Process]::new()
        $info = $process.StartInfo
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $info.RedirectStandardError = $true
        $info.FileName = $cli.Path
        $info.Arguments = 'login status'
        if ($cli.Name -eq 'codex.cmd') {
            $info.FileName = [IO.Path]::Combine([Environment]::SystemDirectory, 'cmd.exe')
            $info.EnvironmentVariables['CODEX_CHECK_SHIM'] = $cli.Path
            $info.Arguments = '/d /v:off /s /c ""%CODEX_CHECK_SHIM%" login status"'
        }
        [void]$process.Start()
        [void]$process.StandardOutput.BaseStream.CopyToAsync([IO.Stream]::Null)
        [void]$process.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null)
        if (-not $process.WaitForExit(8000)) {
            $process.Kill()
        } elseif ($process.ExitCode -eq 0) {
            $result.codex_logged_in = 'yes'
        }
    }
} catch {} finally {
    if ($process) { $process.Dispose() }
}

if (-not [string]::IsNullOrWhiteSpace($Peer)) {
    try {
        $reply = Test-Connection $Peer -Count 1 -Quiet
        $result.linux_reachable = if ($reply) { 'yes' } else { 'no' }
    } catch {}
}
$result | ConvertTo-Json -Compress
