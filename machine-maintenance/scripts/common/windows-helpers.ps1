# Shared helpers for Windows machine-maintenance audit and cleanup scripts.
Set-StrictMode -Version Latest

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = [Security.Principal.WindowsPrincipal]::new($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Test-WorktreeLocked {
    param([Parameter(Mandatory)][string]$WorktreePath)
    # Git emits UTF-8; decode it as such so a non-ASCII gitdir survives a legacy console code page.
    $previousOutputEncoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        $gitDirectory = "$(& git -C $WorktreePath rev-parse --absolute-git-dir 2>$null)".Trim()
    } finally {
        [Console]::OutputEncoding = $previousOutputEncoding
    }
    return (-not [string]::IsNullOrWhiteSpace($gitDirectory)) -and (Test-Path -LiteralPath (Join-Path $gitDirectory 'locked'))
}

function Get-CleanupProcessSnapshot {
    # CIM, unlike Get-Process, exposes full command lines, so cleanup guards
    # can see runtime-hosted tools (python -m pip, node npm-cli.js). A denied
    # query throws; callers treat a failed inspection as not-idle.
    return @(Get-CimInstance -ClassName Win32_Process -ErrorAction Stop | ForEach-Object {
        [PSCustomObject]@{
            Name        = [string]$_.Name
            ProcessId   = $_.ProcessId
            CommandLine = if ($_.PSObject.Properties['CommandLine']) { $_.CommandLine } else { $null }
        }
    })
}

function Format-Bytes {
    param([int64]$Bytes)
    if ($Bytes -ge 1GB) {
        return ('{0:N2} GB' -f ($Bytes / 1GB))
    }
    if ($Bytes -ge 1MB) {
        return ('{0:N1} MB' -f ($Bytes / 1MB))
    }
    if ($Bytes -ge 1KB) {
        return ('{0:N1} KB' -f ($Bytes / 1KB))
    }
    return "$Bytes B"
}

function New-Finding {
    param(
        [Parameter(Mandatory)][string]$Section,
        [Parameter(Mandatory)][string]$Kind,
        [Parameter(Mandatory)][string]$What,
        [string]$Path = '',
        [Parameter(Mandatory)][string]$Evidence,
        [Parameter(Mandatory)][string]$Recommendation,
        [ValidateSet('high', 'medium', 'low')][string]$Confidence = 'high',
        [Parameter(Mandatory)][string]$Rationale,
        [Parameter(Mandatory)][string]$ActionOnApproval,
        [ValidateSet('safe-mechanical', 'needs-judgment', 'needs-elevation')][string]$Classification = 'needs-judgment',
        [int64]$ReclaimBytes = 0,
        [string]$Precondition = 'none',
        [string]$Action = '',
        [string]$TipSha = '',
        [string]$AuditedHead = '',
        [string]$AuditedBranch = '',
        [string]$MergeRef = '',
        [string]$MergeHead = '',
        [string]$MergeProof = 'ancestor'
    )
    if ([string]::IsNullOrWhiteSpace($Action)) {
        $Action = $ActionOnApproval
    }
    return [PSCustomObject][ordered]@{
        kind               = $Kind
        what               = $What
        path               = $Path
        evidence           = $Evidence
        recommendation     = $Recommendation
        confidence         = $Confidence
        rationale          = $Rationale
        action_on_approval = $ActionOnApproval
        section            = $Section
        os                 = 'windows'
        classification     = $Classification
        reclaim_bytes      = [int64]$ReclaimBytes
        precondition       = $Precondition
        action             = $Action
        tip_sha            = $TipSha
        audited_head       = $AuditedHead
        audited_branch     = $AuditedBranch
        merge_ref          = $MergeRef
        merge_head         = $MergeHead
        merge_proof        = $MergeProof
    }
}

