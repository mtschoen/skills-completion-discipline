# Cleanup Catalog

Every known reclaim or remediation item, its OS path or command, classification (`safe-mechanical`, `needs-judgment`, or `needs-elevation`), precondition checked by `cleanup.ps1` / `cleanup.sh`, and operational traps.

## Classification rules

- **`safe-mechanical`** - supported, precisely scoped regenerable caches or verified worktree cleanup. Executed when approved and when the runtime guards pass. Unknown kinds and broad scratch roots are refused.
- **`needs-judgment`** - unmerged branches or worktrees, multi-version editor/SDK installs, user `Downloads`, crash dumps, model weights, or live configuration changes. Never executed by the cleanup script; presented one item per turn.
- **`needs-elevation`** - actions requiring Administrator or `root` privileges. Emitted in the elevation handoff block for the owner to run directly.

---

## Package and toolchain caches

Package paths come from effective tool queries. Cleanup explicitly pins each command to the approved target and verifies the resolved path before mutation. Process guards inspect runtime command lines, including versioned pip launchers and Node shims, and fail closed on inspection errors. Measured cache sizes are upper bounds.

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `cache_npm` | All | `npm cache clean --force` (`$env:LOCALAPPDATA\npm-cache` / `~/.npm`) | `safe-mechanical` | `process_stopped:npm` | Do not run while an `npm install` or CI build is active. |
| `cache_pnpm` | All | `pnpm store prune` (`$env:LOCALAPPDATA\pnpm\store` / `~/.local/share/pnpm/store`) | `safe-mechanical` | `process_stopped:pnpm` | Removes unreferenced content-addressed packages only; safe for existing `node_modules` hard links. |
| `cache_uv` | All | `uv cache prune` (`$env:LOCALAPPDATA\uv\cache` / `~/.cache/uv`) | `safe-mechanical` | `no_uv_lock` | **TRAP:** Never run `uv cache clean` or delete `~/.cache/uv`. Live virtualenvs hard-link into the cache, and `~/.cache/uv/environments-v2` holds live service interpreters. Never pass `--force` if `.cache/uv/.lock` is held. |
| `cache_pip` | All | `pip cache purge` (`$env:LOCALAPPDATA\pip\cache` / `~/.cache/pip`) | `safe-mechanical` | `process_stopped:pip` | Purges HTTP wheel and index cache. |
| `cache_nuget` | Windows | `dotnet nuget locals global-packages --clear`, with `NUGET_PACKAGES` bound to the approved directory | `safe-mechanical` | `process_stopped:dotnet,MSBuild,VBCSCompiler` | Only the approved global-packages directory is cleared; other NuGet locations remain intact. |
| `cache_yarn` | Windows | Delete exactly `$env:LOCALAPPDATA\Yarn\Cache` | `safe-mechanical` | `process_stopped:yarn,node` | Preserve sibling `Data` and `Config` directories. |
| `cache_go` | All | `go clean -modcache` / `go clean -cache` | `needs-judgment` | `process_stopped:go` | Re-downloading all Go modules can be slow on large workspaces; prefer `go clean -cache` (build cache) first. |
| `cache_cargo` | All | `$HOME/.cargo/registry/cache` | `needs-judgment` | `process_stopped:cargo,rustc` | Review compressed `.crate` files separately from binaries and toolchains. |

---

## Editor, IDE, browser, and GPU caches

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `cache_sublime_index` | Windows / Linux / macOS | Review `$env:LOCALAPPDATA\Sublime Text\Index` (or OS equivalent) | `needs-judgment` | `process_stopped:sublime_text` | Close Sublime and verify cache boundaries before selecting files. |
| `cache_jetbrains_remotedev` | Linux / macOS / Windows | Review `~/.cache/JetBrains/RemoteDev` or stale version caches | `needs-judgment` | `process_stopped:idea64,rider64,pycharm64` | Keep the currently installed IDE version's index directory if the IDE is actively used. |
| `cache_browser_chrome` | Windows | Delete one `Cache`, `Code Cache`, or `GPUCache` directory under a `Default` or numeric `Profile N` directory | `safe-mechanical` | `process_stopped:chrome` | Preserve `Cookies`, `Login Data`, `Local Storage`, bookmarks, and all sibling profile data. |
| `cache_browser_edge` | Windows | Delete `Cache`, `Code Cache`, `GPUCache` under Edge profile dirs | `safe-mechanical` | `process_stopped:msedge` | Same as Chrome: close `msedge` first and touch only cache subdirectories. |
| `cache_browser_firefox` | Windows / Linux / macOS | Review `cache2` under Firefox profile dirs | `needs-judgment` | `process_stopped:firefox` | Close Firefox and select only verified cache paths. |
| `cache_puppeteer` | All | Review `$HOME/.cache/puppeteer` | `needs-judgment` | `process_stopped:chrome,node` | Verify active browser users before selecting disposable builds. |
| `cache_nvidia_dxcache` | Windows | `$env:LOCALAPPDATA\NVIDIA\DXCache`, `GLCache`, `$env:LOCALAPPDATA\D3DSCache` | `needs-judgment` | `none` | Verify active driver users and select individual cache targets. |
| `cache_xcode_deriveddata` | macOS | Delete exactly `~/Library/Developer/Xcode/DerivedData` | `safe-mechanical` | `process_stopped:Xcode` | Close Xcode before deleting `DerivedData`. |
| `unity_editors` | Windows / macOS | `$env:ProgramFiles\Unity\Hub\Editor\*` | `needs-judgment` | `process_stopped:Unity` | Check `ProjectSettings/ProjectVersion.txt` across every local Unity repo before uninstalling older Editor builds via Unity Hub. |

