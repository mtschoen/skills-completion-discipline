# Cleanup Catalog

Every known reclaim or remediation item, its OS path or command, classification (`safe-mechanical`, `needs-judgment`, or `needs-elevation`), precondition checked by `mm.py cleanup`, and operational traps. A `process_stopped` or `no_uv_lock` precondition matches full process command lines (`pgrep -f` on Unix, `Win32_Process` CIM command lines on Windows), so runtime-hosted forms such as `python -m pip`, `node .../npm-cli.js`, and `uvx` block the item; a failed inspection refuses the item instead of treating it as idle. `mm.py cleanup` also refuses any item whose manifest `path` is empty or not absolute, because a relative path resolves against the runner's working directory rather than the approved target; the refusal is logged and the rest of the manifest still runs.

## Classification rules

- **`safe-mechanical`** - regenerable caches, verified empty/prunable worktree metadata, or verified duplicate temp artifacts. Executed by `mm.py cleanup` when approved and when the item's `precondition` passes.
- **`needs-judgment`** - unmerged branches or worktrees, multi-version editor/SDK installs, user `Downloads`, crash dumps, model weights, or live configuration changes. Never executed by the cleanup script; presented one item per turn.
- **`needs-elevation`** - actions requiring Administrator or `root` privileges. Emitted in the elevation handoff block for the owner to run directly.

---

## Package and toolchain caches

`mm.py cleanup` executes a bound clean command for `cache_pip`, `cache_npm`, and `cache_uv` only, and only once the owner has approved the item and the manifest carries `safe-mechanical`. First the tool's own location query (`pip cache dir`, `npm config get cache`, `uv cache dir`) must resolve to the approved path, and that path must be absolute, exist, and be a real directory: a relative path, a file, or a symlink is refused, and on Windows so is a reparse point on the target or any ancestor. A refusal or a failed query is logged with its reason and the rest of the manifest still runs. Every other package cache below stays unexecuted.

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `cache_npm` | All | `npm cache clean --force` (`$env:LOCALAPPDATA\npm-cache` / `~/.npm`) | `needs-judgment` | `process_stopped:npm` | Do not run while an `npm install` or CI build is active. Cleanup runs the purge only after `npm config get cache` resolves to the approved path, so a cache moved by configuration is refused instead of purged. |
| `cache_pnpm` | All | `pnpm store prune` (`$env:LOCALAPPDATA\pnpm\store` / `~/.local/share/pnpm/store`) | `needs-judgment` | `process_stopped:pnpm` | Removes unreferenced content-addressed packages only; safe for existing `node_modules` hard links. Prune targets the configured store, which may differ from the measured path. |
| `cache_uv` | All | `uv cache prune` (`$env:LOCALAPPDATA\uv\cache` / `~/.cache/uv`) | `needs-judgment` | `no_uv_lock` | **TRAP:** Never run `uv cache clean` or delete `~/.cache/uv`. Live virtualenvs hard-link into the cache, and `~/.cache/uv/environments-v2` holds live service interpreters. Never pass `--force` if `.cache/uv/.lock` is held. Cleanup runs the prune only after `uv cache dir` resolves to the approved path. |
| `cache_pip` | All | `pip cache purge` (`$env:LOCALAPPDATA\pip\cache` / `~/.cache/pip`) | `needs-judgment` | `process_stopped:pip` | Purges HTTP wheel and index cache. Cleanup runs the purge only after `pip cache dir` resolves to the approved path, so a cache moved by `PIP_CACHE_DIR` is refused instead of purged. |
| `cache_nuget` | All | `dotnet nuget locals all --clear` (`$HOME\.nuget\packages` + `$env:LOCALAPPDATA\NuGet`) | `needs-judgment` | `process_stopped:dotnet,MSBuild,VBCSCompiler` | **TRAP:** Clearing NuGet while `dotnet`, `MSBuild`, or `VBCSCompiler` is running corrupts active restores. `locals all --clear` purges every configured location, wider than any single finding. Run `dotnet build-server shutdown` first when idle. |
| `cache_go` | All | `go clean -modcache` / `go clean -cache` | `needs-judgment` | `process_stopped:go` | Re-downloading all Go modules can be slow on large workspaces; prefer `go clean -cache` (build cache) first. |
| `cache_cargo` | All | `$HOME/.cargo/registry/cache` | `safe-mechanical` | `process_stopped:cargo,rustc` | Delete only compressed `.crate` files under `registry/cache` if needed; never delete toolchains under `.rustup` without checking active projects. |

