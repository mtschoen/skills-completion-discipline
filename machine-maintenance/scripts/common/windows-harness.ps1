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
    $hookSettingsFailed = $false

    if (Test-Path -LiteralPath $claudeSettingsPath) {
        try {
            $settingsObj = Get-Content -LiteralPath $claudeSettingsPath -Raw -Encoding utf8 | ConvertFrom-Json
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
        } catch {
            $hookSettingsFailed = $true
            $blocked.Add("Failed to parse ${claudeSettingsPath}: $($_.Exception.Message)")
        }
    }

    if ($missingHookPaths.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_hook_missing_script' -What "$($missingHookPaths.Count) Claude Code hook command(s) point to missing files" -Path $claudeSettingsPath -Evidence ($missingHookPaths -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'Broken hook paths cause tool or worktree operations to fail' -ActionOnApproval "Fix or remove broken hook entries in $claudeSettingsPath" -Classification 'needs-judgment'))
    } elseif (-not $hookSettingsFailed) {
        $clean.Add('All referenced script/executable paths in ~/.claude/settings.json hooks exist')
    }

    if ($hooksWithoutTimeout.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_hook_no_timeout' -What "$($hooksWithoutTimeout.Count) Claude Code hook(s) have no timeout configured" -Path $claudeSettingsPath -Evidence "Missing timeout on $($hooksWithoutTimeout.Count) hook(s)" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Hooks running on every tool call without a timeout can stall sessions indefinitely if a helper hangs' -ActionOnApproval "Add explicit timeout (e.g. 10) to hook entries in $claudeSettingsPath" -Classification 'needs-judgment'))
    } elseif (-not $hookSettingsFailed) {
        $clean.Add('All Claude Code hooks in ~/.claude/settings.json specify a timeout')
    }

    # 2. MCP servers and stale project keys in ~/.claude.json
    $claudeJsonPath = Join-Path $HomeDir '.claude.json'
    $staleProjectKeys = [System.Collections.Generic.List[string]]::new()
    $unresolvedMcp = [System.Collections.Generic.List[string]]::new()
    $claudeJsonFailed = $false
    $mcpInspectionFailed = $false
    $projectInspectionFailed = $false
    if (Test-Path -LiteralPath $claudeJsonPath) {
        try {
            $cj = Get-Content -LiteralPath $claudeJsonPath -Raw -Encoding utf8 | ConvertFrom-Json
        } catch {
            $claudeJsonFailed = $true
            $blocked.Add("Failed to parse ${claudeJsonPath}: $($_.Exception.Message)")
        }

        try {
            if (-not $claudeJsonFailed -and $cj.PSObject.Properties['mcpServers'] -and $cj.mcpServers) {
                foreach ($mp in $cj.mcpServers.PSObject.Properties) {
                    if (-not $mp.Value.PSObject.Properties['command']) { continue }
                    $srvCmd = [string]$mp.Value.command
                    if (-not [string]::IsNullOrWhiteSpace($srvCmd)) {
                        $resolved = Get-Command -Name $srvCmd -ErrorAction SilentlyContinue
                        if (-not $resolved -and -not (Test-Path -LiteralPath $srvCmd)) {
                            $unresolvedMcp.Add("$($mp.Name): $srvCmd")
                        }
                    }
                }
            }
        } catch {
            $mcpInspectionFailed = $true
            $blocked.Add("MCP command inspection failed in ${claudeJsonPath}: $($_.Exception.Message)")
        }

        try {
            if (-not $claudeJsonFailed -and $cj.PSObject.Properties['projects'] -and $cj.projects) {
                foreach ($projProp in $cj.projects.PSObject.Properties) {
                    $projPath = $projProp.Name
                    if (-not (Test-Path -LiteralPath $projPath)) {
                        $staleProjectKeys.Add($projPath)
                    }
                }
            }
        } catch {
            $projectInspectionFailed = $true
            $blocked.Add("Project key inspection failed in ${claudeJsonPath}: $($_.Exception.Message)")
        }
    }

    if ($unresolvedMcp.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'mcp_command_unresolved' -What "$($unresolvedMcp.Count) MCP server command(s) in ~/.claude.json do not resolve" -Path $claudeJsonPath -Evidence ($unresolvedMcp -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'Unresolvable MCP commands fail on every session launch' -ActionOnApproval "Fix MCP server command paths in $claudeJsonPath" -Classification 'needs-judgment'))
    } elseif (-not ($claudeJsonFailed -or $mcpInspectionFailed)) {
        $clean.Add('All top-level MCP server commands in ~/.claude.json resolve')
    }

    if ($staleProjectKeys.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'claude_json_stale_projects' -What "$($staleProjectKeys.Count) stale project key(s) in ~/.claude.json point to deleted directories" -Path $claudeJsonPath -Evidence ($staleProjectKeys -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Deleted worktree and project keys bloat ~/.claude.json' -ActionOnApproval "Back up $claudeJsonPath and remove deleted keys from .projects" -Classification 'needs-judgment'))
    } elseif (-not ($claudeJsonFailed -or $projectInspectionFailed)) {
        $clean.Add('No stale project keys in ~/.claude.json')
    }

    # 3. Plugin cache versions not in registry
    $pluginsDir = Join-Path $HomeDir '.claude\plugins'
    $installedPluginsPath = Join-Path $pluginsDir 'installed_plugins.json'
    $pluginCacheDir = Join-Path $pluginsDir 'cache'
    $stalePluginCachePaths = [System.Collections.Generic.List[string]]::new()
    $pluginInstallPaths = [System.Collections.Generic.List[string]]::new()
    $pluginCacheUnverified = $false
    $normalizePluginPath = {
        param([Parameter(Mandatory)][string]$RawPath)
        $fullPath = [System.IO.Path]::GetFullPath($RawPath)
        $pathRoot = [System.IO.Path]::GetPathRoot($fullPath)
        if ($null -ne $pathRoot -and $fullPath.Length -gt $pathRoot.Length) {
            $fullPath = $fullPath.TrimEnd([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
        }
        return $fullPath
    }
    if (Test-Path -LiteralPath $installedPluginsPath) {
        try {
            $registry = Get-Content -LiteralPath $installedPluginsPath -Raw -Encoding utf8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            if ($registry -isnot [PSCustomObject] -or -not $registry.PSObject.Properties['plugins'] -or $registry.plugins -isnot [PSCustomObject]) {
                throw 'unrecognized installed_plugins.json schema'
            }
            foreach ($plugin in $registry.plugins.PSObject.Properties) {
                foreach ($installation in @($plugin.Value)) {
                    $installPath = if ($installation.PSObject.Properties['installPath']) { [string]$installation.installPath } else { '' }
                    if ([string]::IsNullOrWhiteSpace($installPath)) {
                        throw "registry entry '$($plugin.Name)' carries no installPath"
                    }
                    $pluginInstallPaths.Add((& $normalizePluginPath $installPath))
                }
            }
        } catch {
            # Without a verified registry an unreferenced clone cannot be told
            # from a live plugin checkout, so the check reports blocked.
            $pluginCacheUnverified = $true
            $blocked.Add("Plugin registry could not be verified: $($_.Exception.Message)")
        }
    } elseif (Test-Path -LiteralPath $pluginCacheDir) {
        $pluginCacheUnverified = $true
        $blocked.Add("Plugin registry could not be verified: $installedPluginsPath is missing while $pluginCacheDir holds cache clones")
    }
    if (-not $pluginCacheUnverified -and (Test-Path -LiteralPath $pluginCacheDir)) {
        $pluginClones = @()
        try {
            $pluginClones = @(Get-ChildItem -LiteralPath $pluginCacheDir -Directory -Force -ErrorAction Stop | Where-Object { $_.Name -like 'temp_git_*' })
        } catch {
            $pluginCacheUnverified = $true
            $blocked.Add("Plugin cache could not be enumerated: $($_.Exception.Message)")
        }
        foreach ($child in $pluginClones) {
            $clonePath = & $normalizePluginPath $child.FullName
            $referenced = @($pluginInstallPaths | Where-Object { [System.StringComparer]::OrdinalIgnoreCase.Equals($_, $clonePath) })
            if ($referenced.Count) { continue }
            $measurement = Measure-TreeFast -LiteralPath $child.FullName -TimeoutSeconds 2
            $stalePluginCachePaths.Add($child.FullName)
            $findings.Add((New-Finding -Section 'harness' -Kind 'plugin_cache_stale' -What "Leftover plugin cache temp directory $(Split-Path -Leaf $child.FullName)" -Path $child.FullName -Evidence "$($child.FullName): $(Format-Bytes $measurement.bytes)" -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'This temp_git_* clone under ~/.claude/plugins/cache is not referenced by installed_plugins.json, but inactivity and disposability are not established' -ActionOnApproval "Inspect clone work and active installation users before selecting disposable files in $($child.FullName)" -Classification 'needs-judgment' -ReclaimBytes $measurement.bytes -Precondition 'none'))
        }
    }

    # 4. Retired model IDs (gpt-5.6, terra, or any -fast variant)
    $retiredModelHits = [System.Collections.Generic.List[string]]::new()
    $modelConfigReadFailed = $false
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
        } catch {
            $modelConfigReadFailed = $true
            $blocked.Add("Failed to read ${cf}: $($_.Exception.Message)")
        }
    }
    if ($retiredModelHits.Count -gt 0) {
        $findings.Add((New-Finding -Section 'harness' -Kind 'harness_retired_model_ids' -What "$($retiredModelHits.Count) harness config file(s) reference retired or -fast model IDs" -Path '' -Evidence ($retiredModelHits -join '; ') -Recommendation 'needs_human_judgment' -Confidence 'high' -Rationale 'gpt-5.6, terra, and -fast model variants are retired by policy; replace with current model tier pins' -ActionOnApproval 'Update model pins in harness configs (use onboard apply model-policy for opencode when idle)' -Classification 'needs-judgment'))
    } elseif (-not $modelConfigReadFailed) {
        $clean.Add('No retired model IDs (gpt-5.6, terra, -fast) found in harness configs')
    }

    # 5. npm outdated -g --json
    $npmOutdated = $null
    $npmOutdatedError = $null
    $npmRes = Invoke-CommandWithTimeout -FilePath 'npm' -ArgumentList @('outdated', '-g', '--json') -TimeoutSeconds 15
    if ($npmRes.timed_out) {
        $npmOutdatedError = "timed out: $($npmRes.error)"
    } elseif ($npmRes.error) {
        $npmOutdatedError = [string]$npmRes.error
    } elseif ($npmRes.exit_code -notin @(0, 1)) {
        $npmOutdatedError = "exit $($npmRes.exit_code): $($npmRes.stderr)"
    } elseif ([string]::IsNullOrWhiteSpace($npmRes.stdout)) {
        $npmOutdatedError = 'empty JSON response'
    } else {
        try {
            $parsedNpm = $npmRes.stdout | ConvertFrom-Json -ErrorAction Stop
            if ($parsedNpm -isnot [PSCustomObject] -or $parsedNpm.PSObject.Properties['error']) {
                $npmOutdatedError = 'response is not an npm package map'
            } else {
                $packageProperties = @($parsedNpm.PSObject.Properties)
                $validPackageMap = $true
                foreach ($p in $packageProperties) {
                    if ($p.Value -isnot [PSCustomObject] -or
                        -not $p.Value.PSObject.Properties['current'] -or
                        -not $p.Value.PSObject.Properties['wanted'] -or
                        -not $p.Value.PSObject.Properties['latest']) {
                        $validPackageMap = $false
                        break
                    }
                }
                if (-not $validPackageMap) {
                    $npmOutdatedError = 'response contains an invalid package entry'
                } elseif ($npmRes.exit_code -eq 0 -and $packageProperties.Count -ne 0) {
                    $npmOutdatedError = 'exit 0 with a nonempty package map'
                } elseif ($npmRes.exit_code -eq 1 -and $packageProperties.Count -eq 0) {
                    $npmOutdatedError = 'exit 1 with an empty package map'
                } else {
                    $npmOutdated = [ordered]@{}
                    foreach ($p in $packageProperties) {
                        $npmOutdated[$p.Name] = [ordered]@{
                            current = $p.Value.current
                            wanted  = $p.Value.wanted
                            latest  = $p.Value.latest
                        }
                    }
                }
            }
        } catch {
            $npmOutdatedError = "unrecognized JSON: $($_.Exception.Message)"
            $npmOutdated = $null
        }
    }
    if ($npmOutdatedError) {
        $blocked.Add("npm outdated -g --json could not be evaluated: $npmOutdatedError")
    } elseif ($null -eq $npmOutdated) {
        $blocked.Add('npm outdated -g --json could not be evaluated: unrecognized result')
    } elseif ($npmOutdated.Count -gt 0) {
        $pkgList = ($npmOutdated.Keys | ForEach-Object { "$_ ($($npmOutdated[$_].current) -> $($npmOutdated[$_].latest))" }) -join ', '
        $findings.Add((New-Finding -Section 'harness' -Kind 'npm_global_outdated' -What "$($npmOutdated.Count) global npm package(s) have newer versions" -Path '' -Evidence $pkgList -Recommendation 'needs_human_judgment' -Confidence 'medium' -Rationale 'Global CLI tools have updates available' -ActionOnApproval 'Review and update global npm packages with npm install -g <pkg>@latest when idle' -Classification 'needs-judgment'))
    } else {
        $clean.Add('npm reported no outdated global packages')
    }

    $raw = [ordered]@{
        missing_hook_paths    = if ($hookSettingsFailed) { $null } else { ,$missingHookPaths }
        hooks_without_timeout = if ($hookSettingsFailed) { $null } else { ,$hooksWithoutTimeout }
        unresolved_mcp        = if ($claudeJsonFailed -or $mcpInspectionFailed) { $null } else { ,$unresolvedMcp }
        stale_project_keys    = if ($claudeJsonFailed -or $projectInspectionFailed) { $null } else { ,$staleProjectKeys }
        stale_plugin_cache    = if ($pluginCacheUnverified) { $null } else { ,$stalePluginCachePaths }
        retired_model_hits    = if ($modelConfigReadFailed) { $null } else { ,$retiredModelHits }
        npm_global_outdated   = $npmOutdated
    }
    return [PSCustomObject]@{
        findings = $findings
        clean    = $clean
        blocked  = $blocked
        raw      = $raw
    }
}