---

## Agent harness state and temp artifacts

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `temp_pytest_dirs` | Windows | Delete one approved `pytest-of-*` child under `$env:LOCALAPPDATA\Temp` | `safe-mechanical` | `process_stopped:pytest,python,pythonw` | Preserve the Temp parent and unrelated children; runtime-hosted tests must be inactive. |
| `temp_opencode_diag` | Windows | Review `$env:LOCALAPPDATA\Temp\opencode` | `needs-judgment` | `process_stopped:opencode` | Size and age do not prove that scratch clones, databases, or untracked files are disposable. |
| `plugin_cache_stale` | Windows | Review unreferenced `temp_git_*` under `$HOME/.claude/plugins/cache` | `needs-judgment` | `process_stopped:claude,git` | Exclude registry-referenced paths; unreferenced clones still need evidence of inactivity and disposability. |
| `harness_pr_crew_backups` | All | Review older `$HOME/.pr-crew/backups/*.db` and `.db.sha256` pairs | `needs-judgment` | `none` | Verify retention and select exact files before deleting. |
| `harness_stale_browser_profile` | All | Delete obsolete `$HOME/.gemini/antigravity-browser-profile` or backup dirs when unused | `needs-judgment` | `none` | Confirm with the owner that no saved browser session state inside the profile is needed. |

---

## Git repositories and worktrees

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `worktree_prunable` | All | `git -C <repo> worktree prune` | `safe-mechanical` | `none` | Cleans `.git/worktrees/<name>` metadata whose checkout directory no longer exists on disk. |
| `worktree_merged_clean` | All | `git -C <repo> worktree remove --force --force <wt_path>` | `safe-mechanical` | `worktree_clean` | Double force permits initialized submodules, but also bypasses Git locks. Immediately recheck locks, explicit untracked/submodule status, audited HEAD and branch, unchanged merge-ref tip, and ancestry before removal. Squash-only evidence requires judgment. |
| `worktree_empty_parent` | Windows | Remove an empty `*-worktrees` directory beneath a configured repository root | `safe-mechanical` | `dir_empty` | Confirm directory contains zero entries before removing. |
| `worktree_unmerged_or_dirty` | All | Inspect `git -C <wt> status` and `git -C <wt> diff origin/main..HEAD --stat` | `needs-judgment` | `none` | Never auto-delete a worktree or branch with uncommitted files or unverified commits. |

---

## OS-level cleanup and compaction (Elevated)

| Kind | OS | Command | Classification | Trap / Notes |
| --- | --- | --- | --- | --- |
| `wsl_vhdx_compact` | Windows | 1. `wsl -d <Distro> -u root -- fstrim -v /`; 2. `wsl --shutdown`; 3. Elevated `diskpart`: `select vdisk file="<ext4.vhdx>"`, `attach vdisk readonly`, `compact vdisk`, `detach vdisk` | `needs-elevation` | **TRAP:** `ext4.vhdx` is a high-water mark that never shrinks when files are deleted in Linux. `Optimize-VHD` is unavailable without Hyper-V PowerShell tools, and `wsl --manage <Distro> --set-sparse true` is refused on WSL 2.7.11 without `--allow-unsafe`. Always run `fstrim` inside the guest before shutting down WSL and running `diskpart`. |
| `windows_dism_cleanup` | Windows | `dism /Online /Cleanup-Image /StartComponentCleanup` | `needs-elevation` | Run `dism /Online /Cleanup-Image /AnalyzeComponentStore` first; only run cleanup when DISM recommends it. |
| `linux_journal_vacuum` | Linux | `sudo journalctl --rotate && sudo journalctl --vacuum-size=500M` | `needs-elevation` | **TRAP:** `journalctl --vacuum-size` only touches archived journal files and frees `0B` if logs sit in active journal files. Always run `journalctl --rotate` immediately before `--vacuum-size`. |
| `linux_paccache` | Linux | `sudo paccache -rk1 && sudo paccache -ruk0` | `needs-elevation` | Dry-run with `paccache -dk1` first; keeps 1 version per installed package and removes uninstalled package tarballs. |
| `linux_apt_clean` | Linux | `sudo apt-get autoclean && sudo apt-get autoremove --dry-run` | `needs-elevation` | Inspect `autoremove --dry-run` before removing packages. |
| `macos_brew_cleanup` | macOS | `brew cleanup` | `needs-judgment` | Review `brew cleanup -n`: the command can affect formula versions and paths beyond a single cache target. |
| `macos_tm_snapshots` | macOS | `sudo tmutil thinlocalsnapshots / 10000000000 4` | `needs-elevation` | Thins local Time Machine snapshots when root volume free space is low. |
