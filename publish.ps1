# Publish exactly one validated status document. Run in a fresh PowerShell process.
[CmdletBinding()]
param([string]$Peer, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$source = & "$PSScriptRoot/check-windows.ps1" -Peer $Peer
if ($source -isnot [string]) { throw 'Windows status collection failed.' }
$raw = ConvertFrom-Json -InputObject $source
$keys = @('sshd_installed', 'sshd_running', 'ssh_listening', 'codex_cli',
          'codex_logged_in', 'solidworks_registered', 'autocad_registered', 'linux_reachable')
if (@($raw.PSObject.Properties).Count -ne $keys.Count) { throw 'Unexpected report fields.' }
$report = [ordered]@{}
foreach ($key in $keys) {
    $value = $raw.$key
    if ($value -isnot [string] -or $value -cnotmatch '\A(yes|no|unknown)\z') {
        throw 'Unexpected status value.'
    }
    $report[$key] = $value
}
$json = ConvertTo-Json -InputObject $report -Compress
if ($CheckOnly) { $json; return }

$url = 'https://github.com/GChiender/SOLIDWORK_Agent.git'
$branch = 'refs/heads/main'
$file = 'results/windows.json'
$work = Join-Path ([IO.Path]::GetTempPath()) ('cad-result-' + [guid]::NewGuid().ToString('N'))

function Invoke-ReportGit {
    $output = & git -C $work @args
    if ($LASTEXITCODE -ne 0) { throw ('Git operation failed: ' + $args[0]) }
    return $output
}

# Never use a caller's checkout, index, unrelated commits, or personal Git identity.
foreach ($name in @('GIT_DIR','GIT_WORK_TREE','GIT_INDEX_FILE','GIT_COMMON_DIR',
                     'GIT_OBJECT_DIRECTORY','GIT_ALTERNATE_OBJECT_DIRECTORIES',
                     'GIT_AUTHOR_NAME','GIT_AUTHOR_EMAIL','GIT_COMMITTER_NAME','GIT_COMMITTER_EMAIL')) {
    if ([Environment]::GetEnvironmentVariable($name)) { throw 'Run outside a Git hook in a clean shell.' }
}
function Confirm-Main([string]$expected) {
    $remote = Invoke-ReportGit ls-remote $url $branch
    if (-not $remote -or ($remote -split '\s+')[0] -ne $expected) {
        throw 'Remote main does not confirm the commit. Inspect the remote before retrying.'
    }
}

$utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture)
$settings = @{
    GIT_TERMINAL_PROMPT = '0'
    GCM_INTERACTIVE = 'never'
    GIT_AUTHOR_NAME = 'CAD Result Agent'
    GIT_COMMITTER_NAME = 'CAD Result Agent'
    GIT_AUTHOR_EMAIL = 'cad-result-agent@example.invalid'
    GIT_COMMITTER_EMAIL = 'cad-result-agent@example.invalid'
    GIT_AUTHOR_DATE = $utc
    GIT_COMMITTER_DATE = $utc
}
$previous = @{}
$null = New-Item -Path $work -ItemType Directory
try {
    foreach ($name in $settings.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $settings[$name])
    }
    $heads = @(Invoke-ReportGit ls-remote --heads $url)
    # Match the remote before fetching. An existing main can have 40- or 64-digit object IDs.
    $format = 'sha1'
    if ($heads.Count -and $heads[0] -match '^[0-9a-f]{64}\s') { $format = 'sha256' }
    Invoke-ReportGit init -q "--object-format=$format"
    $parent = @()
    if ($heads.Count) {
        if (-not ($heads -match '\srefs/heads/main$')) { throw 'Repository has no main branch.' }
        Invoke-ReportGit fetch -q --no-tags --depth=1 $url $branch
        $base = Invoke-ReportGit rev-parse FETCH_HEAD
        Invoke-ReportGit read-tree $base
        $parent = @('-p', $base)
    }
    $payload = Join-Path $work 'payload'
    [IO.File]::WriteAllText($payload, $json + [char]10, [Text.UTF8Encoding]::new($false))
    $blob = Invoke-ReportGit hash-object -w --no-filters -- $payload
    Invoke-ReportGit update-index --add --cacheinfo "100644,$blob,$file"
    $tree = Invoke-ReportGit write-tree
    if ($parent.Count -and $tree -eq (Invoke-ReportGit rev-parse "$base^{tree}")) {
        Confirm-Main $base
        "unchanged $base"
        return
    }
    $commit = Invoke-ReportGit commit-tree $tree @parent -m 'Update Windows readiness report'
    # No force or automatic retry. Reconcile a lost push response with the server.
    & git -C $work push -q $url ("${commit}:" + $branch)
    Confirm-Main $commit
    "published $commit"
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name])
    }
    Remove-Item -LiteralPath $work -Recurse -Force
}
