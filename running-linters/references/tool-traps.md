# Tool traps

Observed failure modes of specific linters and analyzers. Each one produced
a wrong "clean" (or missing findings) with no error. Read the section for
the tool you are running.

## Sandboxed agent shells

Analyzers that drive a build (MSBuild, the `dotnet` CLI, JetBrains command
line tools) talk to build servers over local IPC and write outside the
workspace. Inside a sandboxed agent shell they can hang until a timeout
instead of failing.

- Observed: a C# lint run (JetBrains `inspectcode` plus `roslynator`) inside
  a sandboxed shell ran into a 600 s engine cap and returned no C# findings.
  The same run outside the sandbox took 21 s and returned 86 findings.
- Allowing the tool's telemetry host did not help; the blocked resource was
  not identified.
- Rule: run C# analysis outside the sandbox. For any analyzer, a hang or a
  timeout inside a sandbox is a reason to rerun it outside before concluding
  anything.

## Scanners that aggregate several engines

A scanner that runs format, lint and pattern engines and prints one score
can report a timed-out engine as a normal run.

- Observed with aislop: the JSON showed
  `engines.lint {issues: 0, skipped: false, elapsed: ~601000}` and no
  diagnostic, while the overall score looked normal.
- Rule: in the JSON output, check every `engines.<name>.elapsed` is well
  under the engine cap and `skipped` is false before trusting a result.
  An engine at the cap did not finish.
- aislop's per-edit hook path disables the format, lint and security
  engines; only the string-level engines run there. Hook silence says
  nothing about `inspectcode`, `roslynator` or `.editorconfig` rules.
- Use the repository's pinned wrapper or pinned version, not a globally
  installed scanner: rule sets differ between versions.
- Never run the scanner's fix command across the workspace.

## C#: roslynator and .editorconfig code style

- `roslynator analyze` reports `.editorconfig` IDE code-style rules
  (`IDExxxx`) only when given the SDK CodeStyle analyzer assemblies
  (`--analyzer-assemblies` pointing at the SDK's
  `Microsoft.CodeAnalysis.CodeStyle` DLLs) and
  `--severity-level hidden`. Most IDE rules default to hidden severity, so
  without that flag a violated rule produces no output.
- It does not report compiler diagnostics. A missing `<param>` tag
  (`CS1573`) needs `Roslynator.Analyzers` `RCS1141` or JetBrains
  `InvalidXmlDocComment`.
- Cost, for planning: `roslynator` with the CodeStyle analyzers on one
  generated project took about 2.4 s cold; `inspectcode` took 13 to 21 s.
  Both grow with solution size.

## C#: JetBrains inspectcode

- `CheckNamespace` follows the project's `RootNamespace`. In Unity that is
  the assembly definition's `rootNamespace`, or Project Settings > Editor >
  Root Namespace for `Assembly-CSharp`. A namespace finding on every file
  usually means the root namespace is unset, not that every file is wrong.
- Generated solutions (Unity) must exist and be current before analysis:
  regenerate project files first, then analyze.

## Regex-based pattern rules

String-level rules have no type information, so some false positives are
inherent (a property named `Result` on a non-task type flagged as
sync-over-async, for example). Report them per the Finding Ladder; do not
rename code to dodge the pattern.
