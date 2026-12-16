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

function Assert-WorktreeEvidence {
    param($Item, [string]$TargetPath)
    foreach ($field in @('audited_head', 'audited_branch', 'merge_ref', 'merge_head')) {
        if (-not $Item.PSObject.Properties[$field] -or ($field -ne 'audited_branch' -and [string]::IsNullOrWhiteSpace([string]$Item.$field))) {
            throw "Missing worktree evidence: $field; re-run the audit"
        }
    }
    $previousOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        $status = @(& git -C $TargetPath status --porcelain --untracked-files=all --ignore-submodules=none 2>$null)
        if ($LASTEXITCODE -ne 0 -or $status.Count) { throw 'Worktree is dirty or unreadable; re-run the audit' }
        $directory = "$(& git -C $TargetPath rev-parse --absolute-git-dir 2>$null)".Trim()
        if ($LASTEXITCODE -ne 0 -or -not $directory) { throw 'Cannot resolve worktree administrative directory; re-run the audit' }
        if (Test-Path -LiteralPath (Join-Path $directory 'locked')) { throw 'Worktree is locked; re-run the audit' }
        if (@(Get-ChildItem -LiteralPath $directory -Filter '*.lock' -Force -ErrorAction Stop).Count) { throw 'Worktree has active Git locks; re-run the audit' }
        $head = "$(& git -C $TargetPath rev-parse HEAD 2>$null)".Trim()
        if ($LASTEXITCODE -ne 0 -or $head -ne $Item.audited_head) { throw 'Worktree HEAD changed; re-run the audit' }
        $branch = "$(& git -C $TargetPath symbolic-ref -q HEAD 2>$null)".Trim()
        if ($LASTEXITCODE -notin @(0, 1) -or $branch -ne $Item.audited_branch) { throw 'Worktree branch changed; re-run the audit' }
        $mergeHead = "$(& git -C $TargetPath rev-parse --verify $Item.merge_ref 2>$null)".Trim()
        if ($LASTEXITCODE -ne 0 -or $mergeHead -ne $Item.merge_head) { throw 'Worktree merge reference changed; re-run the audit' }
        $mergeProof = if ($Item.PSObject.Properties['merge_proof']) { $Item.merge_proof } else { 'ancestor' }
        if ($mergeProof -ne 'squash_merged') {
            & git -C $TargetPath merge-base --is-ancestor $Item.audited_head $Item.merge_head 2>$null
            if ($LASTEXITCODE -ne 0) { throw 'Worktree ancestry proof no longer holds; re-run the audit' }
        }
    } finally {
        [Console]::OutputEncoding = $previousOutputEncoding
    }
}

function Test-CleanupProcessesStopped {
    param([Parameter(Mandatory)][string[]]$Names)
    # Full command-line matching catches runtime-hosted forms that a name-only
    # Get-Process misses: python -m pip, node npm-cli.js, uv and uvx shims. The
    # anchors keep an unrelated process that merely mentions a tool name in an
    # argument from blocking the item.
    $protectedPatterns = @(foreach ($tool in $Names) {
        switch ($tool) {
            'pip' { 'pip(?:[0-9]+(?:\.[0-9]+)*)?' }
            'pytest' { 'pytest(?:-[0-9]+(?:\.[0-9]+)*)?' }
            'npm' { '(?:npm|npx)' }
            'pnpm' { '(?:pnpm|pnpx)' }
            'uv' { '(?:uv|uvx)' }
            default { [regex]::Escape($tool) }
        }
    })
    try {
        $processes = @(Get-CleanupProcessSnapshot)
    } catch {
        # A failed inspection is not evidence of inactivity; fail closed.
        return [PSCustomObject]@{ ok = $false; reason = "Process inspection failed: $($_.Exception.Message)" }
    }
    foreach ($process in $processes) {
        $name = [IO.Path]::GetFileNameWithoutExtension([string]$process.Name)
        foreach ($protected in $protectedPatterns) {
            if ($name -match "^(?:$protected)$") {
                return [PSCustomObject]@{ ok = $false; reason = "Process '$name' is running" }
            }
        }
        if ($name -match '^(node|pythonw?[0-9.]*|py|pwsh|powershell)$') {
            if ([string]::IsNullOrWhiteSpace([string]$process.CommandLine)) {
                return [PSCustomObject]@{ ok = $false; reason = "Cannot inspect command line for runtime '$name' (PID $($process.ProcessId)); refusing" }
            }
            foreach ($protected in $protectedPatterns) {
                $pattern = '(?i)(^|[\\/\s"'']){0}(?:-cli)?(?:[.\s"''\\/]|$)' -f $protected
                if ($process.CommandLine -match $pattern) {
                    return [PSCustomObject]@{ ok = $false; reason = "Runtime '$name' is running a protected operation (PID $($process.ProcessId))" }
                }
            }
        }
    }
    return [PSCustomObject]@{ ok = $true; reason = '' }
}

