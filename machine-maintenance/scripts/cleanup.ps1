<#
.SYNOPSIS
Manifest-driven Windows cleanup runner. Executes only safe-mechanical items whose preconditions pass.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Manifest,
    [string]$OutputDir = '',
    [switch]$DryRun,
    [switch]$Execute
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$commonDir = Join-Path $PSScriptRoot 'common'
. (Join-Path $commonDir 'windows-helpers.ps1')

function Assert-CleanupProcessStopped {
    param([string[]]$Names)
    # CIM, unlike Get-Process, exposes runtime-hosted package managers. A denied
    # query or unreadable runtime command line is not evidence of inactivity.
    $protectedPatterns = @(foreach ($tool in $Names) {
        switch ($tool) {
            'pip' { 'pip(?:[0-9]+(?:\.[0-9]+)*)?' }
            'npm' { '(?:npm|npx)' }
            'pnpm' { '(?:pnpm|pnpx)' }
            'uv' { '(?:uv|uvx)' }
            default { [regex]::Escape($tool) }
        }
    })
    $processes = @(Get-CimInstance Win32_Process -ErrorAction Stop)
    foreach ($process in $processes) {
        $name = [IO.Path]::GetFileNameWithoutExtension([string]$process.Name)
        foreach ($protected in $protectedPatterns) {
            if ($name -match ('^(?:' + $protected + ')$')) { throw "Process '$name' is running" }
        }
        if ($name -match '^(node|pythonw?[0-9.]*|py)$') {
            if ([string]::IsNullOrWhiteSpace([string]$process.CommandLine)) {
                throw "Cannot inspect command line for runtime '$name'"
            }
            foreach ($protected in $protectedPatterns) {
                $pattern = '(?i)(^|[\\/\s"'']){0}(?:-cli)?(?:[.\s"''\\/]|$)' -f $protected
                if ($process.CommandLine -match $pattern) {
                    throw "Runtime '$name' is running a protected operation: $protected"
                }
            }
        }
    }
}

function Assert-WorktreeEvidence {
    param($Item, [string]$TargetPath)
    foreach ($field in @('audited_head', 'audited_branch', 'merge_ref', 'merge_head')) {
        if (-not $Item.PSObject.Properties[$field] -or ($field -ne 'audited_branch' -and -not $Item.$field)) { throw "Missing worktree evidence: $field" }
    }
    if ($Item.merge_ref -ne 'refs/remotes/origin/main') { throw 'Unverifiable merge reference' }
    $head = & git -C $TargetPath rev-parse HEAD 2>$null
    if ($LASTEXITCODE -ne 0 -or $head -ne $Item.audited_head) { throw 'Worktree HEAD changed' }
    $branch = & git -C $TargetPath symbolic-ref -q HEAD 2>$null
    if ($LASTEXITCODE -notin @(0, 1) -or [string]$branch -ne $Item.audited_branch) { throw 'Worktree branch changed' }
    $directory = & git -C $TargetPath rev-parse --absolute-git-dir 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $directory -or (Test-Path -LiteralPath (Join-Path "$directory" 'locked'))) { throw 'Worktree is locked or unreadable' }
    if (@(Get-ChildItem -LiteralPath "$directory" -Filter '*.lock' -Force -ErrorAction Stop).Count) { throw 'Worktree has active Git locks' }
    $status = @(& git -C $TargetPath status --porcelain --untracked-files=all --ignore-submodules=none 2>$null)
    if ($LASTEXITCODE -ne 0 -or $status.Count) { throw 'Worktree is dirty or unreadable' }
    $mergeHead = & git -C $TargetPath rev-parse --verify refs/remotes/origin/main 2>$null
    if ($LASTEXITCODE -ne 0 -or $mergeHead -ne $Item.merge_head) { throw 'Worktree merge reference changed' }
    & git -C $TargetPath merge-base --is-ancestor $Item.audited_head $Item.merge_head 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Worktree ancestry proof no longer holds' }
}

