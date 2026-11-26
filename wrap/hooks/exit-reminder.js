// The exit reminder: when a session that did work ends without a wrap, one
// line on the terminal after Claude Code's screen is gone, with the command
// to go back. It reports whether the wrap ran, never the repository's state,
// and it never runs the wrap.

import { latch } from './latch.js'

// The person left, or the process was told to stop. A /clear, a resume and a
// logout are not the end of the work.
const EXIT_REASONS = ['prompt_input_exit', 'other']
// Written through the shell so the line reaches the terminal itself: the
// child's own output is captured by the engine, never shown.
// Bounded so a stuck terminal cannot hold the session's teardown.
const WRITE_TIMEOUT_MS = 2000
const WRITE_TO_TERMINAL = 'printf "%s\\n" "$1" > /dev/tty'

export function exitLine(resumeId) {
  return 'wrap: this session ended without a wrap. To go back: claude --resume ' + resumeId + ', then /wrap'
}

// Read before the session's own teardown clears the latch.
export function shouldRemind(e) {
  if (!latch.isSessionActive || !latch.isInteractive || latch.isDisabled) return false
  if (!EXIT_REASONS.includes(e.reason)) return false
  return latch.turnsCompleted > 0 && !latch.isWrapDone
}

export async function printReminder($, e) {
  const machine = await $.session.machine()
  // Windows has no /dev/tty; its terminal write is not verified yet.
  if (machine.sysname === 'Windows_NT') return
  const resumeId = e.resume?.id ?? e.sessionId
  await $.process.run(['sh', '-c', WRITE_TO_TERMINAL, 'sh', exitLine(resumeId)], { timeoutMs: WRITE_TIMEOUT_MS })
}