function Test-ItemPrecondition {
    param(
        [Parameter(Mandatory)][string]$Precondition,
        [string]$TargetPath = '',
        $Item
    )
    if ([string]::IsNullOrWhiteSpace($Precondition) -or $Precondition -eq 'none') {
        return [PSCustomObject]@{ ok = $true; reason = '' }
    }
    if ($Precondition -match '^process_stopped:(.*)$') {
        $procNames = @($Matches[1] -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        if (-not $procNames.Count) {
            return [PSCustomObject]@{ ok = $false; reason = 'Empty process guard' }
        }
        return Test-CleanupProcessesStopped -Names $procNames
    }
    if ($Precondition -eq 'no_uv_lock') {
        return Test-CleanupProcessesStopped -Names @('uv')
    }
    if ($Precondition -eq 'worktree_clean') {
        if ([string]::IsNullOrWhiteSpace($TargetPath) -or -not (Test-Path -LiteralPath $TargetPath)) {
            return [PSCustomObject]@{ ok = $false; reason = "Worktree path does not exist: $TargetPath" }
        }
        try {
            Assert-WorktreeEvidence -Item $Item -TargetPath $TargetPath
            return [PSCustomObject]@{ ok = $true; reason = '' }
        } catch {
            return [PSCustomObject]@{ ok = $false; reason = $_.Exception.Message }
        }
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

function Get-ReparsePointAncestor {
    param([Parameter(Mandatory)][string]$Path)
    $current = [System.IO.Path]::GetFullPath($Path)
    while (-not [string]::IsNullOrWhiteSpace($current)) {
        if ((Get-Item -LiteralPath $current -Force -ErrorAction Stop).Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            return $current
        }
        $root = [System.IO.Path]::GetPathRoot($current)
        if ($null -eq $root -or $current.Length -le $root.Length) {
            return ''
        }
        $parent = Split-Path -Parent $current
        if ([string]::IsNullOrWhiteSpace($parent) -or $parent -eq $current) {
            return ''
        }
        $current = $parent
    }
    return ''
}

function Get-ApprovedCacheCleanup {
    param(
        [Parameter(Mandatory)][string]$Kind,
        [Parameter(Mandatory)][string]$TargetPath
    )
    $tool = $Kind -replace '^cache_', ''
    $query = @()
    $clean = @()
    switch ($Kind) {
        'cache_pip' { $query = @('cache', 'dir'); $clean = @('cache', 'purge') }
        'cache_npm' { $query = @('config', 'get', 'cache'); $clean = @('cache', 'clean', '--force') }
        'cache_uv' { $query = @('cache', 'dir'); $clean = @('cache', 'prune') }
    }
    $reason = ''
    if (-not $clean.Count) {
        $reason = "No cache location query for kind '$Kind'"
    } elseif (-not [System.IO.Path]::IsPathFullyQualified($TargetPath)) {
        $reason = "Approved cache path is not absolute: $TargetPath"
    } elseif (-not (Test-Path -LiteralPath $TargetPath)) {
        $reason = "Approved cache path does not exist: $TargetPath"
    } elseif (-not (Get-Item -LiteralPath $TargetPath -Force).PSIsContainer) {
        $reason = "Approved cache path is not a directory: $TargetPath"
    } else {
        try {
            $reparsePoint = Get-ReparsePointAncestor -Path $TargetPath
            if ($reparsePoint) {
                $reason = "Approved cache path or an ancestor is a reparse point: $reparsePoint"
            }
        } catch {
            $reason = "Approved cache path could not be inspected for reparse points: $($_.Exception.Message)"
        }
    }
    if (-not $reason) {
        # The tool's own location query decides what its clean command clears, so
        # a cache that moved since the audit is refused rather than cleaned.
        $queryResult = Invoke-CommandWithTimeout -FilePath $tool -ArgumentList $query -TimeoutSeconds 30
        if ($queryResult.error) {
            $reason = "$tool cache location query failed: $($queryResult.error)"
        } elseif ($queryResult.exit_code -ne 0) {
            $reason = "$tool cache location query exited $($queryResult.exit_code): $($queryResult.stderr)"
        } elseif ([string]::IsNullOrWhiteSpace($queryResult.stdout) -or $queryResult.stdout -match '[\r\n]') {
            $reason = "$tool cache location query did not report one path: $($queryResult.stdout)"
        } elseif (-not [System.IO.Path]::IsPathFullyQualified($queryResult.stdout)) {
            $reason = "$tool reported a relative cache path: $($queryResult.stdout)"
        } else {
            $targetFull = [System.IO.Path]::GetFullPath($TargetPath).TrimEnd('\', '/')
            $reportedFull = [System.IO.Path]::GetFullPath($queryResult.stdout).TrimEnd('\', '/')
            if (-not [System.StringComparer]::OrdinalIgnoreCase.Equals($reportedFull, $targetFull)) {
                $reason = "$tool cache resolves to '$($queryResult.stdout)', not the approved '$TargetPath'"
            }
        }
    }
    if ($reason) {
        return [PSCustomObject]@{ ok = $false; reason = $reason; tool = ''; arguments = @() }
    }
    return [PSCustomObject]@{ ok = $true; reason = ''; tool = $tool; arguments = $clean }
}

$freeBefore = Get-VolumeFreeMap
$hadRefusal = $false
$hadFailure = $false

$ExactDeleteDirKinds = @(
    'cache_sublime_index'
    'cache_nvidia_dxcache'
    'cache_nvidia_glcache'
    'cache_d3dscache'
    'cache_puppeteer'
    'cache_go_build'
    'worktree_empty_parent'
)

$CacheCleanupKinds = @(
    'cache_pip'
    'cache_npm'
    'cache_uv'
)

foreach ($item in $items) {
    $kind = if ($item.PSObject.Properties['kind']) { [string]$item.kind } else { 'unknown' }
    $what = if ($item.PSObject.Properties['what']) { [string]$item.what } else { $kind }
    $class = if ($item.PSObject.Properties['classification']) { [string]$item.classification } else { '' }
    $targetPath = if ($item.PSObject.Properties['path']) { [string]$item.path } else { '' }
    $action = if ($item.PSObject.Properties['action'] -and $item.action) { [string]$item.action } elseif ($item.PSObject.Properties['action_on_approval']) { [string]$item.action_on_approval } else { $targetPath }
    $precondition = if ($item.PSObject.Properties['precondition'] -and $item.precondition) { [string]$item.precondition } else { 'none' }

    # Refuse anything that is not safe-mechanical
    if ($class -ne 'safe-mechanical') {
        $msg = "REFUSED: '$what' ($kind) has classification '$class'; only 'safe-mechanical' items may be executed. Suggested command to run manually if approved: $action"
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

    # A relative or empty manifest path resolves against the runner's working
    # directory, so cleanup cannot prove it would touch the approved target.
    if ([string]::IsNullOrWhiteSpace($targetPath) -or -not [System.IO.Path]::IsPathFullyQualified($targetPath)) {
        $msg = "REFUSED: '$what' ($kind) approved target path is not absolute: '$targetPath'"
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

    $preCheck = Test-ItemPrecondition -Precondition $precondition -TargetPath $targetPath -Item $item
    if (-not $preCheck.ok) {
        if ($kind -eq 'worktree_merged_clean') { $hadRefusal = $true }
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
        continue
    }

    [int64]$bytesBefore = 0
    if (-not [string]::IsNullOrWhiteSpace($targetPath) -and (Test-Path -LiteralPath $targetPath)) {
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
        switch ($kind) {
            { $CacheCleanupKinds -contains $_ } {
                $cacheCheck = Get-ApprovedCacheCleanup -Kind $kind -TargetPath $targetPath
                if (-not $cacheCheck.ok) {
                    $outcome = 'refused'
                    $stderrStr = $cacheCheck.reason
                    $hadRefusal = $true
                } else {
                    $r = Invoke-CommandWithTimeout -FilePath $cacheCheck.tool -ArgumentList $cacheCheck.arguments -TimeoutSeconds 120
                    if ($r.exit_code -ne 0) {
                        $outcome = 'failed'
                        $stderrStr = if ($r.stderr) { $r.stderr } elseif ($r.error) { $r.error } elseif ($r.timed_out) { 'Command timed out' } else { "Command exited with code $($r.exit_code)" }
                    }
                }
            }
            'worktree_prunable' {
                $r = Invoke-CommandWithTimeout -FilePath 'git' -ArgumentList @('-C', $targetPath, 'worktree', 'prune') -TimeoutSeconds 30
                if ($r.exit_code -ne 0) { $outcome = 'failed'; $stderrStr = if ($r.stderr) { $r.stderr } elseif ($r.error) { $r.error } elseif ($r.timed_out) { 'Command timed out' } else { "Command exited with code $($r.exit_code)" } }
            }
            'worktree_merged_clean' {
                try {
                    Assert-WorktreeEvidence -Item $item -TargetPath $targetPath
                } catch {
                    $outcome = 'refused'
                    $stderrStr = $_.Exception.Message
                    $hadRefusal = $true
                }
                $auditedTip = if ($item.PSObject.Properties['tip_sha']) { ([string]$item.tip_sha).Trim() } else { '' }
                $currentTip = "$(& git -C $targetPath rev-parse HEAD 2>$null)".Trim()
                $isLocked = Test-WorktreeLocked -WorktreePath $targetPath
                if ($outcome -eq 'refused' -or [string]::IsNullOrWhiteSpace($auditedTip) -or $currentTip -ne $auditedTip) {
                    if ($outcome -ne 'refused') {
                        $outcome = 'refused'
                        $stderrStr = 'Worktree tip changed since audit; re-run the audit before removal'
                        $hadRefusal = $true
                    }
                } elseif ($isLocked) {
                    $outcome = 'refused'
                    $stderrStr = 'Worktree is locked; refusing removal'
                    $hadRefusal = $true
                } else {
                    $utf8NoBomEncoding = [System.Text.UTF8Encoding]::new($false)
                    $invokeWithUtf8OutputEncoding = {
                        param([scriptblock]$ActionScript)
                        $previousOutputEncoding = [Console]::OutputEncoding
                        try {
                            [Console]::OutputEncoding = $utf8NoBomEncoding
                            return (& $ActionScript)
                        } finally {
                            [Console]::OutputEncoding = $previousOutputEncoding
                        }
                    }
                    $commonGitDirectory, $worktreeRoot = & $invokeWithUtf8OutputEncoding {
                        $paths = @(& git -C $targetPath rev-parse --path-format=absolute --git-common-dir --show-toplevel 2>$null)
                        if ($LASTEXITCODE -eq 0 -and $paths.Count -eq 2) { $paths }
                    }
                    $previousLcAll = $env:LC_ALL
                    $previousLang = $env:LANG
                    try {
                        $env:LC_ALL = 'C'
                        $env:LANG = 'C'
                        $r = Invoke-CommandWithTimeout -FilePath 'git' -ArgumentList @('-C', $targetPath, 'worktree', 'remove', '--force', $targetPath) -TimeoutSeconds 30
                    } finally {
                        $env:LC_ALL = $previousLcAll
                        $env:LANG = $previousLang
                    }
                    if ($r.exit_code -ne 0) {
                        $outcome = 'failed'
                        $removalDiagnostic = if ($r.stderr) { $r.stderr } elseif ($r.error) { $r.error } elseif ($r.timed_out) { 'Command timed out' } else { "Command exited with code $($r.exit_code)" }
                        if ($r.stderr -match '(?m)^fatal: (?:cannot remove a locked working tree|.+ is a locked working tree)') {
                            $outcome = 'refused'
                            $stderrStr = $removalDiagnostic
                            $hadRefusal = $true
                        }
                        $normalizeWorktreePath = {
                            param([string]$RawPath)
                            if ([string]::IsNullOrWhiteSpace($RawPath)) {
                                return $null
                            }
                            try {
                                $candidate = $RawPath
                                if ($candidate.StartsWith('\\?\UNC\', [System.StringComparison]::OrdinalIgnoreCase)) {
                                    $candidate = '\\' + $candidate.Substring(8)
                                } elseif ($candidate.StartsWith('\\?\', [System.StringComparison]::Ordinal)) {
                                    $candidate = $candidate.Substring(4)
                                }
                                if (-not [System.IO.Path]::IsPathFullyQualified($candidate)) {
                                    return $null
                                }
                                $fullPath = [System.IO.Path]::GetFullPath($candidate)
                                $pathRoot = [System.IO.Path]::GetPathRoot($fullPath)
                                if ($null -ne $pathRoot -and $fullPath.Length -gt $pathRoot.Length) {
                                    $fullPath = $fullPath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
                                }
                                return $fullPath
                            } catch {
                                return $null
                            }
                        }
                        $normalizedWorktreeRoot = & $normalizeWorktreePath $worktreeRoot
                        if ($outcome -eq 'refused') {
                        } elseif ([string]::IsNullOrWhiteSpace($commonGitDirectory) -or -not [System.IO.Path]::IsPathFullyQualified($commonGitDirectory)) {
                            $stderrStr = "$removalDiagnostic; worktree registration check unavailable (missing common git directory)"
                        } elseif ($null -eq $normalizedWorktreeRoot) {
                            $stderrStr = "$removalDiagnostic; worktree registration check unavailable (missing worktree root)"
                        } else {
                            try {
                                $listingResult = & $invokeWithUtf8OutputEncoding {
                                    Invoke-CommandWithTimeout -FilePath 'git' -ArgumentList @("--git-dir=$commonGitDirectory", 'worktree', 'list', '--porcelain', '-z') -TimeoutSeconds 15
                                }
                                if ($listingResult.exit_code -ne 0 -or $listingResult.timed_out -or $listingResult.error) {
                                    $listingDiagnostic = if ($listingResult.stderr) { $listingResult.stderr } elseif ($listingResult.error) { $listingResult.error } elseif ($listingResult.timed_out) { 'Command timed out' } else { "Command exited with code $($listingResult.exit_code)" }
                                    $stderrStr = "$removalDiagnostic; worktree registration check failed: $listingDiagnostic"
                                } elseif ([string]::IsNullOrEmpty($listingResult.stdout) -or -not $listingResult.stdout.EndsWith("`0`0", [System.StringComparison]::Ordinal)) {
                                    $stderrStr = "$removalDiagnostic; worktree registration check returned uninterpretable porcelain output"
                                } else {
                                    $normalizedTargetPath = & $normalizeWorktreePath $targetPath
                                    $tokens = $listingResult.stdout.Split([char]0)
                                    $expectWorktreeHeader = $true
                                    $listingInterpretable = ($null -ne $normalizedTargetPath)
                                    $targetStillListed = $false
                                    $recordCount = 0
                                    for ($tokenIndex = 0; $tokenIndex -lt ($tokens.Length - 1); $tokenIndex++) {
                                        $token = $tokens[$tokenIndex]
                                        if ($token.Length -eq 0) {
                                            if ($expectWorktreeHeader) {
                                                $listingInterpretable = $false
                                                break
                                            }
                                            $expectWorktreeHeader = $true
                                            continue
                                        }
                                        if ($expectWorktreeHeader) {
                                            if (-not $token.StartsWith('worktree ', [System.StringComparison]::Ordinal)) {
                                                $listingInterpretable = $false
                                                break
                                            }
                                            $normalizedRecordPath = & $normalizeWorktreePath $token.Substring(9)
                                            if ($null -eq $normalizedRecordPath) {
                                                $listingInterpretable = $false
                                                break
                                            }
                                            $recordCount++
                                            if ([System.StringComparer]::OrdinalIgnoreCase.Equals($normalizedRecordPath, $normalizedTargetPath) -or
                                                [System.StringComparer]::OrdinalIgnoreCase.Equals($normalizedRecordPath, $normalizedWorktreeRoot)) {
                                                $targetStillListed = $true
                                            }
                                            $expectWorktreeHeader = $false
                                        }
                                    }
                                    if (-not $listingInterpretable -or -not $expectWorktreeHeader -or $recordCount -eq 0) {
                                        $stderrStr = "$removalDiagnostic; worktree registration check returned uninterpretable porcelain output"
                                    } elseif ($targetStillListed) {
                                        $stderrStr = "$removalDiagnostic; worktree remains registered at $targetPath"
                                    } else {
                                        $outcome = 'removed'
                                        if (Test-Path -LiteralPath $targetPath) {
                                            $stderrStr = "$removalDiagnostic; worktree deregistered, leftover folder remains at $targetPath"
                                        } else {
                                            $stderrStr = "$removalDiagnostic; worktree deregistered"
                                        }
                                    }
                                }
                            } catch {
                                $stderrStr = "$removalDiagnostic; worktree registration check failed: $($_.Exception.Message)"
                            }
                        }
                    }
                }
            }
            'browser_cache_subdir' {
                $leaf = Split-Path -Leaf $targetPath
                if ($leaf -notin @('Cache', 'Code Cache', 'GPUCache')) {
                    $outcome = 'refused'
                    $stderrStr = "Refusing to delete '$targetPath': not a recognized browser cache subdirectory"
                    $hadRefusal = $true
                } elseif (Test-Path -LiteralPath $targetPath) {
                    Remove-Item -LiteralPath $targetPath -Recurse -Force -ErrorAction Stop
                } else {
                    $outcome = 'skipped_missing'
                }
            }
            'temp_file' {
                if (Test-Path -LiteralPath $targetPath -PathType Leaf) {
                    Remove-Item -LiteralPath $targetPath -Force -ErrorAction Stop
                } elseif (-not (Test-Path -LiteralPath $targetPath)) {
                    $outcome = 'skipped_missing'
                } else {
                    $outcome = 'refused'
                    $stderrStr = "temp_file target '$targetPath' is a directory; refusing recursive delete"
                    $hadRefusal = $true
                }
            }
            default {
                if ($ExactDeleteDirKinds -contains $kind) {
                    if (-not [string]::IsNullOrWhiteSpace($targetPath) -and (Test-Path -LiteralPath $targetPath)) {
                        Remove-Item -LiteralPath $targetPath -Recurse -Force -ErrorAction Stop
                    } else {
                        $outcome = 'skipped_missing'
                    }
                } else {
                    $outcome = 'refused'
                    $stderrStr = "No explicit cleanup handler for kind '$kind'; not touching '$targetPath'"
                    $hadRefusal = $true
                }
            }
        }
    } catch {
        $outcome = 'failed'
        $stderrStr = $_.Exception.Message
    }

    if ($outcome -eq 'failed') {
        $hadFailure = $true
    }
    [int64]$bytesAfter = 0
    if (-not [string]::IsNullOrWhiteSpace($targetPath) -and (Test-Path -LiteralPath $targetPath)) {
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
if ($hadFailure) {
    exit 1
}
exit 0
