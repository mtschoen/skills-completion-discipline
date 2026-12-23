// The prompt an idle attempt dispatches: its default text, how it is sent,
// and how the mod recognizes its own dispatch when the events come back.

import { latch } from './latch.js'

// The one-line answer the default prompt asks for when the session is already
// wrapped. Seeing it in the idle turn's answer stands the check down.
export const ALREADY_WRAPPED_REPLY = 'Already wrapped; nothing to do.'
// A plain prompt, so the model decides: resume unfinished work, or wrap when
// nothing is in progress. A slash command here would run as typed instead.
export const DEFAULT_PROMPT = [
  'Idle check from the wrap mod: this session has sat idle long enough that it is about to be wrapped.',
  'First decide whether you were still in the middle of something when the last turn ended:',
  'a background command or subagent you were waiting on, a CI run, deploy or other external process',
  'you said you would check back on, or a next step you announced and had not started.',
  'If so, pick up exactly where you left off and finish it; do not wrap, and do not ask whether to continue.',
  'A wait that will not end before the last attempt of this idle check (a nightly run, a scheduled job hours away) does not count as being in the middle of something, because declining every attempt leaves the session idle past the prompt-cache lifetime: run /wrap --fast now, with a handoff that says when to resume, or schedule the successor.',
  'Only if nothing is in progress and nothing is left to do should you run /wrap --fast now.',
  'If this session has already been wrapped and nothing has happened since, reply with exactly this one line and stop: ' +
    ALREADY_WRAPPED_REPLY,
].join(' ')

function parsePrompt(text) {
  const trimmed = text.trim()
  if (!trimmed.startsWith('/')) return null
  const space = trimmed.indexOf(' ')
  const command = space < 0 ? trimmed.slice(1) : trimmed.slice(1, space)
  const args = space < 0 ? '' : trimmed.slice(space + 1).trim()
  return { command, args }
}

// The idle attempt's own prompt and command are recognized, and its outcome
// judged, by the prompt it dispatched: a reload during the attempt can change
// the configured one.
export function isModCommand(e) {
  const parsed = parsePrompt(latch.attemptPrompt)
  if (!parsed) return false
  return e.command === parsed.command && (e.args ?? '').trim() === parsed.args
}

export function isModPrompt(text) {
  return text.trim() === latch.attemptPrompt
}

// A slash-command prompt is the wrap itself; a plain prompt leaves the
// outcome to the model, so the wrap skill running during the turn is the
// evidence that it wrapped.
export function isOutcomeDecidedByModel() {
  return parsePrompt(latch.attemptPrompt) === null
}

export function promptLabel() {
  return isOutcomeDecidedByModel() ? 'the idle prompt' : latch.attemptPrompt
}

// A prompt that starts with a slash is a command or skill: it runs as if the
// person typed it. Anything else goes to the model as a prompt.
export async function submitPrompt($) {
  latch.pendingModSubmission = true
  try {
    const parsed = parsePrompt(latch.attemptPrompt)
    if (parsed) {
      return await $.command.run({ command: parsed.command, args: parsed.args })
    }
    return await $.prompt.submit({ text: latch.attemptPrompt })
  } finally {
    latch.pendingModSubmission = false
  }
}
