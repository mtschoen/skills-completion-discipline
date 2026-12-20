// wrap mod: when an interactive session has sat idle long enough that idle
// compaction is about to summarize it, run the wrap in the same session
// instead, while the whole conversation is still in context and on the warm
// prompt cache. Compaction of an idle session is vetoed so the wrap is what
// the owner comes back to.

import { endsWithClosingSentinel } from './sentinel.js'
import { latch, readSettings, noteActivity, resetForUser, resetForNewSession, isEnginePrompt, isPromptDropped, persist, restore, whenStarted, readClock, readClockIfAble, setActivityTime, dropDeadline } from './latch.js'

const TICK_MS = 60000
// The one-line answer the default prompt asks for when the session is already
// wrapped. Seeing it in the idle turn's answer stands the check down.
const ALREADY_WRAPPED_REPLY = 'Already wrapped; nothing to do.'
// A plain prompt, so the model decides: resume unfinished work, or wrap when
// nothing is in progress. A slash command here would run as typed instead.
const DEFAULT_PROMPT = [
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
// The dim footer label (beside `focus`, `memory paused`) that says the mod is armed
const MODE_LABEL = 'wrap'
const MAX_WRAP_ATTEMPTS = 3
// Leaving is not the owner coming back: these must not clear a finished wrap
// before session.end reads it for the exit reminder.
const EXIT_COMMANDS = ['exit', 'quit']

// With no readable clock there is nothing to compare: not idle, so a
// compaction goes through, as it does for any fault in the mod
async function idleFor($) {
  const now = await readClockIfAble($)
  if (now === undefined) return -Infinity
  return now - latch.lastActivityAt
}

async function contextTokens($) {
  const usage = await $.session.usage()
  return usage?.context?.tokens ?? 0
}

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
function isModCommand(e) {
  const parsed = parsePrompt(latch.attemptPrompt)
  if (!parsed) return false
  return e.command === parsed.command && (e.args ?? '').trim() === parsed.args
}

function isModPrompt(text) {
  return text.trim() === latch.attemptPrompt
}

// A slash-command prompt is the wrap itself; a plain prompt leaves the
// outcome to the model, so the wrap skill running during the turn is the
// evidence that it wrapped.
function isOutcomeDecidedByModel() {
  return parsePrompt(latch.attemptPrompt) === null
}

function promptLabel() {
  return isOutcomeDecidedByModel() ? 'the idle prompt' : latch.attemptPrompt
}

// A prompt that starts with a slash is a command or skill: it runs as if the
// person typed it. Anything else goes to the model as a prompt.
async function submitPrompt($) {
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

function isEligible(startGen) {
  if (
    // A start still running: the tick stands down, the next one sees the started session
    latch.ready ||
    !latch.isSessionActive ||
    !latch.isInteractive ||
    latch.isDisabled ||
    latch.isWrapSubmitted ||
    latch.isWrapInFlight ||
    latch.isManualWrapPending ||
    latch.isBusy
  ) {
    return false
  }
  if (latch.wrapAttempts >= MAX_WRAP_ATTEMPTS) return false
  if (startGen !== undefined && latch.generation !== startGen) return false
  return true
}

async function handleSubmissionFailure($, attemptGen, attemptId, errorMsg) {
  if (!latch.isSessionActive || latch.generation !== attemptGen || attemptId !== latch.activeAttemptId) return
  $.ui.log('could not run ' + promptLabel() + ': ' + errorMsg)
  const errNow = await readClockIfAble($)
  if (!latch.isSessionActive || latch.generation !== attemptGen || attemptId !== latch.activeAttemptId) return
  latch.wrapAttempts++
  noteActivity(errNow)
  latch.isWrapSubmitted = false
  latch.isWrapInFlight = false
  latch.isWrapDone = false
  latch.hasWrapRun = false
  latch.isManualWrapPending = false
  latch.activeAttemptId = 0
}

async function tick($) {
  if (!latch.isSessionActive) return
  const startGen = latch.generation
  // Read on every tick, eligible or not: it starts a deadline left pending
  // by a failed read. A refused read skips this tick; the next one reads again.
  let now
  try {
    now = await readClock($)
  } catch {
    return
  }
  if (!isEligible(startGen)) return
  if (now - latch.lastActivityAt < latch.idleMs) return

  const tokens = await contextTokens($)
  if (!isEligible(startGen)) return
  if (tokens < latch.minTokens) return

  const nowAfter = await readClock($)
  if (!isEligible(startGen)) return
  if (nowAfter - latch.lastActivityAt < latch.idleMs) return

  latch.isWrapSubmitted = true
  latch.isWrapInFlight = true
  const attemptGen = latch.generation
  const attemptId = ++latch.wrapAttemptSeq
  latch.activeAttemptId = attemptId
  latch.attemptPrompt = latch.prompt
  latch.hasWrapRun = false
  $.ui.log('idle for ' + Math.round(latch.idleMs / 60000) + ' min with ' + tokens + ' context tokens: running ' + promptLabel())

  // Resolves when the queued run finishes; catch transient submission failure or drop
  submitPrompt($)
    .then(async (result) => {
      if (isPromptDropped(result)) {
        const reason = result.drop
        await handleSubmissionFailure($, attemptGen, attemptId, 'prompt dropped: ' + reason)
      }
    })
    .catch(async (error) => {
      await handleSubmissionFailure(
        $,
        attemptGen,
        attemptId,
        error && error.message ? error.message : String(error)
      )
    })
}

// A reload is the same session: the start re-reads the settings, restores
// what a fresh copy of the mod does not know, and arms the idle check. It
// resets nothing, since this copy's latch already holds the session (a
// fresh copy starts from the defaults). A start after a session end begins a
// new session: it resets first, and reads the store unless this is an in-REPL
// /resume, which clears the ended conversation's stored state instead. Either
// way it runs behind the start gate.
export function onSessionStart($, e, options) {
  const previous = latch.ready
  let open = null
  const gate = new Promise((resolve) => { open = resolve })
  latch.ready = gate
  return (async () => {
    try {
      // One start at a time: one that arrives while another runs goes after it
      if (previous) await whenStarted(previous)
      await startSession($, e, options)
    } finally {
      if (latch.ready === gate) latch.ready = null
      open()
    }
  })()
}

async function startSession($, e, options) {
  // Read before any await: a start that finds this copy's session already
  // active, with no end in between, is a reload of the same copy, and the
  // idle deadline it holds is still the true one.
  const isSameCopyReload = latch.isSessionActive && !latch.hasSessionEnded
  if (latch.hasSessionEnded) {
    latch.hasSessionEnded = false
    await resetForNewSession()
  }
  await readSettings($, options ?? {}, DEFAULT_PROMPT)
  if (e.isResume) {
    $.ui.status(undefined)
    await persist($)
  } else {
    await restore($)
  }
  // Armed whether or not the read succeeds: a refused one leaves the deadline pending
  const now = await readClockIfAble($)
  latch.isSessionActive = true
  latch.isInteractive = e.isInteractive === true
  // A first start of this copy or a new session starts the idle clock, but
  // that is not new activity: an idle prompt still being handed on keeps its
  // attempt, so its refusal is still handled. A reload moves nothing: this
  // copy already knows when the owner last acted.
  if (!isSameCopyReload) setActivityTime(now)
  // The running timer keeps its phase, so a reload does not postpone a tick
  if (isSameCopyReload && latch.timer) return
  if (latch.timer) latch.timer.cancel()
  latch.timer = $.clock.every(TICK_MS, () => tick($))
}

// The owner is back. Everything it changes happens as the prompt or command
// is delivered, before the clock read: the wrap state resets, its save starts
// (not awaited: a slow store must not hold back the owner), and the old idle
// deadline goes, so a tick during the read cannot wrap on it. The new
// deadline waits for the read, unless a newer event recorded its own first;
// a refused read leaves it pending until the next reading.
async function noteOwnerActivity($) {
  dropDeadline()
  latch.generation++
  const generation = latch.generation
  resetForUser()
  $.ui.status(undefined)
  persist($)
  const now = await readClockIfAble($)
  if (latch.generation === generation) setActivityTime(now)
}

// The caller has waited at the start gate.
export async function onPromptSubmit($, e, next) {
  if (e.agentId) return next(e)
  const isFromMod = latch.pendingModSubmission && isModPrompt(e.text)
  if (isFromMod) {
    latch.pendingModSubmission = false
    return next(e)
  }
  // A background task reporting in while the wrap runs, or after it finished,
  // is not the owner asking for more: the wrap state stands. The turn it
  // starts still ends at turn.complete, which records the activity.
  if (isEnginePrompt(e) && (latch.isWrapInFlight || latch.isManualWrapPending || latch.isWrapDone)) {
    const result = await next(e)
    if (!isPromptDropped(result)) latch.isBusy = true
    return result
  }
  await noteOwnerActivity($)
  const result = await next(e)
  // Acceptance starts unfinished work regardless of newer submission attempts.
  // Refusals cannot clear it; only main-loop completion ends the busy interval.
  if (!isPromptDropped(result)) latch.isBusy = true
  return result
}

export async function onCommandRun($, e, next) {
  if (e.agentId || EXIT_COMMANDS.includes(e.command)) return next(e)
  if (latch.ready) await whenStarted()
  const isFromMod = latch.pendingModSubmission && isModCommand(e)
  if (isFromMod) {
    latch.pendingModSubmission = false
    return next(e)
  }
  await noteOwnerActivity($)
  return next(e)
}

// The wrap skill expanding on the main loop. During the mod's own turn, the
// model chose to wrap rather than resume. Outside it, the owner (or the
// model) is wrapping the session by hand: once that turn completes without
// aborting, it reaches the same done state so the idle check stops re-firing.
export async function onSkillPrompt($, e, next) {
  if (!e.agentId && latch.ready) await whenStarted()
  const isMainLoop = !e.agentId && latch.isSessionActive && latch.isInteractive && !latch.isDisabled
  const isIdleAttempt = isMainLoop && latch.isWrapInFlight && latch.activeAttemptId > 0
  const isManualWrap = isMainLoop && !latch.isWrapInFlight
  const attemptId = latch.activeAttemptId
  const attemptGen = latch.generation
  // Latched only once the expansion beneath succeeded for this same idle
  // attempt or user turn: a rejected or stale delivery is not a wrap.
  const result = await next(e)
  if (isPromptDropped(result)) return result
  if (
    isIdleAttempt &&
    latch.isSessionActive &&
    latch.isWrapInFlight &&
    latch.activeAttemptId === attemptId &&
    latch.generation === attemptGen
  ) {
    latch.hasWrapRun = true
  } else if (isManualWrap && latch.isSessionActive && !latch.isWrapInFlight && latch.generation === attemptGen) {
    latch.isManualWrapPending = true
  }
  return result
}

export async function onTurnStart($, e, next) {
  if (e.agentId) return next(e)
  if (latch.ready) await whenStarted()
  if (!latch.isSessionActive) return next(e)
  latch.isBusy = true
  return next(e)
}

// Everything a turn's end decides is decided in one synchronous step as it is
// delivered, and saved at once: an exit, a compaction or a prompt that comes
// while its clock read is pending sees the outcome, and so does the store.
// Only the new idle deadline waits for the read.
export async function onTurnComplete($, e, next) {
  if (e.agentId) return next(e)
  if (latch.ready) await whenStarted()
  if (!latch.isSessionActive) return next(e)
  latch.isBusy = false
  latch.turnsCompleted++
  // The turn's end is activity. Its deadline replaces one that may have
  // passed while the turn ran, so there is none until the read below: a tick
  // during the read does not fire on the old one.
  dropDeadline()
  latch.generation++
  const generation = latch.generation
  settleTurnOutcome($, e)
  // Started, not awaited: saved before the read, so an exit right after keeps it
  persist($)
  const now = await readClockIfAble($)
  // A newer prompt or command during the read recorded fresher activity
  if (latch.generation === generation) setActivityTime(now)
  await persist($)
  return next(e)
}

function settleTurnOutcome($, e) {
  if (latch.isWrapInFlight) {
    latch.isWrapInFlight = false
    latch.isManualWrapPending = false
    latch.activeAttemptId = 0
    const didWrap = latch.hasWrapRun || !isOutcomeDecidedByModel() || endsWithClosingSentinel(e.answer)
    latch.hasWrapRun = false
    if (e.isAborted) {
      latch.isWrapSubmitted = false
      latch.isWrapDone = false
      latch.wrapAttempts++
    } else if (didWrap) {
      latch.isWrapDone = true
      latch.wrapAttempts = 0
      $.ui.status('wrapped while idle; read the summary above, then /exit')
    } else if (typeof e.answer === 'string' && e.answer.trim() === ALREADY_WRAPPED_REPLY) {
      // The model says an earlier wrap still stands (one this module did not
      // see, such as after a new process like `claude --resume`, or a failed
      // state read): done, not a resume to count and retry.
      latch.isWrapDone = true
      latch.wrapAttempts = 0
      $.ui.status(undefined)
      $.ui.log('the session is already wrapped; the idle check stays off until the next prompt')
    } else {
      // Resumed unfinished work instead: arm again for the next idle stretch,
      // counted against the attempt cap so a session cannot resume forever.
      latch.isWrapSubmitted = false
      latch.isWrapDone = false
      latch.wrapAttempts++
      $.ui.status('idle check resumed unfinished work; it wraps on the next idle stretch')
    }
  } else if (latch.isManualWrapPending || endsWithClosingSentinel(e.answer)) {
    // The wrap skill expanded during this turn, or the answer ends in the
    // skill's closing sentinel: a wrap run from a skill already in context
    // raises no skill.prompt, so the sentinel is its only evidence.
    latch.isManualWrapPending = false
    if (e.isAborted) {
      latch.isWrapSubmitted = false
      latch.isWrapDone = false
    } else if (latch.isSessionActive && latch.isInteractive && !latch.isDisabled) {
      latch.isWrapSubmitted = true
      latch.isWrapDone = true
      latch.wrapAttempts = 0
      // The owner wrapped on purpose, so nothing is wrong: one dim transcript
      // line says the idle check stood down, and no status line is pinned,
      // since the engine draws a pinned status as a warning.
      $.ui.log('the session is already wrapped; the idle check stays off until the next prompt')
    }
  }
}

// The armed state lives in the prompt footer's mode labels; the status line
// is kept for the outcome alone, once the idle turn has run.
export async function onSessionModeRender($, e, next) {
  if (!latch.isSessionActive || !latch.isInteractive || latch.isDisabled) return next(e)
  const modes = e.props.modes ?? []
  if (modes.includes(MODE_LABEL)) return next(e)
  return next({ ...e, props: { ...e.props, modes: [...modes, MODE_LABEL] } })
}

export async function onSessionCompact($, e, next) {
  if (!e.agentId && latch.ready) await whenStarted()
  if (e.agentId || e.trigger === 'manual' || !latch.isInteractive || latch.isDisabled || !latch.isSessionActive) {
    return next(e)
  }
  if (latch.isBusy || latch.isWrapInFlight || latch.isManualWrapPending) {
    return next(e)
  }
  if (latch.isWrapDone) {
    return { skip: 'wrap: the session was wrapped instead of compacted' }
  }
  if ((await idleFor($)) >= latch.idleMs) {
    return { skip: 'wrap: wrapping the idle session instead of compacting it' }
  }
  return next(e)
}

// Any session end, a /clear included, stops the idle check and ends an
// attempt still running; a finished wrap stands. The engine raises no
// session.start after a /clear, so the mod stays off until the next start,
// normally the next process. A /resume raises none either, so the caller
// starts the resumed conversation itself. The caller has waited at the start gate.
export function onSessionEnd() {
  latch.generation++
  latch.pendingModSubmission = false
  latch.isBusy = false
  latch.isManualWrapPending = false
  latch.isWrapInFlight = false
  latch.hasWrapRun = false
  latch.isWrapSubmitted = latch.isWrapDone
  latch.activeAttemptId = 0
  latch.isSessionActive = false
  // The next start is a new session; its reset waits for it, so the exit
  // reminder and the ended session's stored state stand until then
  latch.hasSessionEnded = true
  if (latch.timer) latch.timer.cancel()
  latch.timer = null
}
