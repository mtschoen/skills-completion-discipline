# Machine-maintenance Python consolidation design

Date: 2026-12-16. Status: approved by the owner on 2026-12-16; all seven
recommended defaults recorded in section 8 are in force.
Tracking issue: [issue 145](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/issues/145).
Owner ruling of 2026-12-16 on [issue 104](https://gitea.fleet.sticktoitive.net/schoen/skills-completion-discipline/issues/104)
item 5: consolidate the Windows and Unix audit and cleanup into one
cross-platform Python implementation that respects the macOS Python 3.9 floor.
Owner rulings of 2026-12-16 on issue 145, folded into this revision: (1) every
cache path resolves tool-query first, then documented environment overrides,
then one per-OS fallback table in a single module (section 4); (2) the
Windows-only cache checks gain Linux and macOS locations.

## Problem

machine-maintenance keeps the same audit and cleanup twice: bash for Linux and
macOS (`audit.sh` 717 lines, `cleanup.sh` 436, most of it embedded Python) and
PowerShell for Windows (`audit.ps1` 176, `cleanup.ps1` 622, seven
`common/windows-*.ps1` helpers 1,672). Every safety rule was written and tested
twice: PRs 140, 142, 143 and 144 each ported one check into both languages, and
review rounds kept finding Windows-only gaps. Two copies drift.

The test layout pays the same tax. The tests that exercise the PowerShell
implementation (about 5,700 lines across ten files) are win32-gated or
pwsh-driven, so a Linux run without pwsh skips 151 cases (76 win32-gated plus
75 pwsh-driven) and passes 111. The Windows probe logic is untested where the
fleet develops it.

## Goals

1. One Python implementation of every audit check and cleanup kind, per the
   owner ruling, on stock Python 3.9 with no third-party dependency.
2. Every safety behavior on main survives, proven by the existing behavior
   tests switched over to the Python entry point, not by new claims.
3. Windows probe logic becomes testable on Linux CI through injectable OS-call
   boundaries; only a small native-Windows leg remains.
4. Finding, manifest, log, report and exit-code contracts stay compatible.
5. Failed probes keep reporting blocked entries, never clean results (the
   "Honest audit results" milestone).

## Non-goals

- New checks. Evaluators that are unimplemented today (Unix hook validation,
  MCP resolution and stale projects; macOS launch agents and listeners; Unix
  SMART and clock health) stay blocked stubs with the same messages.
- Changes to project-maintenance or other skills.
- Landing issue 104 items 6 and 7. They landed as script ports on main (item 6
  in PR 148, item 7 in PR 147); their behavior tests become acceptance tests
  for the Python version.

## 1. Inventory

Sources: `a.sh` = `audit.sh`, `c.sh` = `cleanup.sh`, `a.ps1` = `audit.ps1`,
`c.ps1` = `cleanup.ps1`, `w-disk`, `w-repos`, `w-proc`, `w-env`, `w-harness`,
`w-os`, `w-help` = the `common/windows-*.ps1` helpers.
Duplication column: `twice` = same logic written twice; `intent` = same goal,
necessarily platform-specific mechanism; `win`, `linux`, `macos` = exists on
one platform only; `gap` = checklist promises it, code reports blocked;
`win -> all` = Windows-only today, gains Linux and macOS locations per owner
ruling 2.

### Audit checks

| Check | Unix source | Windows source | How it probes | Duplication |
| --- | --- | --- | --- | --- |
| Package caches uv, pip, npm, pnpm over threshold | a.sh disk | w-disk | Unix `du -sk`; Windows capped .NET tree walk; thresholds 100/200 MB | twice |
| Toolchain caches: NuGet, Cargo, Rustup, Go, JetBrains, Unity, Yarn | none | w-disk | capped tree walk over resolver targets (section 4) | win -> all |
| GPU shader caches: NVIDIA DXCache, GLCache, D3DSCache | none | w-disk | capped tree walk over resolver targets (section 4) | win -> all (GLCache only; DXCache, D3DSCache Windows-only) |
| Sublime Text Index | none | w-disk | capped tree walk over resolver targets (section 4) | win -> all |
| Browser profile cache subdirs (Cache, Code Cache, GPUCache) | none | w-disk | per-profile subdir walk over resolver roots (section 4), one finding per exact subdir | win -> all |
| Temp breakdown: pytest-of-* dirs, opencode diagnostics | none | w-disk | top-level child walks | win |
| systemd journal size | a.sh disk | none | `journalctl --disk-usage`, strict output regex, blocked otherwise | linux |
| OS package caches: apt, dnf, pacman | a.sh disk | none | `du -sk` | linux |
| Homebrew cleanup available | a.sh disk | none | `brew cleanup -n` | macos |
| Xcode DerivedData | a.sh disk | none | `du -sk` | macos |
| Time Machine local snapshots | a.sh disk | none | `tmutil listlocalsnapshots /` | macos |
| VHDX census: WSL, Docker, Packages LocalState | none | w-disk | directory enumeration | win |
| Unity Editor installs over cap | none | w-disk | capped tree walks under the per-OS Hub/Editor root (section 4) | win -> all |
| Storage Sense temp auto-delete policy | none | w-disk | registry StoragePolicy values 01 and 04 | win |
| Downloads size and top-15 files | none | w-disk | capped tree walk, file sort | win |
| Pagefile usage | none | w-disk | CIM Win32_PageFileUsage | win |
| DISM component store (elevated) | none | w-disk | `dism.exe` bounded call, strict output match | win |
| Other fixed drives one-level census | none | w-disk | Get-Volume plus capped child walks | win |
| Repo enumeration under roots, sibling `*-worktrees` parents | a.sh repos | w-repos | one-level directory walk for `.git` | twice (Windows adds probe-error blocked entries) |
| Worktree classification: locked, dirty, merged-ancestor | a.sh repos | w-repos | `git status --porcelain`, `merge-base --is-ancestor`, admin-dir `locked` file | twice |
| Prunable worktree registrations | a.sh repos | w-repos | `git worktree list --porcelain` | twice |
| Squash-merge forge verification with trusted-origin token gate | none (evidence records only `forge_token_set=yes\|no`) | w-repos Test-SquashMergedTip | closed-PR paging, `git rev-list --stdin --count` proof, PR 144 origin gate | win |
| Gone-branch census per repo | none | w-repos | `git branch --format` upstream track field | win |
| Corrupt or unreadable `.git` | none | w-repos | `rev-parse` failure classification | win |
| Empty worktree parent directory | none | w-repos | child count zero | win |
| Stray git checkouts in %TEMP% | none | w-repos | one-level Temp walk | win |
| Orphaned processes (dead parent, agent or test workers) | a.sh processes | w-proc | Unix `ps` PPID 1 and no TTY; Windows CIM parent-PID census with command-line filter | intent |
| Failed systemd units | a.sh processes | none | `systemctl --failed`, blocked on failure | linux |
| Startup Run keys and StartupApproved state | none | w-proc | registry reads, quoted and unquoted command-path resolution (PR 98) | win |
| Scheduled tasks pointing at missing executables | none | w-proc | Get-ScheduledTask bounded call, blocked on failure (PR 109) | win |
| Wildcard TCP listeners | none (`ss` runs, output discarded) | w-proc | Get-NetTCPConnection | win |
| `.wslconfig` presence | none | w-proc | path test | win |
| Application event log errors, 7 days | none | w-proc | Get-WinEvent | win |
| MCP server instance census | none | w-proc | CIM command-line matching | win |
| macOS launch-agent and listener health | blocked stub | n/a | unimplemented | gap |
| PATH hygiene: dead, duplicate, empty, relative entries | a.sh env | w-env | Unix live `$PATH` walk; Windows registry User and Machine raw value walk | intent |
| PATH registry value kind must be REG_EXPAND_SZ | n/a | w-env | RegistryKey GetValueKind | win |
| Live versus persisted PATH diff | n/a | w-env | environment compare | win |
| DOTNET_ADD_GLOBAL_TOOLS_TO_PATH guard, User and Machine | none | w-env | persisted environment read | win |
| git global safe.directory bloat | a.sh env | w-env | `git config --global --get-all safe.directory` | twice (Windows adds corrupt-entry detection) |
| Retired model IDs in opencode, qwen, codex, pr-crew configs | a.sh harness | w-harness | regex over file text, blocked on read failure | twice |
| Claude Code hook script existence and timeout config | blocked stub | w-harness | settings.json parse | win |
| MCP command resolution and stale project keys | blocked stub | w-harness | .claude.json parse | win |
| Plugin cache temp_git_* leftovers | none | w-harness | directory walk (PR 148 added registry verification) | win |
| npm outdated global packages | none | w-harness | bounded npm call, strict JSON and exit-code contract, blocked otherwise | win |
| Pending reboot indicators | a.sh os | w-os | Unix `/var/run/reboot-required`; Windows three registry indicators | intent |
| Physical disk health | blocked stub (SMART) | w-os | Get-PhysicalDisk | win |
| Volume inventory | none | w-os | Get-Volume | win |
| Clock sync state | blocked stub | w-os | `w32tm.exe` bounded call, service fallback, blocked when unresolved | win |
| PnP problem devices | none | w-os | Get-PnpDevice with empty-result blocked path | win |
| Reliability stability index | none | w-os | CIM Win32_ReliabilityStabilityMetrics | win |
| Defender status | none | w-os | Get-MpComputerStatus | win |
| LongPathsEnabled and git fsmonitor flags | none | w-os | registry plus `git config` | win |
| Unix SMART and clock health | blocked stub | n/a | unimplemented | gap |

### Cleanup kinds

| Kind or gate | Unix source | Windows source | Behavior | Duplication |
| --- | --- | --- | --- | --- |
| Classification gate: only `safe-mechanical` executes, refusal exits 2 | c.sh | c.ps1 | identical contract | twice |
| `uv cache clean` trap: refuse, only prune permitted | c.sh | c.ps1 | identical | twice |
| Precondition `process_stopped:*`, `no_uv_lock` | c.sh | c.ps1 | full command-line matching, fail closed (PR 143); Unix `pgrep -f`, Windows CIM snapshot | intent |
| Precondition `worktree_clean` | c.sh | c.ps1 | evidence re-check before removal (PR 140): dirty, admin-dir `locked`, `*.lock`, audited HEAD, branch, merge ref and head, ancestry; Windows adds `merge_proof: squash_merged` exemption | twice |
| Precondition `dir_empty` | c.sh | c.ps1 | identical | twice |
| `cache_pip`, `cache_npm`, `cache_uv` bound tool purge | c.sh | c.ps1 | tool's own location query must resolve to the approved absolute real directory (PR 142); Windows adds reparse-point rejection on target and ancestors | twice |
| `worktree_prunable` | c.sh | c.ps1 | `git worktree prune` | twice |
| `worktree_merged_clean` removal | c.sh | c.ps1 | tip re-check, lock re-check, single `--force`, locked-tree refusal classification; Windows adds porcelain -z registration re-check after a failed removal (PR 97) | twice |
| `temp_file` single-file unlink, refuse directories | c.sh | c.ps1 | identical | twice |
| Exact-delete directory kinds | c.sh: `cache_xcode_deriveddata` | c.ps1: sublime index, NVIDIA DX and GL, D3DSCache, puppeteer, go-build, empty worktree parent | recursive delete of an approved directory resolved via section 4 | platform sets differ; sublime index, NVIDIA GLCache, puppeteer, go-build become shared kinds (ruling 2), DXCache and D3DSCache stay win |
| `browser_cache_subdir` leaf allowlist | none | c.ps1 | refuse any leaf that is not Cache, Code Cache or GPUCache | win -> all |
| `macos_brew_cleanup` | c.sh | none | `brew cleanup` | macos |
| Unknown kind refused, manifest still runs | c.sh | c.ps1 | identical | twice |
| `volume_free_space` log summary, dry-run default, exit codes 0, 1, 2 | c.sh | c.ps1 | Unix one volume; Windows per-drive map | intent |

## 2. Target structure

```text
machine-maintenance/
  scripts/
    mm.py              entry shim: Python floor guard, then delegates to mm.cli
    mm/
      __init__.py
      cli.py           argparse audit and cleanup subcommands (item 7 validation)
      findings.py      Finding record, findings.json, raw/*.json, report.md
      locations.py     cache resolver: tool query, env overrides, per-OS table
      measure.py       capped tree sizing (replaces du and Measure-TreeFast)
      proc.py          bounded subprocess runs, timeouts, cmd-shim metachar gate
      sections/
        disk.py  repos.py  processes.py  env.py  harness.py  oshealth.py
      osprobes/
        win.py         winreg, ctypes and bounded PowerShell probes
        posix.py       journalctl, systemctl, ps, pgrep, brew, tmutil probes
      cleanup/
        runner.py      manifest loop, classification gate, log writer, exits
        guards.py      PR 140, 142, 143 checks and precondition dispatch
        handlers.py    per-kind execution, including the Windows-only kinds
    mm.ps1             thin Windows launcher: interpreter discovery, flags
  tests/               existing files, invocations switched (section 6)
```

Rules: every module has one responsibility and stays under about 500 lines;
`sections/` probes and emits findings but never deletes; `cleanup/` acts only
on manifest items and never re-derives findings; `osprobes/` is the only layer
that touches platform APIs, so every other module is testable anywhere.

Entry points and invocation:

- Unix: `python3 scripts/mm.py audit --output-dir DIR [--sections disk,repos]
  [--repo-roots ...] [--skip-elevated] [--forge-token T
  --trusted-forge-base-url URL]` and `python3 scripts/mm.py cleanup --manifest
  F [--execute]`. Dry run stays the default.
- Windows: `pwsh scripts/mm.ps1 audit -OutputDir DIR ...` translates the
  documented PowerShell flags and execs the discovered interpreter on `mm.py`.
- `SKILL.md` and both READMEs keep one command line per platform; the quick
  reference table collapses to the two commands above.

Contracts kept compatible, with three stated exceptions:

- Finding records keep every current key (`kind`, `what`, `path`, `evidence`,
  `recommendation`, `confidence`, `rationale`, `action_on_approval`,
  `section`, `os`, `classification`, `reclaim_bytes`, `precondition`,
  `action`, `tip_sha`, `audited_head`, `audited_branch`, `merge_ref`,
  `merge_head`, `merge_proof`). Exception 1: `merge_proof` (default
  `ancestor`) is emitted on all platforms; Unix cleanup already tolerates it
  and the Windows exemption logic becomes shared.
- `cleanup-log.jsonl` records keep their keys (`timestamp`, `item`, `kind`,
  `path`, `action`, `bytes_before`, `bytes_after`, `outcome`, `stderr`) plus
  the trailing `volume_free_space` record; outcomes keep the current values
  (`executed`, `removed`, `dry_run`, `skipped_precondition`,
  `skipped_missing`, `refused`, `failed`).
- `raw/<section>.json` keys are preserved as the current per-platform shapes;
  where a key was `null` on a failed Windows probe versus `[]` on an empty
  successful one, that distinction is preserved (it is pinned by tests).
  Exception 2: files are written UTF-8 without a BOM; current Windows readers
  already decode `utf-8-sig`, which accepts both.
- Exception 3: `report.md` keeps the four pinned headings (`## Summary`,
  `## Findings`, `## Checked and clean`, `## Blocked or skipped`) and the
  `#### F<n>` finding blocks, but the Summary bullets are unified across
  platforms to the richer Windows shape (findings and reclaimable bytes,
  PATH kind, worktree counts, clock state); today the Unix Summary is only OS
  and finding count, so this is a strict content superset on Unix.

## 3. Platform probes

Bounded PowerShell probe rules (used wherever Python has no native API): one
fixed probe script text shipped in `osprobes/win.py`, never assembled from
host data; inputs pass through environment variables or argv; invocation is
`powershell.exe -NoProfile -NonInteractive -Command` (Windows PowerShell is
always present; `pwsh` is only a test convenience); output is
`ConvertTo-Json -Depth 10` on stdout; every call has a timeout (15 s default,
60 s for DISM). Any timeout, nonzero exit, or JSON parse failure produces a
blocked entry naming the probe and its evidence, never a clean result.

| Probe | Mechanism | Fail-closed behavior |
| --- | --- | --- |
| Registry reads: Run keys, StartupApproved, Environment Path kind and raw value, StorageSense, reboot indicators, LongPathsEnabled | `winreg` stdlib (HKCU and HKLM hives, `QueryValueEx` returns the value kind) | OSError becomes a blocked entry; a kind that cannot be read is reported unknown, not ExpandString |
| Process command lines and parent PIDs (orphan census, MCP census, cleanup guards) | bounded PowerShell `Get-CimInstance Win32_Process` | query failure: audit reports blocked; cleanup guard refuses the item (PR 143 semantics); a runtime host with an unreadable command line refuses the item |
| Scheduled tasks | bounded PowerShell `Get-ScheduledTask` | failure reports blocked and exports `broken_tasks` as null (PR 109 semantics) |
| Physical disks, PnP devices, volumes metadata, event log, reliability index, Defender | bounded PowerShell (Get-PhysicalDisk, Get-PnpDevice, Get-Volume, Get-WinEvent, CIM metrics, Get-MpComputerStatus) | failure or empty result reports blocked, never clean |
| Clock sync | `subprocess` run of `w32tm.exe /query /status`, service-state fallback | unresolved state reports blocked |
| DISM component store | `subprocess` run of `dism.exe` with 60 s timeout, strict output match | timeout, error or unrecognized output reports blocked; skipped without elevation |
| Elevation check | `ctypes.windll.shell32.IsUserAnAdmin()` | any exception means not elevated |
| Reparse points on a cleanup target and its ancestors | `os.lstat(...).st_file_attributes` and `stat.FILE_ATTRIBUTE_REPARSE_POINT`, walking parents | inspection failure refuses the cleanup item |
| Volume free space (log summary) | `shutil.disk_usage` per fixed drive letter | unreadable drive omitted from the map, run continues |
| Unix journal, units, processes, git, tool cache queries | `subprocess` with timeouts in `osprobes/posix.py` and `proc.py` | failure reports blocked (PR 55 semantics); guard inspection failure refuses |
| Unix orphan census | `ps -eo pid=,ppid=,tty=,comm=` parse in Python | ps failure reports blocked |
| Unix process guard | `pgrep -f` with the current anchored patterns (kept; see section 8 question 4) | exit other than 0 or 1, or a spawn failure, refuses the item |
| macOS brew and tmutil | `subprocess` with timeouts | absence or failure skips the finding or reports blocked, as today |

`ctypes` is used only for the elevation check. `winreg` covers every registry
read. No probe requires a third-party package.

## 4. Cache location resolution

Owner ruling 1: one module, `mm/locations.py`, resolves every cache path, and
both the audit sections and the cleanup guards call it, so the audit always
reports the path cleanup will accept. This generalizes the PR 142 binding
(tool-query match before purge) from the three purge kinds to every cache kind
on every OS.

Resolution order per cache; the first source whose absolute candidate path is
an existing directory wins. When candidates were formed but none exists, the
tool or its cache is not installed on this host (see the blocked versus skipped
rules below).

1. The tool's own query, run bounded through `proc.py` (Query column). The
   output must parse to one absolute path; anything else counts as a failed
   query. Two verified shapes need care. `pnpm config get cache-dir` prints the
   literal token `undefined` when the setting is unset (pnpm 11.1.0, exit 0),
   which is a failed query, not a path. `dotnet nuget locals <target> --list`
   prints one labeled `<key>: <absolute path>` line, so the parser drops an
   optional leading `info` log token together with its own colon-space
   separator (the vendor page shows that prefix in its macOS and Linux
   samples; dotnet 10.0.114 on Linux prints none), splits at the first
   remaining colon-space pair, drops one trailing path separator (dotnet
   10.0.114 prints `global-packages: /home/<user>/.nuget/packages/`), and then
   still requires exactly one absolute path. Multi-line output such as
   `dotnet nuget locals all --list`, which prints four labeled lines, never
   satisfies this rule, so the Query column names single-target queries only.
2. The tool's documented environment override (Env column), honored when the
   tool is absent or its query failed. On Linux, XDG-relative defaults expand
   through `XDG_CACHE_HOME` and `XDG_DATA_HOME` per the
   [XDG Base Directory Specification](https://spec.freedesktop.org/basedir-spec/basedir-spec-latest.html).
3. The per-OS fallback table below.

In the audit sections a failed query is not an error: resolution falls through
to the next source, and the finding's evidence records which source produced
the path (`source: query`, `source: env`, or `source: table`).

Cleanup is deliberately narrower than audit for the three tool-purge kinds
(`cache_pip`, `cache_npm`, `cache_uv`). Their purge command clears whatever
location the tool itself resolves, so cleanup requires `source: query`: it
re-runs the tool's query and refuses the item with exit 2 when that query
fails, exits nonzero, or reports a path other than the approved one
(`cleanup.sh:235-245`, `cleanup.ps1:217-230`,
`tests/test_cache_target_binding.py:26` scenario `query-fails`). Falling
through to `env` or `table` there would run `pip cache purge`,
`npm cache clean --force` or `uv cache prune` without proving the tool targets
the approved directory, which is exactly what PR 142 removed. For every other
cache kind cleanup keeps the PR 142 checks on the resolved path (absolute,
real directory, no symlink; Windows adds the reparse-ancestor walk) and
refuses the item when that path does not verify.

Blocked versus skipped, decided on the candidates formed across all sources
rather than on the query outcome:

- No candidate path can be formed at all, because a base the resolver needs is
  unset (`HOME`, `USERPROFILE`, `LOCALAPPDATA`, `APPDATA`, `XDG_CACHE_HOME`,
  `XDG_DATA_HOME`) or a required probe failed, reports a blocked entry naming
  the cache and the reason. A blocked entry is never reported clean.
- A formed candidate that does not exist on disk means the tool or its cache is
  absent, and the entry is skipped with no finding, exactly as the current code
  behaves: `windows-disk.ps1:41` measures and reports a cache target only when
  `$m.exists`, and `audit.sh:173-178` returns zero bytes for a missing target
  so no threshold can trip. A host with none of Unity, JetBrains, Sublime Text,
  Cargo, Rustup, Go, NuGet, Yarn, Puppeteer or Chrome installed therefore
  emits no entries for those caches, not a wall of bogus blocked findings.
- A cache the checklist expects whose every source came back empty is the
  first case, and it reports blocked. Nothing in this order ever turns an
  unresolved or absent cache into a clean result.

| Cache (kind) | Query | Env override | Linux | macOS | Windows | Vendor docs |
| --- | --- | --- | --- | --- | --- | --- |
| uv (`cache_uv`) | `uv cache dir` | `UV_CACHE_DIR` | `$XDG_CACHE_HOME/uv`, else `~/.cache/uv` | `~/Library/Caches/uv` | `%LOCALAPPDATA%\uv\cache` | [uv cache concept](https://docs.astral.sh/uv/concepts/cache/) |
| pip (`cache_pip`) | `pip cache dir` | `PIP_CACHE_DIR` | `$XDG_CACHE_HOME/pip`, else `~/.cache/pip` | `~/Library/Caches/pip` | `%LOCALAPPDATA%\pip\Cache` | [pip caching](https://pip.pypa.io/en/stable/topics/caching/) |
| npm (`cache_npm`) | `npm config get cache` | `npm_config_cache` | `~/.npm` | `~/.npm` | `%LOCALAPPDATA%\npm-cache` | [npm-cache](https://docs.npmjs.com/cli/commands/npm-cache) |
| pnpm store (`cache_pnpm`) | `pnpm store path` | `PNPM_HOME`, `XDG_DATA_HOME` | `$XDG_DATA_HOME/pnpm/store`, else `~/.local/share/pnpm/store` | `~/Library/pnpm/store` | `%LOCALAPPDATA%\pnpm\store` | [pnpm storeDir](https://pnpm.io/settings/store) |
| pnpm metadata (`cache_pnpm_http`) | `pnpm config get cache-dir` (`undefined` counts as a failed query) | `pnpm_config_cache_dir`, `XDG_CACHE_HOME` | `$XDG_CACHE_HOME/pnpm`, else `~/.cache/pnpm` | `~/Library/Caches/pnpm` | `%LOCALAPPDATA%\pnpm-cache` | [pnpm cacheDir](https://pnpm.io/settings/other) |
| Yarn (`cache_yarn`) | `yarn cache dir` | `YARN_CACHE_FOLDER` | `$XDG_CACHE_HOME/yarn`, else `~/.cache/yarn` | `~/Library/Caches/Yarn` | `%LOCALAPPDATA%\Yarn` (cache under `Cache\v6`) | [yarn cache](https://classic.yarnpkg.com/lang/en/docs/cli/cache/) |
| Go build (`cache_go_build`) | `go env GOCACHE` | `GOCACHE` | `~/.cache/go-build` | `~/Library/Caches/go-build` | `%LOCALAPPDATA%\go-build` | [cmd/go environment](https://pkg.go.dev/cmd/go#hdr-Environment_variables) |
| Go modules (`cache_go_mod`) | `go env GOMODCACHE` | `GOMODCACHE`, `GOPATH` | `~/go/pkg/mod` | `~/go/pkg/mod` | `%USERPROFILE%\go\pkg\mod` | [module cache](https://go.dev/ref/mod#module-cache) |
| NuGet packages (`cache_nuget`) | `dotnet nuget locals global-packages --list` | `NUGET_PACKAGES` | `~/.nuget/packages` | `~/.nuget/packages` | `%USERPROFILE%\.nuget\packages` | [NuGet locals](https://learn.microsoft.com/en-us/nuget/consume-packages/managing-the-global-packages-and-cache-folders) |
| NuGet http cache (`cache_nuget_http`) | `dotnet nuget locals http-cache --list` | `NUGET_HTTP_CACHE_PATH` | `~/.local/share/NuGet/http-cache`, legacy `~/.local/share/NuGet/v3-cache` | `~/.local/share/NuGet/http-cache`, legacy `~/.local/share/NuGet/v3-cache` | `%LOCALAPPDATA%\NuGet\v3-cache` | [NuGet locals](https://learn.microsoft.com/en-us/nuget/consume-packages/managing-the-global-packages-and-cache-folders) |
| Cargo home (`cache_cargo`) | none | `CARGO_HOME` | `~/.cargo` (registry under `registry/`) | `~/.cargo` | `%USERPROFILE%\.cargo` | [cargo home](https://doc.rust-lang.org/cargo/guide/cargo-home.html) |
| Rustup (`cache_rustup`) | none | `RUSTUP_HOME` | `~/.rustup` | `~/.rustup` | `%USERPROFILE%\.rustup` | [rustup env vars](https://rust-lang.github.io/rustup/environment-variables.html) |
| JetBrains caches (`cache_jetbrains`) | none | none (custom IDE properties only) | `~/.cache/JetBrains` (subdirs `<Product><Version>`) | `~/Library/Caches/JetBrains` (subdirs `<Product><Version>`) | `%LOCALAPPDATA%\JetBrains` | [IDE directories](https://www.jetbrains.com/help/idea/directories-used-by-the-ide-to-store-settings-caches-plugins-and-logs.html) |
| Unity caches (`cache_unity`) | none | `ASSETSTORE_CACHE_PATH` | `~/.cache/Unity/upm`, `~/.local/share/unity3d/Asset Store-5.x` | `~/Library/Caches/Unity/upm`, `~/Library/Unity/Asset Store-5.x` | `%LOCALAPPDATA%\Unity\cache`, `%APPDATA%\Unity\Asset Store-5.x` | [UPM cache](https://docs.unity.com/en-us/engine/6000.6/manual/packages-list/package-manager-caches/upm-cache), [Asset Store downloads](https://docs.unity.com/en-us/asset-store/downloads/asset-store-packages) |
| Unity Editors (`unity_multiple_editors`) | none | none | `~/Unity/Hub/Editor` | `/Applications/Unity/Hub/Editor` | `%ProgramFiles%\Unity\Hub\Editor` | [Hub settings](https://docs.unity.com/en-us/hub/settings) |
| NVIDIA GLCache (`cache_nvidia_glcache`) | none | `__GL_SHADER_DISK_CACHE_PATH` (Linux) | `~/.cache/nvidia/GLCache`; a driver-present `~/.nv/GLCache` is reused instead | not applicable: NVIDIA ships no macOS driver with a shader disk cache | `%LOCALAPPDATA%\NVIDIA\GLCache` | [NVIDIA README, OpenGL shader disk cache](https://download.nvidia.com/XFree86/Linux-x86_64/current/README/openglenvvariables.html) |
| NVIDIA DXCache (`cache_nvidia_dxcache`) | none | none | not applicable: DirectX only | not applicable: DirectX only | `%LOCALAPPDATA%\NVIDIA\DXCache` | none; observable Windows driver artifact |
| D3DSCache (`cache_d3dscache`) | none | none | not applicable: Direct3D only | not applicable: Direct3D only | `%LOCALAPPDATA%\D3DSCache` | none; observable Windows OS artifact |
| Puppeteer browsers (`cache_puppeteer`) | none | `PUPPETEER_CACHE_DIR` | `~/.cache/puppeteer` | `~/.cache/puppeteer` | `%USERPROFILE%\.cache\puppeteer` | [Puppeteer configuration](https://pptr.dev/guides/configuration) |
| Browser profile caches (`browser_cache_subdir`) | none | `XDG_CACHE_HOME` (Linux) | `~/.cache/google-chrome/<Profile>`, legacy `~/.config/google-chrome/<Profile>` | `~/Library/Caches/Google/Chrome/<Profile>` | `%LOCALAPPDATA%\Google\Chrome\User Data\<Profile>` | [Chromium user data dir](https://chromium.googlesource.com/chromium/src/+/HEAD/docs/user_data_dir.md) |
| Sublime Text index (`cache_sublime_index`) | none | none | `~/.cache/sublime-text/Index` | `~/Library/Caches/Sublime Text/Index` | `%LOCALAPPDATA%\Sublime Text\Index` | [Sublime data and cache dirs](https://www.sublimetext.com/docs/revert.html) |

Table notes:

- Chromium-family browsers share the `browser_cache_subdir` mapping; Edge
  substitutes the roots `~/.cache/microsoft-edge/<Profile>` (legacy
  `~/.config/microsoft-edge`), `~/Library/Caches/Microsoft Edge/<Profile>`
  and `%LOCALAPPDATA%\Microsoft\Edge\User Data\<Profile>`. The audited leaf
  names (`Cache`, `Code Cache`, `GPUCache`) are per-profile subfolders on
  every OS; the Chromium doc pins the cache-root mapping, the leaf names come
  from the Chromium source layout.
- Yarn's per-OS fallback defaults are not fully enumerated in Yarn's own
  docs; `yarn cache dir` stays authoritative and the fallback cells follow
  the XDG and macOS Caches conventions.
- pnpm has no `cache path` subcommand: on pnpm 11.1.0 `pnpm cache` with an
  unknown or missing subcommand prints its help text (only `delete`, `list`,
  `list-registries` and `view` exist) and still exits 0, so a bare exit-code
  check would accept help text as a path. `pnpm config get cache-dir` is the
  real query: it prints the configured directory, honors `pnpm_config_cache_dir`
  in the environment, and prints `undefined` when the setting is unset.
- NuGet's vendor page (revised 2026-11-24) still names `v3-cache` as the Mac
  and Linux http-cache folder, while `dotnet nuget locals http-cache --list`
  on dotnet 10.0.114 (Linux) reports
  `~/.local/share/NuGet/http-cache`. The table lists `http-cache` first with
  the legacy `v3-cache` alongside, and the tool query stays authoritative.
  Windows keeps `v3-cache`, which is both the vendor page's name and what the
  Windows audit measures today (`windows-disk.ps1` walks
  `%LOCALAPPDATA%\NuGet`).
- A `not applicable` cell excludes the kind from that OS's probe set; no
  finding is emitted for it there.

## 5. Python 3.9 floor

Enforcement, mirroring the agent-statusline pattern (PR 123) and adding a
mechanical gate this repo currently lacks:

1. `machine-maintenance/ruff.toml` with `target-version = "py39"` and the
   pyupgrade rules enabled, so ruff rejects newer syntax sugar in the package.
   The root `pyproject.toml` keeps `requires-python >= 3.12` for CI tooling and
   tests; only `scripts/mm` and `scripts/mm.py` carry the py39 target.
2. A CI step in `lint.yml` that walks every `.py` under `scripts/` and calls
   `ast.parse(source, feature_version=(3, 9))`. It runs on any interpreter the
   fleet image bakes, so the floor is checked even where no 3.9 exists.
3. A GitHub-hosted matrix leg that installs Python 3.9 with
   `actions/setup-python` and runs the behavior suite under it. This catches
   what syntax checks cannot: stdlib calls newer than 3.9 and annotation
   evaluation errors at import time.
4. `mm.py` starts with a floor guard: below 3.9 it prints one actionable
   stderr line naming the floor and exits 1 for both subcommands. The guard
   region stays parseable by old Python 3 (no f-strings, annotations, or
   walrus), as agent-statusline's guard files do.

Features to avoid (3.10 and newer): `match` statements; PEP 604 `X | Y` unions
anywhere annotations are evaluated at runtime (use
`from __future__ import annotations` plus `typing.Optional` and
`typing.Union` in signatures that 3.9 evaluates); parenthesized context
managers; `dataclasses` `slots` and `KW_ONLY`; `itertools.pairwise`;
`zip(strict=)`; `datetime.UTC` (use `timezone.utc`); `tomllib`;
`typing.Self`; exception groups and `except*`; `asyncio.timeout`;
`pathlib.Path.walk`; PEP 695 type parameter syntax. PEP 585 generics
(`list[str]`, `tuple[bool, str]`) are fine on 3.9.

Known violation today: the embedded script in `cleanup.sh` annotates
`-> tuple[list[str] | None, str]`, which raises `TypeError` at def time on
3.9. The consolidation fixes this pre-existing floor breach; it is evidence
that no mechanical gate exists yet.

Python discovery on a Windows host without Python on PATH:

| Option | Mechanism | Limits |
| --- | --- | --- |
| `py` launcher | `py -3 mm.py ...`; ships with python.org and Store installs | absent when no Python was ever installed; picks the newest 3.x, not necessarily 3.9+ |
| uv | `uv python find ">=3.9"` or `uv run --python 3.9` | adds a uv dependency; a uv-managed download at maintenance time needs network egress |
| Thin `.ps1` launcher | `mm.ps1` discovers an interpreter and execs `mm.py` | one more small file to keep honest |

Recommendation: the thin `mm.ps1` launcher, with a discovery chain of `python`
on PATH (version-checked for 3.9+), then `py -3`, then `uv python find`, then
known install locations (`%LOCALAPPDATA%\Programs\Python\...`), then a single
actionable error naming the options above. The launcher is about 60 lines,
keeps the `pwsh scripts/...` invocation shape SKILL.md documents, hosts the
floor-guard message on Windows, and subsumes the other two options as chain
steps. It contains no maintenance logic, so the PowerShell surface shrinks
from 2,470 lines (`audit.ps1`, `cleanup.ps1` and the seven helpers) to one
discovery file.

## 6. Safety parity

| Behavior (source) | New home | Acceptance tests |
| --- | --- | --- |
| Worktree identity re-check immediately before removal (PR 140) | `cleanup/guards.py` evidence check: dirty, admin `locked`, `*.lock`, audited HEAD, branch, merge ref, merge head, ancestry | test_worktree_recheck.py, test_unix_worktree_lock.py |
| Late locks survive to removal; single `--force` keeps Git's lock check; locked-tree failure classifies as refusal (PR 126) | `cleanup/handlers.py` removal path | test_unix_worktree_lock.py |
| Cache cleanup bound to the approved target via the tool's own location query; absolute, real directory, no symlink (PR 142); Windows adds reparse-point rejection on target and ancestors | `locations.py` resolver (section 4) shared by audit and cleanup; `cleanup/guards.py` cache-target binding, platform hook for the reparse walk | test_cache_target_binding.py, new resolver tests (section 7 slices 1 and 2) |
| Process guards match full command lines, anchored patterns, fail closed on inspection failure (PR 143) | `cleanup/guards.py` processes-stopped check over a snapshot provider: `pgrep -f` on Unix, bounded CIM probe on Windows | test_process_guards.py |
| Forge token travels only to the exact trusted HTTPS origin; parse and rebuild from the authority; no redirects (PR 144) | `sections/repos.py` forge lookup: `urllib.parse.urlsplit` origin gate (scheme, host, optional port; reject userinfo, path, query, fragment), request built from the parsed authority, `urllib.request` opener that refuses redirects, 10 s timeout | test_forge_trusted_origin.py |
| Squash-merge proof via closed-PR paging and `rev-list --stdin --count`; partial-clone and `--no-lazy-fetch` guards | `sections/repos.py`, shared by all platforms | test_windows_squash_merge.py |
| Removal failure followed by porcelain -z registration re-check; deregistered counts as removed (PR 97) | `cleanup/handlers.py` | test_windows_cleanup_lock.py |
| Blocked versus clean reporting for failed probes (PRs 39, 54, 55, 96, 98) | `findings.py` blocked channel plus per-probe fail-closed rules in `osprobes/` | test_audit_failures.py, test_windows_audit_failures.py |
| Item 6 of issue 104 (merged as PR 148): ambiguous path rejection, cmd-shim metacharacter rejection, plugin-cache registry verification, npm-audit blocked reporting | `proc.py` bounded launcher and `sections/harness.py`; the script port has landed | the item 6 behavior tests, switched like the rest |
| Item 7 of issue 104 (merged as PR 147): cleanup CLI validation, missing-operand errors, `--help` | `cli.py` argparse; pinned error strings preserved where tests assert them | the item 7 behavior tests |

How the existing tests switch over: they invoke scripts through `subprocess`
and assert on published files, exit codes and log records. Each file keeps its
fixtures (temporary HOME, stub tools on PATH, `pgrep` stub with
`MM_PROCESS_FIXTURE`, synthetic manifests) and changes only the invocation
layer, from `bash cleanup.sh` or `pwsh -File cleanup.ps1` to
`[sys.executable, mm.py, "cleanup", ...]`. The `RUNNERS = [bash, pwsh]`
parametrization collapses to one Python runner, plus a launcher leg that keeps
`mm.ps1` honest where pwsh exists. Because the Python implementation shells
out to the same external tools at the same seams (git, pgrep, stub cache
tools), stub-at-PATH fixtures work unchanged.

The PowerShell-function stubs (the `Get-CleanupProcessSnapshot` override, the
`Invoke-RestMethod` probe) are replaced by injection at the Python boundary:
`osprobes/win.py` takes a probe-runner callable and a registry-reader object,
defaulting to the real bounded calls. Tests construct fakes, so most of the
5,700-line Windows suite runs on Linux CI for the first time. A small
native-Windows leg remains for the seams fakes cannot cover (real `winreg`,
real CIM): run it on a Windows runner and keep it to smoke depth.

## 7. Migration

Ordered slices, each a reviewable PR against main. Items 6 and 7 have already
landed in script form (PRs 148 and 147); slices 3 and 4 inherit their behavior
tests.

1. Scaffold and floor (about 900 lines added): `mm.py` guard, `cli.py`,
   `findings.py` (record, findings.json, raw writers, unified report
   renderer), `locations.py` (resolver order, per-OS table, source tagging),
   `measure.py`, `proc.py`, `ruff.toml`, the ast floor check and
   the 3.9 matrix leg in `lint.yml`, unit tests for the finding and report
   contracts, and resolver tests: stubbed tool queries on PATH, env override
   precedence, table fallback, the `source:` evidence tag, failed-query
   behavior. No behavior change; old scripts untouched.
2. Unix audit sections (about 1,300 lines added): the six `sections/` modules
   plus `osprobes/posix.py`, emitting byte-compatible findings.json, raw and
   report output for Linux and macOS, and adding the ruling-2 cache checks
   new to Unix (toolchain caches, NVIDIA GLCache on Linux, Sublime index,
   browser profile cache subdirs, Unity caches and Editor installs).
   `test_audit_failures.py` and the Unix legs of `test_audit_scripts.py`
   switch to `mm.py audit`; new Unix legs assert, per new kind, the resolved
   path against a stubbed or relocated cache root, the threshold, the
   `source:` tag, `XDG_CACHE_HOME` respect, and blocked-on-probe-failure.
   `audit.sh` stays until slice 6.
3. Shared cleanup core (about 800 lines added, mostly lifted from the
   `cleanup.sh` embedded script): `runner.py`, `guards.py`, `handlers.py` for
   the Unix kinds, item 7 validation in `cli.py`. All Unix cleanup behavior
   tests switch. `cleanup.sh` stays until slice 6.
4. Windows audit probes (about 1,300 lines added): `osprobes/win.py`, the
   Windows branches of every section with the hardcoded w-disk target table
   replaced by `locations.py`, item 6 hardening, the squash-merge forge
   lookup (PR 144 logic ported to urllib). `test_windows_audit_failures.py`,
   `test_audit_scripts.py` Windows legs and `test_forge_trusted_origin.py`
   switch to fake-injection Python tests runnable on Linux; the existing
   Windows cache-table assertions re-point at resolver output, and a new leg
   pins the Windows column of the table.
5. Cleanup handlers (about 700 lines added): reparse-ancestor cache
   binding, browser-cache leaf allowlist, the exact-delete kinds now shared
   per ruling 2 (sublime index, NVIDIA GLCache, puppeteer, go-build) plus the
   Windows-only ones (DXCache, D3DSCache), squash-proof exemption,
   registration re-check, per-drive volume summary.
   `test_cache_target_binding.py` pwsh leg, `test_process_guards.py` pwsh leg,
   `test_windows_cleanup_lock.py`, `test_windows_squash_merge.py` and
   `test_worktree_recheck.py` Windows/pwsh legs switch;
   new tests run each shared exact-delete kind against all three OS target
   columns with fake roots.
6. Cut-over and deletion (about 350 lines added, about 3,950 deleted):
   `mm.ps1` launcher with discovery tests, SKILL.md and README and reference
   rewrites, then delete `audit.sh`, `cleanup.sh`, `audit.ps1`, `cleanup.ps1`
   and all seven `common/windows-*.ps1` files in the same PR. The full
   behavior suite must pass against Python on Linux and on the native-Windows
   leg first; that green run is the deletion gate.

Each slice runs the whole machine-maintenance suite, not only its own files,
so a contract break surfaces in the slice that caused it.

## 8. Owner decisions

The owner took every recommended default below on 2026-12-16 ("take the
defaults and start slice 1"); each item records the question and the default
now in force.

1. Unix squash-merge forge lookup: today only Windows verifies squash merges
   against the forge; the Unix audit records only `forge_token_set=yes|no` in
   evidence text. Recommended default: enable the same gated lookup on all
   platforms once the code is shared (token only to the exact trusted origin, blocked
   reporting unchanged).
2. report.md Summary shape: unify to the richer Windows Summary on all
   platforms (recommended default), or keep the two Summary shapes. Tests pin
   only the four headings, so either is compatible.
3. Where the real 3.9 run happens: the fleet image bakes one newer Python, so
   the recommended default is ast-plus-ruff floor checks everywhere and the
   full 3.9 pytest leg only on GitHub-hosted runners. Alternative: bake 3.9
   into the fleet image too.
4. Unix process-guard seam: keep `pgrep -f` (recommended default; PR 143
   tests and their stub keep working unchanged, and pgrep exists on Linux and
   macOS), or move to a `ps`-based snapshot in Python (one fewer external
   tool, but the existing stub fixtures must be rewritten).
5. Launcher naming: one `mm.ps1` with an audit/cleanup verb (recommended
   default), or keep `audit.ps1` and `cleanup.ps1` as thin launchers so
   existing muscle memory and docs keep their exact file names.
6. Third-party dependencies: recommended default is none; the standard
   library plus bounded PowerShell calls covers every probe. `psutil` would
   remove the PowerShell dependency for process census but violates the
   no-dependency constraint and the stock-macOS floor story.
7. Native-Windows CI leg after migration: recommended default is to keep a
   small win32-gated smoke suite (real winreg reads, one real CIM probe, the
   launcher discovery chain) and move everything else to Linux-run fakes.