function Measure-TreeFast {
    param(
        [Parameter(Mandatory)][string]$LiteralPath,
        [int]$TimeoutSeconds = 8,
        [int]$MaxFiles = 200000
    )
    $result = [ordered]@{
        path         = $LiteralPath
        exists       = $false
        bytes        = [int64]0
        file_count   = [int64]0
        newest_mtime = $null
        truncated    = $false
        error        = $null
    }
    if ([string]::IsNullOrWhiteSpace($LiteralPath) -or -not (Test-Path -LiteralPath $LiteralPath)) {
        return [PSCustomObject]$result
    }
    try {
        $item = Get-Item -LiteralPath $LiteralPath -Force -ErrorAction Stop
        $result.exists = $true
        if (-not $item.PSIsContainer) {
            $result.bytes = [int64]$item.Length
            $result.file_count = 1
            $result.newest_mtime = $item.LastWriteTimeUtc.ToString('o')
            return [PSCustomObject]$result
        }

        $opts = [System.IO.EnumerationOptions]::new()
        $opts.RecurseSubdirectories = $true
        $opts.IgnoreInaccessible = $true
        $opts.AttributesToSkip = [System.IO.FileAttributes]::ReparsePoint -bor [System.IO.FileAttributes]::Offline

        $dirInfo = [System.IO.DirectoryInfo]::new($LiteralPath)
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        [int64]$totalBytes = 0
        [int64]$count = 0
        [datetime]$newest = [datetime]::MinValue

        foreach ($file in $dirInfo.EnumerateFiles('*', $opts)) {
            $totalBytes += $file.Length
            $count++
            if ($file.LastWriteTimeUtc -gt $newest) {
                $newest = $file.LastWriteTimeUtc
            }
            if (($count % 2048 -eq 0) -and ($sw.Elapsed.TotalSeconds -ge $TimeoutSeconds -or $count -ge $MaxFiles)) {
                $result.truncated = $true
                break
            }
        }
        $sw.Stop()
        $result.bytes = $totalBytes
        $result.file_count = $count
        if ($newest -gt [datetime]::MinValue) {
            $result.newest_mtime = $newest.ToString('o')
        }
    } catch {
        $result.error = $_.Exception.Message
    }
    return [PSCustomObject]$result
}

function Invoke-CommandWithTimeout {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @(),
        [int]$TimeoutSeconds = 15,
        [string]$WorkingDirectory = ''
    )
    $out = [ordered]@{
        exit_code = -1
        stdout    = ''
        stderr    = ''
        timed_out = $false
        error     = $null
    }
    try {
        $cmd = Get-Command -Name $FilePath -ErrorAction Stop
        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $extension = [System.IO.Path]::GetExtension($cmd.Source)
        if ($extension -eq '.ps1') {
            $psi.FileName = [Environment]::ProcessPath
            foreach ($arg in @('-NoProfile', '-File', $cmd.Source) + $ArgumentList) {
                $psi.ArgumentList.Add($arg)
            }
        } elseif ($extension -in @('.cmd', '.bat')) {
            $psi.FileName = if ($env:ComSpec) { $env:ComSpec } else { 'cmd.exe' }
            $variablePrefix = "MM_$([Guid]::NewGuid().ToString('N'))"
            $commandVariable = "${variablePrefix}_COMMAND"
            $psi.Environment[$commandVariable] = $cmd.Source
            # Launch the batch file directly: CALL reparses its expanded command
            # line, so a literal %PATH% argument expands a second time and quoted
            # carets double. Delayed expansion inserts each value only after cmd
            # has tokenized the line, which keeps metacharacters data, and an
            # embedded quote is doubled so the value stays inside one quoted
            # token for the batch parameter split.
            $commandLine = "`"!$commandVariable!`""
            for ($index = 0; $index -lt $ArgumentList.Count; $index++) {
                $argumentVariable = "${variablePrefix}_ARG_$index"
                $psi.Environment[$argumentVariable] = $ArgumentList[$index].Replace('"', '""')
                $commandLine += " `"!$argumentVariable!`""
            }
            $psi.Arguments = "/D /V:ON /S /C `"$commandLine`""
        } else {
            $psi.FileName = $cmd.Source
            foreach ($arg in $ArgumentList) {
                $psi.ArgumentList.Add($arg)
            }
        }
        if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory) -and (Test-Path -LiteralPath $WorkingDirectory)) {
            $psi.WorkingDirectory = $WorkingDirectory
        }
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true

        $proc = [System.Diagnostics.Process]::new()
        $proc.StartInfo = $psi
        [void]$proc.Start()
        $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
            try { $proc.Kill($true) } catch {}
            $out.timed_out = $true
            $out.error = "Timed out after ${TimeoutSeconds}s"
            return [PSCustomObject]$out
        }
        $proc.WaitForExit()
        $out.exit_code = $proc.ExitCode
        $out.stdout = $stdoutTask.GetAwaiter().GetResult().Trim()
        $out.stderr = $stderrTask.GetAwaiter().GetResult().Trim()
    } catch {
        $out.error = $_.Exception.Message
    }
    return [PSCustomObject]$out
}
