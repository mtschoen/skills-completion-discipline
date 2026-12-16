# Windows fleet repository, branch, and worktree sweep section.
Set-StrictMode -Version Latest

function Test-SquashMergedTip {
    param(
        [Parameter(Mandatory)][string]$RepoPath,
        [Parameter(Mandatory)][string]$TipSha,
        [Parameter(Mandatory)][string]$ForgeToken,
        [string]$TrustedForgeBaseUrl = ''
    )
    # The token may only travel to the exact configured origin. The character
    # gate rejects a base that parses to a host other than the one it reads as
    # (userinfo, an encoded slash, a backslash, a path, a query, a fragment) and
    # anchors absolutely, because `$` also matches before a trailing newline. The
    # URI gate then rejects anything that is not a parsable exact HTTPS origin,
    # so an unparsable or non-https setting fails closed and sends no token.
    $trustedForge = $null
    if ($TrustedForgeBaseUrl -notmatch '\Ahttps://[^/\s\\?#@]+\z' -or
        -not [Uri]::TryCreate($TrustedForgeBaseUrl, [UriKind]::Absolute, [ref]$trustedForge) -or
        $trustedForge.Scheme -ne 'https' -or $trustedForge.UserInfo -or
        $trustedForge.AbsolutePath -ne '/' -or $trustedForge.Query -or
        $trustedForge.Fragment -or -not $trustedForge.Host) {
        throw 'A trusted HTTPS forge base URL is required'
    }
    # Build the request from the parsed authority, never from the raw setting.
    $forgeAuthority = $trustedForge.GetLeftPart([UriPartial]::Authority)
    $remoteUrl = (& git -C $RepoPath remote get-url origin 2>$null)
    if ($LASTEXITCODE -ne 0 -or $remoteUrl -notmatch '^(?:(?:https?|ssh)://[^/]+/|[^@/:]+@[^/:]+:)(?<owner>[\w.-]+)/(?<repository>[\w.-]+?)(?:\.git)?$') {
        throw 'Could not derive the forge repository from origin'
    }
    $owner = $Matches['owner']
    $repository = $Matches['repository']
    if ($owner -in '.', '..' -or $repository -in '.', '..') {
        throw 'Could not derive the forge repository from origin'
    }

    $noLazyFetch = @('--no-lazy-fetch')
    & git @noLazyFetch --version 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        # Older Git can verify ordinary clones locally, but can fetch from a promisor.
        $partialCloneSettings = & git -C $RepoPath config --name-only --get-regexp '^(extensions\.partialclone|remote\..*\.partialclonefilter)$' 2>$null
        if ($LASTEXITCODE -notin 0, 1) {
            throw 'Could not inspect Git partial clone configuration'
        }
        $promisorSettings = & git -C $RepoPath config --type=bool --get-regexp '^remote\..*\.promisor$' 2>$null
        if ($LASTEXITCODE -notin 0, 1) {
            throw 'Could not inspect Git promisor configuration'
        }
        if ($partialCloneSettings -or ($promisorSettings -match ' true$')) {
            throw 'Squash merge verification in a partial clone requires Git with --no-lazy-fetch support'
        }
        $noLazyFetch = @()
    }

    $headers = @{ Authorization = "token $ForgeToken" }
    $verificationFailure = $null
    for ($page = 1; ; $page++) {
        $apiUrl = "$forgeAuthority/api/v1/repos/$owner/$repository/pulls?state=closed&limit=50&page=$page"
        try {
            $pullRequests = Invoke-RestMethod -Uri $apiUrl -Headers $headers -Method Get -TimeoutSec 10 -MaximumRedirection 0 -ErrorAction Stop
        } catch {
            throw "Could not read closed pull requests (page $page)"
        }
        if ($pullRequests -isnot [array]) {
            throw "Expected a list of closed pull requests (page $page)"
        }
        if ($pullRequests.Count -eq 0) { break }
        $mergedHeads = [System.Collections.Generic.List[string]]::new()
        foreach ($pullRequest in $pullRequests) {
            if (-not $pullRequest.merged) { continue }
            $headSha = $pullRequest.head.sha
            $mergeCommitSha = $pullRequest.merge_commit_sha
            if ($headSha -notmatch '^(?:[0-9a-f]{40}|[0-9a-f]{64})$') {
                throw "Missing or invalid merged pull request head (page $page)"
            }
            if ($mergeCommitSha -notmatch '^(?:[0-9a-f]{40}|[0-9a-f]{64})$') {
                throw "Missing or invalid pull request merge result (page $page)"
            }
            (& git @noLazyFetch -C $RepoPath merge-base --is-ancestor $mergeCommitSha origin/main 2>$null)
            if ($LASTEXITCODE -eq 1) { continue }
            if ($LASTEXITCODE -ne 0) {
                $verificationFailure ??= "Could not verify pull request merge ancestry (page $page)"
                continue
            }
            (& git @noLazyFetch -C $RepoPath cat-file -e "$headSha^{commit}" 2>$null)
            if ($LASTEXITCODE -eq 0) {
                $mergedHeads.Add($headSha)
            } else {
                $verificationFailure ??= 'Some merged pull request heads are unavailable in local Git history'
            }
        }
        if ($mergedHeads.Count -gt 0) {
            $stdinLines = @($TipSha, '^origin/main') + @($mergedHeads | ForEach-Object { "^$_" })
            # Exactly one count line is proof; an absent or extra line is not.
            $revCountLines = @($stdinLines | & git @noLazyFetch -C $RepoPath rev-list --stdin --count 2>$null)
            if ($LASTEXITCODE -ne 0 -or $revCountLines.Count -ne 1 -or "$($revCountLines[0])" -notmatch '^\d+$') {
                throw 'Could not compare the worktree tip with merged pull request heads'
            }
            if ("$($revCountLines[0])" -eq '0') {
                return $true
            }
        }
    }
    if ($verificationFailure) {
        throw $verificationFailure
    }
    return $false
}