---

## Editor, IDE, browser, and GPU caches

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `cache_sublime_index` | Windows / Linux / macOS | Delete `$env:LOCALAPPDATA\Sublime Text\Index` (or OS equivalent) | `safe-mechanical` | `process_stopped:sublime_text` | **TRAP:** Sublime Text must be closed first. To prevent immediate re-bloat to 30+ GB, add `"index_exclude_patterns": ["*.venv/**", "node_modules/**", ".cache/**"]` to Sublime preferences. |
| `cache_jetbrains_remotedev` | Linux / macOS / Windows | Delete `~/.cache/JetBrains/RemoteDev` or stale version caches | `safe-mechanical` | `process_stopped:idea64,rider64,pycharm64` | Keep the currently installed IDE version's index directory if the IDE is actively used. |
| `browser_cache_subdir` | Windows / Linux / macOS | Delete one exact `Cache`, `Code Cache`, or `GPUCache` subdirectory under a Chrome or Edge profile dir | `safe-mechanical` | `process_stopped:chrome` / `process_stopped:msedge` | **TRAP:** Browser must be closed. The audit emits one finding per exact cache subdirectory; cleanup refuses anything else, so `Cookies`, `Login Data`, and `Local Storage` can never be targeted. |
| `cache_browser_firefox` | Windows / Linux / macOS | Delete `cache2` under Firefox profile dirs | `safe-mechanical` | `process_stopped:firefox` | Close `firefox` first. |
| `cache_puppeteer` | All | Delete `$HOME/.cache/puppeteer` | `safe-mechanical` | `process_stopped:chrome,node` | Re-downloaded automatically when a Puppeteer test next runs. |
| `cache_nvidia_dxcache` | Windows | `$env:LOCALAPPDATA\NVIDIA\DXCache`, `GLCache`, `$env:LOCALAPPDATA\D3DSCache` | `safe-mechanical` | `none` | Open driver handles may lock individual files; skip locked files with `-ErrorAction SilentlyContinue` or use Disk Cleanup (`cleanmgr`). Shaders recompile on next game/app launch. |
| `cache_xcode_deriveddata` | macOS | Delete `~/Library/Developer/Xcode/DerivedData/*` and `xcrun simctl delete unavailable` | `safe-mechanical` | `process_stopped:Xcode` | Close Xcode before deleting `DerivedData`. |
| `unity_editors` | Windows / macOS | `$env:ProgramFiles\Unity\Hub\Editor\*` | `needs-judgment` | `process_stopped:Unity` | Check `ProjectSettings/ProjectVersion.txt` across every local Unity repo before uninstalling older Editor builds via Unity Hub. |

---