function Invoke-ApprovedCacheCleanup {
    param([string]$Kind, [string]$TargetPath)
    $target = Get-Item -LiteralPath $TargetPath -Force -ErrorAction Stop
    if (-not [IO.Path]::IsPathFullyQualified($TargetPath) -or -not $target.PSIsContainer) {
        throw 'Cache target must be an existing absolute directory'
    }
    $targetFull = [IO.Path]::GetFullPath($target.FullName).TrimEnd('\', '/')
    $ancestor = $targetFull
    while ($ancestor) {
        if ((Get-Item -LiteralPath $ancestor -Force -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Reparse-point cache target'
        }
        $ancestor = Split-Path -Parent $ancestor
    }
    $environment = @{}
    $tool = $Kind -replace '^cache_', ''
    $configured = $targetFull
    if ($Kind -eq 'cache_pnpm' -and (Split-Path -Leaf $targetFull) -match '^v\d+$') {
        $configured = Split-Path -Parent $targetFull
    }
    $prefix = @()
    switch ($Kind) {
        'cache_pip' { $prefix = @('--cache-dir', $configured); $query = @('cache', 'dir'); $actionArguments = @('cache', 'purge') }
        'cache_uv' { $prefix = @('--cache-dir', $configured); $query = @('cache', 'dir'); $actionArguments = @('cache', 'prune') }
        'cache_npm' { $prefix = @('--cache', $configured); $query = @('config', 'get', 'cache'); $actionArguments = @('cache', 'clean', '--force') }
        'cache_pnpm' { $prefix = @('--store-dir', $configured); $query = @('store', 'path'); $actionArguments = @('store', 'prune') }
        'cache_nuget' {
            $tool = 'dotnet'
            $environment = @{ NUGET_PACKAGES = $targetFull }
            $query = @('nuget', 'locals', 'global-packages', '--list')
            $actionArguments = @('nuget', 'locals', 'global-packages', '--clear')
        }
        default { throw "Unsupported package cache: $Kind" }
    }
    $queryResult = Invoke-CommandWithTimeout -FilePath $tool -ArgumentList ($prefix + $query) -Environment $environment -TimeoutSeconds 30
    if ($queryResult.exit_code -ne 0 -or $queryResult.error) {
        throw "Cannot query approved cache: $($queryResult.stderr); $($queryResult.error)"
    }
    $resolved = $queryResult.stdout
    if ($Kind -eq 'cache_nuget') {
        if ($resolved -notmatch '^global-packages: ([^\r\n]+)$') { throw 'Unrecognized NuGet global-packages query response' }
        $resolved = $Matches[1]
    }
    if (-not $resolved -or -not [IO.Path]::IsPathFullyQualified($resolved) -or
        [IO.Path]::GetFullPath($resolved).TrimEnd('\', '/') -ne $targetFull) {
        throw "Resolved $tool cache does not match approved target: $resolved"
    }
    return Invoke-CommandWithTimeout -FilePath $tool -ArgumentList ($prefix + $actionArguments) -Environment $environment -TimeoutSeconds 90
}

function Assert-RecursiveCleanupTarget {
    param([string]$Kind, [string]$TargetPath)
    if ([string]::IsNullOrWhiteSpace($TargetPath)) { throw 'Missing cleanup path' }
    $fullPath = [IO.Path]::GetFullPath($TargetPath).TrimEnd('\', '/')
    $localRoot = [IO.Path]::GetFullPath($env:LOCALAPPDATA).TrimEnd('\', '/')
    $allowed = switch ($Kind) {
        'cache_yarn' { $fullPath -eq (Join-Path $localRoot 'Yarn\Cache') }
        'temp_pytest_dirs' { (Split-Path -Parent $fullPath) -eq (Join-Path $localRoot 'Temp') -and (Split-Path -Leaf $fullPath) -like 'pytest-of-*' }
        { $_ -in @('cache_browser_chrome', 'cache_browser_edge') } {
            $browserRoot = if ($Kind -eq 'cache_browser_chrome') { 'Google\Chrome\User Data' } else { 'Microsoft\Edge\User Data' }
            $root = Join-Path $localRoot $browserRoot
            $profile = Split-Path -Parent $fullPath
            (Split-Path -Leaf $fullPath) -in @('Cache', 'Code Cache', 'GPUCache') -and (Split-Path -Parent $profile) -eq $root -and ((Split-Path -Leaf $profile) -eq 'Default' -or (Split-Path -Leaf $profile) -match '^Profile \d+$')
        }
        default { $false }
    }
    if (-not $allowed) { throw "Unsupported cleanup kind or target: $Kind" }
    # Reject junctions both at the target and in every ancestor.
    $current = $fullPath
    while ($current) {
        if (Test-Path -LiteralPath $current) {
            if ((Get-Item -LiteralPath $current -Force -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Reparse-point cleanup target' }
        }
        $current = Split-Path -Parent $current
    }
}

if (-not (Test-Path -LiteralPath $Manifest)) {
    throw "Manifest file not found: $Manifest"
}

$isDryRun = if ($Execute) { $false } else { $true }
if ([string]::IsNullOrWhiteSpace($OutputDir)) {
    $OutputDir = Split-Path -Parent ([System.IO.Path]::GetFullPath($Manifest))
}
[void](New-Item -ItemType Directory -Path $OutputDir -Force)
$logPath = Join-Path $OutputDir 'cleanup-log.jsonl'

$rawManifest = Get-Content -LiteralPath $Manifest -Raw -Encoding utf8
$items = @($rawManifest | ConvertFrom-Json)

function Get-VolumeFreeMap {
    $map = [ordered]@{}
    try {
        foreach ($v in @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and $_.DriveType -eq 'Fixed' })) {
            $map[[string]$v.DriveLetter] = [int64]$v.SizeRemaining
        }
    } catch {}
    return $map
}

function Test-ItemPrecondition {
    param(
        [Parameter(Mandatory)][string]$Precondition,
        [string]$TargetPath = ''
    )
    if ([string]::IsNullOrWhiteSpace($Precondition) -or $Precondition -eq 'none') {
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    if ($Precondition -match '^process_stopped:(.+)$') {
        $procNames = $Matches[1] -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
        foreach ($pn in $procNames) {
            try { Assert-CleanupProcessStopped -Names @($pn) }
            catch { return [PSCustomObject]@{ ok = $false; reason = $_.Exception.Message } }
        }
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    if ($Precondition -eq 'no_uv_lock') {
        try { Assert-CleanupProcessStopped -Names @('uv') }
        catch { return [PSCustomObject]@{ ok = $false; reason = $_.Exception.Message } }
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    if ($Precondition -eq 'worktree_clean') {
        if ([string]::IsNullOrWhiteSpace($TargetPath) -or -not (Test-Path -LiteralPath $TargetPath)) {
            return [PSCustomObject]@{ ok = $false; reason = "Worktree path does not exist: $TargetPath" }
        }
        $statusLines = @(& git -C $TargetPath status --porcelain --untracked-files=all --ignore-submodules=none 2>$null)
        if ($LASTEXITCODE -ne 0 -or $statusLines.Count -gt 0) {
            return [PSCustomObject]@{ ok = $false; reason = "Worktree is dirty or unreadable ($($statusLines.Count) modified/untracked entries)" }
        }
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    if ($Precondition -eq 'dir_empty') {
        if ([string]::IsNullOrWhiteSpace($TargetPath) -or -not (Test-Path -LiteralPath $TargetPath)) {
            return [PSCustomObject]@{ ok = $false; reason = "Directory does not exist: $TargetPath" }
        }
        $entries = @(Get-ChildItem -LiteralPath $TargetPath -Force -ErrorAction SilentlyContinue)
        if ($entries.Count -gt 0) {
            return [PSCustomObject]@{ ok = $false; reason = "Directory is not empty ($($entries.Count) entries)" }
        }
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    return [PSCustomObject]@{ ok = $false; reason = "Unknown precondition: $Precondition" }
}

$freeBefore = Get-VolumeFreeMap
$hadRefusal = $false

foreach ($item in $items) {
    $r = $null
    $kind = if ($item.PSObject.Properties['kind']) { [string]$item.kind } else { 'unknown' }
    $what = if ($item.PSObject.Properties['what']) { [string]$item.what } else { $kind }
    $class = if ($item.PSObject.Properties['classification']) { [string]$item.classification } else { '' }
    $targetPath = if ($item.PSObject.Properties['path']) { [string]$item.path } else { '' }
    $action = if ($item.PSObject.Properties['action'] -and $item.action) { [string]$item.action } elseif ($item.PSObject.Properties['action_on_approval']) { [string]$item.action_on_approval } else { $targetPath }
    $precondition = if ($item.PSObject.Properties['precondition'] -and $item.precondition) { [string]$item.precondition } else { 'none' }

    # Refuse anything that is not safe-mechanical
    if ($class -ne 'safe-mechanical') {
        $msg = "REFUSED: '$what' ($kind) has classification '$class'; only 'safe-mechanical' items may be executed."
        Write-Warning $msg
        $logEntry = [ordered]@{
            timestamp    = (Get-Date).ToUniversalTime().ToString('o')
            item         = $what
            kind         = $kind
            path         = $targetPath
            action       = $action
            bytes_before = 0
            bytes_after  = 0
            outcome      = 'refused'
            stderr       = $msg
        }
        ($logEntry | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8
        $hadRefusal = $true
        continue
    }

    # Trap guard: never run uv cache clean
    if ($action -match '\buv\s+cache\s+clean\b') {
        $msg = "REFUSED: '$what' ($kind) attempted 'uv cache clean'; only 'uv cache prune' is permitted."
        Write-Warning $msg
        $logEntry = [ordered]@{
            timestamp    = (Get-Date).ToUniversalTime().ToString('o')
            item         = $what
            kind         = $kind
            path         = $targetPath
            action       = $action
            bytes_before = 0
            bytes_after  = 0
            outcome      = 'refused'
            stderr       = $msg
        }
        ($logEntry | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8
        $hadRefusal = $true
        continue
    }

    $targetFullyQualified = -not [string]::IsNullOrWhiteSpace($targetPath) -and [IO.Path]::IsPathFullyQualified($targetPath)
    try {
        $preCheck = if ($targetFullyQualified) { Test-ItemPrecondition -Precondition $precondition -TargetPath $targetPath } else { [PSCustomObject]@{ ok = $true } }
    } catch {
        $preCheck = [PSCustomObject]@{ ok = $false; reason = "Precondition inspection failed: $($_.Exception.Message)" }
    }
    if (-not $preCheck.ok) {
        $logEntry = [ordered]@{
            timestamp    = (Get-Date).ToUniversalTime().ToString('o')
            item         = $what
            kind         = $kind
            path         = $targetPath
            action       = $action
            bytes_before = 0
            bytes_after  = 0
            outcome      = 'skipped_precondition'
            stderr       = $preCheck.reason
        }
        ($logEntry | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8
        $hadRefusal = $true
        continue
    }

    [int64]$bytesBefore = 0
    if ($targetFullyQualified -and (Test-Path -LiteralPath $targetPath)) {
        $bytesBefore = (Measure-TreeFast -LiteralPath $targetPath -TimeoutSeconds 5).bytes
    }

    if ($isDryRun) {
        $logEntry = [ordered]@{
            timestamp    = (Get-Date).ToUniversalTime().ToString('o')
            item         = $what
            kind         = $kind
            path         = $targetPath
            action       = $action
            bytes_before = $bytesBefore
            bytes_after  = $bytesBefore
            outcome      = 'dry_run'
            stderr       = ''
        }
        ($logEntry | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8
        continue
    }

    # Execute safe-mechanical item
    $outcome = 'executed'
    $stderrStr = ''
    try {
        if (-not $targetFullyQualified) { throw 'Cleanup requires an absolute approved target' }
        switch ($kind) {
            'cache_npm' {
                Assert-CleanupProcessStopped -Names @('npm')
                $r = Invoke-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'cache_pnpm' {
                Assert-CleanupProcessStopped -Names @('pnpm')
                $r = Invoke-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'cache_uv' {
                Assert-CleanupProcessStopped -Names @('uv')
                $r = Invoke-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'cache_pip' {
                Assert-CleanupProcessStopped -Names @('pip')
                $r = Invoke-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'cache_nuget' {
                Assert-CleanupProcessStopped -Names @('dotnet', 'MSBuild', 'VBCSCompiler')
                $r = Invoke-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'worktree_prunable' {
                $r = Invoke-CommandWithTimeout -FilePath 'git' -ArgumentList @('-C', $targetPath, 'worktree', 'prune') -TimeoutSeconds 30
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            'worktree_empty_parent' {
                if ((Split-Path -Leaf $targetPath) -notlike '*-worktrees') { throw 'Not a worktree parent directory' }
                if (@(Get-ChildItem -LiteralPath $targetPath -Force -ErrorAction Stop).Count) { throw 'Worktree parent is no longer empty' }
                Remove-Item -LiteralPath $targetPath -Force -ErrorAction Stop
            }
            'worktree_merged_clean' {
                Assert-WorktreeEvidence -Item $item -TargetPath $targetPath
                $r = Invoke-CommandWithTimeout -FilePath 'git' -ArgumentList @('-C', $targetPath, 'worktree', 'remove', '--force', '--force', $targetPath) -TimeoutSeconds 30
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = $r.stderr }
            }
            default {
                Assert-RecursiveCleanupTarget -Kind $kind -TargetPath $targetPath
                $guardNames = switch ($kind) {
                    'cache_yarn' { @('yarn') }
                    'temp_pytest_dirs' { @('pytest') }
                    'cache_browser_chrome' { @('chrome') }
                    'cache_browser_edge' { @('msedge') }
                    default { throw 'Unsupported cleanup process guard' }
                }
                Assert-CleanupProcessStopped -Names $guardNames
                if (-not [string]::IsNullOrWhiteSpace($targetPath) -and (Test-Path -LiteralPath $targetPath)) {
                    Remove-Item -LiteralPath $targetPath -Recurse -Force -ErrorAction Stop
                } else {
                    $outcome = 'skipped_missing'
                }
            }
        }
        if ($null -ne $r) {
            if ($r.error) { $outcome = 'failed'; $stderrStr = (@($stderrStr, $r.error) | Where-Object { $_ }) -join '; ' }
        }
    } catch {
        $outcome = 'failed'
        $stderrStr = $_.Exception.Message
    } finally {
        $r = $null
    }
    if ($outcome -eq 'failed') { $hadRefusal = $true }

    [int64]$bytesAfter = 0
    if ($targetFullyQualified -and (Test-Path -LiteralPath $targetPath)) {
        $bytesAfter = (Measure-TreeFast -LiteralPath $targetPath -TimeoutSeconds 5).bytes
    }

    $logEntry = [ordered]@{
        timestamp    = (Get-Date).ToUniversalTime().ToString('o')
        item         = $what
        kind         = $kind
        path         = $targetPath
        action       = $action
        bytes_before = $bytesBefore
        bytes_after  = $bytesAfter
        outcome      = $outcome
        stderr       = $stderrStr
    }
    ($logEntry | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8
}

$freeAfter = Get-VolumeFreeMap
$volSummary = [ordered]@{
    timestamp   = (Get-Date).ToUniversalTime().ToString('o')
    kind        = 'volume_free_space'
    dry_run     = $isDryRun
    free_before = $freeBefore
    free_after  = $freeAfter
}
($volSummary | ConvertTo-Json -Compress) | Add-Content -LiteralPath $logPath -Encoding utf8

if ($hadRefusal) {
    exit 2
}
exit 0
