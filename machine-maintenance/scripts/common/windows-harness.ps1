# Windows AI coding-agent harness configuration audit section.
Set-StrictMode -Version Latest

function Invoke-HarnessAudit {
    param(
        [Parameter(Mandatory)][string]$HomeDir
    )
    $findings = [System.Collections.Generic.List[object]]::new()
    $clean = [System.Collections.Generic.List[string]]::new()
    $blocked = [System.Collections.Generic.List[string]]::new()

    # 1. Claude Code settings and hooks
    $claudeSettingsPath = Join-Path $HomeDir '.claude\settings.json'
    $missingHookPaths = [System.Collections.Generic.List[string]]::new()
    $hooksWithoutTimeout = [System.Collections.Generic.List[string]]::new()
    $hooksVerified = $false

    if (Test-Path -LiteralPath $claudeSettingsPath) {
        try {
            $settingsObj = Get-Content -LiteralPath $claudeSettingsPath -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            if ($settingsObj.PSObject.Properties['hooks'] -and $settingsObj.hooks) {
                foreach ($eventProp in $settingsObj.hooks.PSObject.Properties) {
                    foreach ($matcherGroup in @($eventProp.Value)) {
                        foreach ($h in @($matcherGroup.hooks)) {
                            $cmdStr = [string]$h.command
                            $hasTimeout = ($h.PSObject.Properties['timeout'] -and $null -ne $h.timeout -and [int]$h.timeout -gt 0)
                            if (-not $hasTimeout) {
                                $hooksWithoutTimeout.Add("$($eventProp.Name): $cmdStr")
                            }
                            if ($cmdStr -match '([A-Za-z]:\\[^\s"'']+|\$HOME[/\\][^\s"'']+|~[/\\][^\s"'']+)') {
                                $candidate = $Matches[1] -replace '^(\$HOME|~)', $HomeDir
                                $candidate = $candidate.Replace('/', '\')
                                if ($candidate -match '\.(sh|ps1|py|exe|cmd|bat)$' -and -not (Test-Path -LiteralPath $candidate)) {
                                    $missingHookPaths.Add("$($eventProp.Name): $candidate")
                                }
                            }
                        }
                    }
                }
            }
            $hooksVerified = $true
        } catch {
            $blocked.Add("Failed to parse ${claudeSettingsPath}: $($_.Exception.Message)")
        }
    }

    if ($missingHookPaths.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_hook_missing_script' -What "$($missingHookPaths.Count) Claude Code hook command(s) point to missing files" -Path $claudeSettingsPath -Evidence ($missingHookPaths -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'Broken hook paths cause tool or worktree operations to fail' -ActionOnApproval "Fix or remove broken hook entries in $claudeSettingsPath" -Classification 'needs-judgment'))
    } elseif ($hooksVerified) {
        $clean.Add('All referenced script/executable paths in ~/.claude/settings.json hooks exist')
    }

    if ($hooksWithoutTimeout.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_hook_no_timeout' -What "$($hooksWithoutTimeout.Count) Claude Code hook(s) have no timeout configured" -Path $claudeSettingsPath -Evidence "Missing timeout on $($hooksWithoutTimeout.Count) hook(s)" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Hooks running on every tool call without a timeout can stall sessions indefinitely if a helper hangs' -ActionOnApproval "Add explicit timeout (e.g. 10) to hook entries in $claudeSettingsPath" -Classification 'needs-judgment'))
    } elseif ($hooksVerified) {
        $clean.Add('All Claude Code hooks in ~/.claude/settings.json specify a timeout')
    }

    # 2. MCP servers and stale project keys in ~/.claude.json
    $claudeJsonPath = Join-Path $HomeDir '.claude.json'
    $staleProjectKeys = [System.Collections.Generic.List[string]]::new()
    $unresolvedMcp = [System.Collections.Generic.List[string]]::new()
    $mcpVerified = $false
    if (Test-Path -LiteralPath $claudeJsonPath) {
        try {
            $cj = Get-Content -LiteralPath $claudeJsonPath -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            if ($cj.PSObject.Properties['mcpServers'] -and $cj.mcpServers) {
                foreach ($mp in $cj.mcpServers.PSObject.Properties) {
                    $srvCmd = [string]$mp.Value.command
                    if (-not [string]::IsNullOrWhiteSpace($srvCmd)) {
                        $resolved = Get-Command -Name $srvCmd -ErrorAction SilentlyContinue
                        if (-not $resolved -and -not (Test-Path -LiteralPath $srvCmd)) {
                            $unresolvedMcp.Add("$($mp.Name): $srvCmd")
                        }
                    }
                }
            }
            if ($cj.PSObject.Properties['projects'] -and $cj.projects) {
                foreach ($projProp in $cj.projects.PSObject.Properties) {
                    $projPath = $projProp.Name
                    if (-not (Test-Path -LiteralPath $projPath)) {
                        $staleProjectKeys.Add($projPath)
                    }
                }
            }
            $mcpVerified = $true
        } catch {
            $blocked.Add("Failed to parse ${claudeJsonPath}: $($_.Exception.Message)")
        }
    }

    if ($unresolvedMcp.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'mcp_command_unresolved' -What "$($unresolvedMcp.Count) MCP server command(s) in ~/.claude.json do not resolve" -Path $claudeJsonPath -Evidence ($unresolvedMcp -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'Unresolvable MCP commands fail on every session launch' -ActionOnApproval "Fix MCP server command paths in $claudeJsonPath" -Classification 'needs-judgment'))
    } elseif ($mcpVerified) {
        $clean.Add('All top-level MCP server commands in ~/.claude.json resolve')
    }

    if ($staleProjectKeys.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_json_stale_projects' -What "$($staleProjectKeys.Count) stale project key(s) in ~/.claude.json point to deleted directories" -Path $claudeJsonPath -Evidence ($staleProjectKeys -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Deleted worktree and project keys bloat ~/.claude.json' -ActionOnApproval "Back up $claudeJsonPath and remove deleted keys from .projects" -Classification 'needs-judgment'))
    } elseif ($mcpVerified) {
        $clean.Add('No stale project keys in ~/.claude.json')
    }

    # 3. Plugin cache versions not in registry
    $pluginsDir = Join-Path $HomeDir '.claude\plugins'
    $installedPluginsPath = Join-Path $pluginsDir 'installed_plugins.json'
    $pluginCacheDir = Join-Path $pluginsDir 'cache'
    $stalePluginCachePaths = [System.Collections.Generic.List[string]]::new()
    $pluginInstallPaths = [System.Collections.Generic.List[string]]::new()
    $pluginRegistryVerified = $false
    if (Test-Path -LiteralPath $installedPluginsPath) {
        try {
            $registry = Get-Content -LiteralPath $installedPluginsPath -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            if (-not $registry -or -not $registry.PSObject.Properties['plugins'] -or $registry.plugins -isnot [PSCustomObject]) {
                throw 'Unrecognized installed_plugins registry schema'
            }
            foreach ($plugin in $registry.plugins.PSObject.Properties) {
                foreach ($installation in @($plugin.Value)) {
                    if (-not $installation.PSObject.Properties['installPath'] -or [string]::IsNullOrWhiteSpace($installation.installPath)) {
                        throw 'Plugin registry entry lacks installPath'
                    }
                    $pluginInstallPaths.Add([IO.Path]::GetFullPath($installation.installPath).Replace('\', '/').TrimEnd('/'))
                }
            }
            $pluginRegistryVerified = $true
        } catch {
            $blocked.Add("Plugin registry could not be verified: $($_.Exception.Message)")
        }
    } elseif (Test-Path -LiteralPath $pluginCacheDir) {
        $blocked.Add('Plugin registry is missing; cache clone references cannot be verified')
    }
    if (Test-Path -LiteralPath $pluginCacheDir) {
        $pluginClones = @()
        try {
            $pluginClones = @(Get-ChildItem -LiteralPath $pluginCacheDir -Directory -Force -ErrorAction Stop | Where-Object { $_.Name -like 'temp_git_*' })
        } catch {
            $blocked.Add("Plugin cache enumeration failed: $($_.Exception.Message)")
        }
        foreach ($child in $pluginClones) {
            $clonePath = [IO.Path]::GetFullPath($child.FullName).Replace('\', '/').TrimEnd('/')
            $referenced = @($pluginInstallPaths | Where-Object {
                $_.Equals($clonePath, [StringComparison]::OrdinalIgnoreCase) -or
                $_.StartsWith("$clonePath/", [StringComparison]::OrdinalIgnoreCase) -or
                $clonePath.StartsWith("$_/", [StringComparison]::OrdinalIgnoreCase)
            }).Count -gt 0
            if ($referenced) { continue }
            $measurement = Measure-TreeFast -LiteralPath $child.FullName -TimeoutSeconds 2
            $stalePluginCachePaths.Add($child.FullName)
            $registryEvidence = if ($pluginRegistryVerified) { 'Not referenced by installed_plugins registry' } else { 'Registry references are unverified' }
            $findings.Add((New-Finding -Section 'harness' -Kind 'plugin_cache_stale' -What "Plugin cache temp clone $(Split-Path -Leaf $child.FullName)" -Path $child.FullName -Evidence "$registryEvidence; $($child.FullName): $(Format-Bytes $measurement.bytes)" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'An unreferenced temp clone may still contain active installation or uncommitted work; inactivity and disposability are not established' -ActionOnApproval "Inspect clone work and active installation users before selecting disposable files in $($child.FullName)" -Classification 'needs-judgment' -ReclaimBytes $measurement.bytes -Precondition 'process_stopped:claude,git'))
        }
    }

    # 4. Retired model IDs (gpt-5.6, terra, or any -fast variant)
    $retiredModelHits = [System.Collections.Generic.List[string]]::new()
    $configFiles = @(
        (Join-Path $HomeDir '.config\opencode\opencode.json'),
        (Join-Path $HomeDir '.qwen\settings.json'),
        (Join-Path $HomeDir '.codex\config.toml'),
        (Join-Path $HomeDir '.pr-crew\config.toml')
    )
    foreach ($cf in $configFiles) {
        if (-not (Test-Path -LiteralPath $cf)) { continue }
        try {
            $text = Get-Content -LiteralPath $cf -Raw -Encoding utf8 -ErrorAction Stop
            if ($text -match '(?i)(gpt-5\.6|terra|[a-z0-9.]+-fast\b)') {
                $retiredModelHits.Add("${cf}: matches '$($Matches[1])'")
            }
        } catch {}
    }
    if ($retiredModelHits.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'harness_retired_model_ids' -What "$($retiredModelHits.Count) harness config file(s) reference retired or -fast model IDs" -Path '' -Evidence ($retiredModelHits -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'gpt-5.6, terra, and -fast model variants are retired by policy; replace with current model tier pins' -ActionOnApproval 'Update model pins in harness configs (use onboard apply model-policy for opencode when idle)' -Classification 'needs-judgment'))
    } else {
        $clean.Add('No retired model IDs (gpt-5.6, terra, -fast) found in harness configs')
    }

    # 5. npm outdated -g --json
    $npmOutdated = [ordered]@{}
    $npmVerified = $false
    $npmRes = Invoke-CommandWithTimeout -FilePath 'npm' -ArgumentList @('outdated', '-g', '--json') -TimeoutSeconds 15
    try {
        if ($npmRes.timed_out -or $npmRes.error -or $npmRes.exit_code -notin @(0, 1) -or [string]::IsNullOrWhiteSpace($npmRes.stdout)) {
            throw "npm command failed (exit=$($npmRes.exit_code), timeout=$($npmRes.timed_out)): $($npmRes.error) $($npmRes.stderr)"
        }
        $parsedNpm = $npmRes.stdout | ConvertFrom-Json -ErrorAction Stop
        if ($parsedNpm -isnot [PSCustomObject] -or $parsedNpm.PSObject.Properties['error']) {
            throw 'npm returned an error or unrecognized JSON object'
        }
        foreach ($p in $parsedNpm.PSObject.Properties) {
            if (-not $p.Value.PSObject.Properties['current'] -or -not $p.Value.PSObject.Properties['wanted'] -or -not $p.Value.PSObject.Properties['latest']) {
                throw "Invalid npm outdated record for $($p.Name)"
            }
            $npmOutdated[$p.Name] = [ordered]@{
                current = $p.Value.current
                wanted  = $p.Value.wanted
                latest  = $p.Value.latest
            }
        }
        if ($npmRes.exit_code -eq 1 -and $npmOutdated.Count -eq 0) { throw 'npm exited 1 without outdated records' }
        $npmVerified = $true
    } catch {
        $npmOutdated.Clear()
        $blocked.Add("Global npm package audit blocked: $($_.Exception.Message)")
    }
    if ($npmOutdated.Count -gt 0) {
        $pkgList = ($npmOutdated.Keys | ForEach-Object { "$_ ($($npmOutdated[$_].current) -> $($npmOutdated[$_].latest))" }) -join ', '
        $findings.Add((New-Finding -Section 'harness' -Kind 'npm_global_outdated' -What "$($npmOutdated.Count) global npm package(s) have newer versions" -Path '' -Evidence $pkgList -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Global CLI tools have updates available' -ActionOnApproval 'Review and update global npm packages with npm install -g <pkg>@latest when idle' -Classification 'needs-judgment'))
    } elseif ($npmVerified) {
        $clean.Add('Global npm packages are up to date')
    }

    $raw = [ordered]@{
        missing_hook_paths    = $missingHookPaths
        hooks_without_timeout = $hooksWithoutTimeout
        unresolved_mcp        = $unresolvedMcp
        stale_project_keys    = $staleProjectKeys
        stale_plugin_cache    = $stalePluginCachePaths
        retired_model_hits    = $retiredModelHits
        npm_global_outdated   = $npmOutdated
    }
    return [PSCustomObject]@{
        findings = $findings
        clean    = $clean
        blocked  = $blocked
        raw      = $raw
    }
}