function Invoke-ReposAudit {
    param(
        [Parameter(Mandatory)][string]$HomeDir,
        [Parameter(Mandatory)][string]$LocalAppData,
        [string[]]$RepoRoots = @(),
        [string]$ForgeToken = '',
        [string]$TrustedForgeBaseUrl = ''
    )
    $findings = [System.Collections.Generic.List[object]]::new()
    $clean = [System.Collections.Generic.List[string]]::new()
    $blocked = [System.Collections.Generic.List[string]]::new()

    if (-not $RepoRoots -or $RepoRoots.Count -eq 0) {
        $RepoRoots = @($HomeDir)
    }

    $effectiveRoots = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $worktreeParentPaths = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $worktreeParents = [System.Collections.Generic.List[object]]::new()
    $repoDirs = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $repoScanIncomplete = $false
    foreach ($root in $RepoRoots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $rootPath = (Get-Item -LiteralPath $root).FullName
        if (-not $effectiveRoots.Add($rootPath)) { continue }
        foreach ($dir in @(Get-ChildItem -LiteralPath $rootPath -Directory -ErrorAction SilentlyContinue)) {
            if ($dir.Name -like '*-worktrees') {
                if ($worktreeParentPaths.Add($dir.FullName)) {
                    $worktreeParents.Add([PSCustomObject]@{ Parent = $dir; RootPath = $rootPath })
                }
                continue
            }
            $gitEntry = Join-Path $dir.FullName '.git'
            $probeError = $null
            $hasGitEntry = Test-Path -LiteralPath $gitEntry -ErrorAction SilentlyContinue -ErrorVariable probeError
            if ($probeError) {
                $repoScanIncomplete = $true
                $blocked.Add("Could not inspect $($dir.FullName): $($probeError[0].Exception.Message)")
            }
            if ($hasGitEntry) {
                [void]$repoDirs.Add($dir.FullName)
            }
        }
    }

    $repoSummaries = [System.Collections.Generic.List[object]]::new()
    $worktreeSummaries = [System.Collections.Generic.List[object]]::new()
    [int]$staleWorktreeCount = 0
    [int]$goneBranchTotal = 0
    [int]$masterRepoCount = 0

    foreach ($repo in ($repoDirs | Sort-Object)) {
        $branch = (& git -C $repo rev-parse --abbrev-ref HEAD 2>$null)
        if ($LASTEXITCODE -ne 0) {
            $findings.Add((New-Finding -Section 'repos' -Kind 'repo_corrupt_git' -What "Corrupt or unreadable .git in $repo" -Path $repo -Evidence 'git rev-parse HEAD failed' -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'Broken git directory cannot be inspected normally' -ActionOnApproval "Inspect $repo\.git" -Classification 'needs-judgment'))
            continue
        }
        $dirtyLines = @(& git -C $repo status --porcelain --untracked-files=all --ignore-submodules=none 2>$null)
        $dirtyCount = $dirtyLines.Count

        $branchLines = @(& git -C $repo branch --format='%(refname:short)|%(upstream:track)|%(committerdate:iso8601)' 2>$null)
        $goneBranches = [System.Collections.Generic.List[string]]::new()
        foreach ($bl in $branchLines) {
            $parts = $bl -split '\|', 3
            if ($parts.Count -ge 2 -and $parts[1] -match '\[gone\]') {
                $goneBranches.Add($parts[0])
            }
        }
        $goneBranchTotal += $goneBranches.Count
        if ($goneBranches.Count -gt 0) {
            $findings.Add((New-Finding -Section 'repos' -Kind 'repo_gone_branches' -What "$($goneBranches.Count) [gone] branch(es) in $(Split-Path -Leaf $repo)" -Path $repo -Evidence "Branches with deleted upstream: $($goneBranches -join ', ')" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Verify whether [gone] branches were squash-merged before deleting' -ActionOnApproval "git -C '$repo' branch -d $($goneBranches -join ' ')" -Classification 'needs-judgment'))
        }

        if ($branch -eq 'master') {
            $masterRepoCount++
        }

        # Check registered worktrees and prunable entries
        $wtPorcelain = @(& git -C $repo worktree list --porcelain 2>$null)
        $prunableCount = 0
        foreach ($line in $wtPorcelain) {
            if ($line -match '^prunable ') {
                $prunableCount++
            }
        }
        if ($prunableCount -gt 0) {
            $staleWorktreeCount += $prunableCount
            $findings.Add((New-Finding -Section 'repos' -Kind 'worktree_prunable' -What "$prunableCount prunable worktree registration(s) in $(Split-Path -Leaf $repo)" -Path $repo -Evidence "git worktree list --porcelain reported $prunableCount prunable entry/entries" -Recommendation 'delete' -Confidence 'high' -Rationale 'Worktree directory is already gone on disk; prune removes stale .git/worktrees metadata' -ActionOnApproval "git -C '$repo' worktree prune" -Classification 'safe-mechanical'))
        }

        $repoSummaries.Add([PSCustomObject]@{
            path           = $repo
            branch         = "$branch"
            dirty_files    = $dirtyCount
            local_branches = $branchLines.Count
            gone_branches  = $goneBranches.Count
            prunable_wts   = $prunableCount
        })
    }

    # Sibling *-worktrees directories
    foreach ($worktreeParent in $worktreeParents) {
        $wtParent = $worktreeParent.Parent
        $children = @(Get-ChildItem -LiteralPath $wtParent.FullName -Force -ErrorAction SilentlyContinue)
        if ($children.Count -eq 0) {
            $staleWorktreeCount++
            $findings.Add((New-Finding -Section 'repos' -Kind 'worktree_empty_parent' -What "Empty worktree parent directory $($wtParent.Name)" -Path $wtParent.FullName -Evidence "$($wtParent.FullName) contains 0 entries" -Recommendation 'delete' -Confidence 'high' -Rationale 'Empty *-worktrees container directory left after worktree removal' -ActionOnApproval "Remove-Item -LiteralPath '$($wtParent.FullName)' -Force" -Classification 'safe-mechanical' -Precondition 'dir_empty'))
            continue
        }
        $parentRepoName = $wtParent.Name -replace '-worktrees$', ''
        $parentRepoPath = Join-Path $worktreeParent.RootPath $parentRepoName
        foreach ($wtDir in @($children | Where-Object { $_.PSIsContainer })) {
            $wtPath = $wtDir.FullName
            if ($wtPath -eq $PSScriptRoot -or $PSScriptRoot.StartsWith($wtPath, [System.StringComparison]::OrdinalIgnoreCase)) {
                # Skip the active checkout running this script
                continue
            }
            $previousOutputEncoding = [Console]::OutputEncoding
            try {
                [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
                $wtBranch = (& git -C $wtPath rev-parse --abbrev-ref HEAD 2>$null)
                $wtBranchRef = "$(& git -C $wtPath symbolic-ref -q HEAD 2>$null)".Trim()
                $wtTip = (& git -C $wtPath rev-parse HEAD 2>$null)
                $wtMergeHead = "$(& git -C $wtPath rev-parse --verify refs/remotes/origin/main 2>$null)".Trim()
            } finally {
                [Console]::OutputEncoding = $previousOutputEncoding
            }
            $wtDirty = @(& git -C $wtPath status --porcelain --untracked-files=all --ignore-submodules=none 2>$null).Count
            $wtLocked = Test-WorktreeLocked -WorktreePath $wtPath
            $isAncestor = $false
            if ($wtTip) {
                (& git -C $wtPath merge-base --is-ancestor HEAD origin/main 2>$null)
                if ($LASTEXITCODE -eq 0) { $isAncestor = $true }
            }
            $isSquashMerged = $false
            $forgeLookupBlocked = $false
            $forgeLookupRequested = -not [string]::IsNullOrWhiteSpace($ForgeToken)
            if ($forgeLookupRequested -and -not $isAncestor -and -not $wtLocked -and $wtDirty -eq 0) {
                try {
                    if (-not $wtTip -or -not (Test-Path -LiteralPath $parentRepoPath)) {
                        throw 'Worktree tip or parent repository is unavailable'
                    }
                    $isSquashMerged = Test-SquashMergedTip -RepoPath $parentRepoPath -TipSha "$wtTip" -ForgeToken $ForgeToken -TrustedForgeBaseUrl $TrustedForgeBaseUrl
                } catch {
                    $forgeLookupBlocked = $true
                    $blocked.Add("Could not verify squash merge for ${wtPath}: $($_.Exception.Message)")
                }
            }

            $statusClass = if ($wtLocked) {
                'locked'
            } elseif ($wtDirty -gt 0) {
                'unmerged-WIP'
            } elseif ($isAncestor -or $isSquashMerged) {
                'merged-safe-to-remove'
            } elseif ($forgeLookupBlocked) {
                'blocked'
            } elseif (-not $forgeLookupRequested) {
                'unknown'
            } else {
                'unmerged-WIP'
            }

            $worktreeSummaries.Add([PSCustomObject]@{
                path           = $wtPath
                parent_repo    = $parentRepoPath
                branch         = "$wtBranch"
                dirty_files    = $wtDirty
                classification = $statusClass
            })

            if ($statusClass -eq 'merged-safe-to-remove') {
                $staleWorktreeCount++
                $findings.Add((New-Finding -Section 'repos' -Kind 'worktree_merged_clean' -What "Merged clean worktree $($wtDir.Name) ($wtBranch)" -Path $wtPath -Evidence "Clean working tree; branch tip $wtTip is merged into origin/main" -Recommendation 'delete' -Confidence 'high' -Rationale "Worktree is clean and its commits have landed on origin/main; single --force keeps Git's lock check if the worktree is locked after this audit" -ActionOnApproval "git -C '$parentRepoPath' worktree remove --force '$wtPath'" -Classification 'safe-mechanical' -Precondition 'worktree_clean' -TipSha "$wtTip" -AuditedHead "$wtTip" -AuditedBranch "$wtBranchRef" -MergeRef 'refs/remotes/origin/main' -MergeHead "$wtMergeHead" -MergeProof $(if ($isSquashMerged) { 'squash_merged' } else { 'ancestor' })))
            } else {
                $staleWorktreeCount++
                $findings.Add((New-Finding -Section 'repos' -Kind 'worktree_needs_review' -What "Worktree $($wtDir.Name) ($wtBranch, status: $statusClass, dirty: $wtDirty)" -Path $wtPath -Evidence "Parent: $parentRepoPath, branch: $wtBranch, dirty files: $wtDirty, classification: $statusClass" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Worktree has uncommitted changes or non-ancestor commits requiring diff review or -ForgeToken squash-merge verification' -ActionOnApproval "git -C '$wtPath' status -sb; git -C '$wtPath' diff origin/main..HEAD --stat" -Classification 'needs-judgment'))
            }
        }
    }

    # Check stray git worktrees/clones in Temp (one level deep)
    $tempRoot = Join-Path $LocalAppData 'Temp'
    $tempGitDirs = [System.Collections.Generic.List[string]]::new()
    $tempScanIncomplete = $false
    if (Test-Path -LiteralPath $tempRoot) {
        foreach ($td in @(Get-ChildItem -LiteralPath $tempRoot -Directory -ErrorAction SilentlyContinue)) {
            $probeError = $null
            $hasGitEntry = Test-Path -LiteralPath (Join-Path $td.FullName '.git') -ErrorAction SilentlyContinue -ErrorVariable probeError
            if ($probeError) {
                $tempScanIncomplete = $true
                $blocked.Add("Could not inspect $($td.FullName): $($probeError[0].Exception.Message)")
            }
            if ($hasGitEntry) {
                $tempGitDirs.Add($td.FullName)
            }
        }
        if ($tempGitDirs.Count -gt 0) {
            $staleWorktreeCount += $tempGitDirs.Count
            $findings.Add((New-Finding -Section 'repos' -Kind 'temp_stray_git_dirs' -What "$($tempGitDirs.Count) stray git checkout(s)/worktree(s) in %TEMP%" -Path $tempRoot -Evidence "Found .git in $($tempGitDirs.Count) top-level %TEMP% directories" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Temporary git clones/worktrees in %TEMP% outlive test runs' -ActionOnApproval "Inspect and remove stray git directories under $tempRoot" -Classification 'needs-judgment'))
        }
    }

    if ($staleWorktreeCount -eq 0 -and -not $tempScanIncomplete -and -not $repoScanIncomplete) {
        $clean.Add("No stale worktrees found across $($repoSummaries.Count) repositories")
    }

    $raw = [ordered]@{
        repo_count           = $repoSummaries.Count
        master_repo_count    = $masterRepoCount
        gone_branch_total    = $goneBranchTotal
        stale_worktree_count = $staleWorktreeCount
        temp_git_dir_count   = $tempGitDirs.Count
        repos                = $repoSummaries
        worktrees            = $worktreeSummaries
    }
    return [PSCustomObject]@{
        findings = $findings
        clean    = $clean
        blocked  = $blocked
        raw      = $raw
    }
}