## Agent harness state and temp artifacts

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `temp_pytest_dirs` | All | Delete `pytest-of-*` under `$env:LOCALAPPDATA\Temp` or `/tmp` older than 24h | `needs-judgment` | `process_stopped:pytest` | Never delete temp directories while a pytest run is active; the guard matches full command lines, so `python -m pytest` blocks deletion. |
| `temp_claude_stale` | All | Claude Code temp directory (see [below](#claude-code-temp-directory)): delete only the directories listed in `claude_temp.stale_entries` of `raw/disk.json` | `needs-judgment` | `none` | **TRAP:** Never delete the whole directory; live sessions keep scratchpads and task output there. |
| `temp_claude_review` | All | Inspect each directory in `claude_temp.review_entries` of `raw/disk.json` | `needs-judgment` | `none` | **TRAP:** Holds unsaved git work or a registered worktree. Never raw-delete; push or discard the work, and remove worktrees with `git worktree remove`. |
| `temp_opencode_diag` | All | Delete stale diagnostic DB copies under `$env:LOCALAPPDATA\Temp\opencode\*.db*` | `needs-judgment` | `none` | Verify the file is a diagnostic copy in `Temp`, not the live state DB in `$HOME/.local/share` or `$HOME/.agent-walker`. Size alone does not prove the contents are spent. |
| `plugin_cache_stale` | All | Delete superseded version dirs and `temp_git_*` under `$HOME/.claude/plugins/cache` | `needs-judgment` | `none` | Compare against `$HOME/.claude/plugins/installed_plugins.json` and keep every currently registered version path. The Windows audit runs that comparison and reports blocked instead of emitting a finding when the registry cannot be read, parsed, or matched, or when the cache cannot be enumerated. |
| `harness_pr_crew_backups` | All | Keep newest 4 `$HOME/.pr-crew/backups/*.db` files; delete older `.db` and `.db.sha256` pairs | `safe-mechanical` | `none` | Always retain at least the 4 most recent rolling backups. |
| `harness_stale_browser_profile` | All | Delete obsolete `$HOME/.gemini/antigravity-browser-profile` or backup dirs when unused | `needs-judgment` | `none` | Confirm with the owner that no saved browser session state inside the profile is needed. |

### Claude Code temp directory

The `disk` section audits `%TEMP%\claude` on Windows, `/private/tmp/claude-<uid>` on macOS and `${TMPDIR:-/tmp}/claude-<uid>` on Linux, plus `claude` or `claude-<uid>` under `CLAUDE_CODE_TMPDIR` when that is set ([Claude Code docs](https://code.claude.com/docs/en/claude-directory)). An entry is a session directory two levels down, such as `s/<id>` (scratchpad) or `<project>/<session>` (scratchpad and `tasks` output).

- **Stale:** no file inside changed in 7 days. Folder timestamps are not used. A stale total of 100 MB or more is reported.
- **Live, never offered:** a recent file, a session listed in `~/.claude/sessions`, or a session id or path on a running command line. A failed process or session-file read withholds every offer and is listed as blocked.
- **Review, never reclaimable:** a dirty tree, stash, unpushed commit, registered worktree, repository with a worktree outside the entry, bare repository, or git state that could not be read.
- **Lower bound:** when the time or file budget cuts a walk short the total says "At least", and the unexamined entries are not offered.

Not covered: an idle session whose `s/<id>` scratchpad has not changed in 7 days and whose id is on no command line cannot be told from a finished one, so close idle sessions or check with their owner before deleting. Loose files directly in the root or a project directory are not measured. Cleanup has no handler for these kinds; deletion is manual after approval.

---

## Git repositories and worktrees

| Kind | OS | Path / Command | Classification | Precondition | Trap / Notes |
| --- | --- | --- | --- | --- | --- |
| `worktree_prunable` | All | `git -C <repo> worktree prune` | `safe-mechanical` | `none` | Cleans `.git/worktrees/<name>` metadata whose checkout directory no longer exists on disk. |
| `worktree_merged_clean` | All | `git -C <repo> worktree remove --force <wt_path>` | `safe-mechanical` | `worktree_clean` | Only for a linked worktree registered with its parent repository. Standalone clones and unregistered checkouts are `needs-judgment`. The audit records `audited_head`, `audited_branch`, `merge_ref`, and `merge_head`. Cleanup skips missing or stale evidence and re-checks cleanliness, `locked` and `*.lock` files, HEAD, branch, merge target, and ancestry immediately before removal. On Windows, a forge-verified squash merge records `merge_proof: squash_merged`; cleanup preserves the other identity checks but does not require the original tip to be an ancestor of the squash commit. A single `--force` preserves Git's lock enforcement but can remove worktrees with initialized submodules; review submodules manually before automatic removal. Cleanup and audit-generated commands use it. |
| `worktree_empty_parent` | Windows | Remove an empty `$HOME/.worktrees/<repo>` bucket or older sibling `<root>/<repo>-worktrees` folder | `safe-mechanical` | `dir_empty` | Confirm directory contains zero entries before removing. |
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
| `macos_brew_cleanup` | macOS | `brew cleanup` | `safe-mechanical` | Run `brew cleanup -n` during audit to measure reclaimable bytes. |
| `macos_tm_snapshots` | macOS | `sudo tmutil thinlocalsnapshots / 10000000000 4` | `needs-elevation` | Thins local Time Machine snapshots when root volume free space is low. |
