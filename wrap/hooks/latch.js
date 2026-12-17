// The wrap mod's shared state: what the idle check, the nudge and the exit
// reminder all need to know about this session and its wrap.

const DEFAULT_IDLE_MINUTES = 50
const DEFAULT_MIN_TOKENS = 60000
const DEFAULT_NUDGE_TOKENS = 250000
// Prompts that are not the owner coming back: ones the engine queued on its
// own, a subagent's hand-back and another session's message. They must not
// clear a wrap that is running or done.
const ENGINE_PROMPT_ORIGINS = ['task-notification', 'auto-continuation', 'peer', 'peer-send-message']

export const latch = {
  // Settings for this activation, filled in by readSettings
  idleMs: DEFAULT_IDLE_MINUTES * 60000,
  minTokens: DEFAULT_MIN_TOKENS,
  nudgeTokens: DEFAULT_NUDGE_TOKENS,
  prompt: '',
  isDisabled: false,
  // Session lifecycle and activity
  isSessionActive: false,
  isInteractive: false,
  lastActivityAt: 0,
  // A token, set when an event that sets the idle deadline could not read
  // the clock: the next reading that began after it starts the deadline.
  // Null otherwise; while set, lastActivityAt is Infinity. Not persisted.
  pendingDeadline: null,
  generation: 0,
  isBusy: false,
  turnsCompleted: 0,
  // Wrap state
  isWrapSubmitted: false,
  isWrapInFlight: false,
  isWrapDone: false,
  hasWrapRun: false,
  isManualWrapPending: false,
  wrapAttempts: 0,
  wrapAttemptSeq: 0,
  activeAttemptId: 0,
  // The prompt the latest idle attempt dispatched; not persisted
  attemptPrompt: '',
  pendingModSubmission: false,
  timer: null,
  // Nudge state
  // Stage one (at the threshold) was sent, or stage two superseded it
  isNudgeFired: false,
  // Stage two (past the soft ceiling) was sent
  isCeilingNudgeFired: false,
  // Held while a prompt carrying the nudge is still being accepted; not persisted
  nudgeReservation: null,
  // The start gate: a promise for the whole of the session.start that is
  // running, null when none is. Every other handler waits for it before it
  // reads or writes the latch, so the start's restore is atomic to them.
  ready: null,
  // Set by every session.end, cleared by the next start: that start begins a
  // new session instead of reloading this one
  hasSessionEnded: false,
}

function positiveNumber(text, fallback) {
  const value = Number(text)
  return Number.isFinite(value) && value > 0 ? value : fallback
}

export function isPromptDropped(result) {
  return Boolean(result && typeof result.drop === 'string')
}

// Another plugin's prompt is not the owner either, unless that plugin
// submitted it as the owner's own words.
export function isEnginePrompt(e) {
  const origin = e.origin
  if (origin?.kind === 'plugin') return origin.asUser !== true
  return ENGINE_PROMPT_ORIGINS.includes(origin?.kind)
}

export function isWrapActive() {
  return latch.isWrapDone || latch.isWrapInFlight || latch.isManualWrapPending
}

// The manifest's userConfig values, then environment overrides for tests and
// one-off sessions. Every name is a literal so validate can list them.
// A refused read counts as unset, so the manifest value or the default
// applies; one line says so.
export async function readSettings($, options, defaultPrompt) {
  let failure = null
  const settle = async (reading) => {
    try {
      return await reading
    } catch (error) {
      failure = failure ?? error
      return undefined
    }
  }
  const envIdle = await settle($.env.get('WRAP_MOD_IDLE_MINUTES'))
  const envTokens = await settle($.env.get('WRAP_MOD_MIN_TOKENS'))
  const envNudge = await settle($.env.get('WRAP_MOD_NUDGE_TOKENS'))
  const envPrompt = await settle($.env.get('WRAP_MOD_PROMPT'))
  const envDisabled = await settle($.env.get('WRAP_MOD_DISABLED'))
  if (failure) $.ui.log('could not read the settings; using the configured values and defaults: ' + describe(failure))
  latch.idleMs = positiveNumber(envIdle ?? options.idleMinutes, DEFAULT_IDLE_MINUTES) * 60000
  latch.minTokens = positiveNumber(envTokens ?? options.minTokens, DEFAULT_MIN_TOKENS)
  latch.nudgeTokens = positiveNumber(envNudge ?? options.nudgeTokens, DEFAULT_NUDGE_TOKENS)
  latch.prompt = (envPrompt ?? options.prompt ?? defaultPrompt).trim() || defaultPrompt
  latch.isDisabled = envDisabled === '1' || envDisabled === 'true'
}

// Resolves once the start that was running when it was called has finished;
// a start that begins later is not waited for, so events keep their order.
// Never rejects: a gate that fails lets the event through.
export async function whenStarted(ready = latch.ready) {
  try {
    await ready
  } catch {
    // Fail open: the event goes on as if no start were running
  }
}

// Every clock read the mod makes goes through here. A read that began after
// a failed deadline read, while that deadline is still the pending one,
// starts it: never early, since a read that began before the failure carries
// an older time, and normally the next minute tick does it.
export async function readClock($) {
  const pending = latch.pendingDeadline
  const now = await $.clock.now()
  if (pending !== null && latch.pendingDeadline === pending) {
    latch.pendingDeadline = null
    latch.lastActivityAt = now
  }
  return now
}

// For an event that sets the idle deadline: undefined when the read fails
export async function readClockIfAble($) {
  try {
    return await readClock($)
  } catch (error) {
    $.ui.log('could not read the clock; the idle deadline starts at the next reading: ' + describe(error))
    return undefined
  }
}

// An event that sets the idle deadline drops the old one as it is delivered:
// none, not even a pending one, until its own read sets it
export function dropDeadline() {
  latch.lastActivityAt = Infinity
  latch.pendingDeadline = null
}

// The idle deadline from a reading, or pending when the read failed. The
// pending token is new, so only reads that begin from here on can start it.
export function setActivityTime(now) {
  if (now === undefined) {
    latch.lastActivityAt = Infinity
    latch.pendingDeadline = {}
    return
  }
  latch.lastActivityAt = now
  latch.pendingDeadline = null
}

export function noteActivity(now) {
  setActivityTime(now)
  latch.generation++
}

export function resetForUser() {
  latch.isWrapSubmitted = false
  latch.isWrapInFlight = false
  latch.isWrapDone = false
  latch.hasWrapRun = false
  latch.isManualWrapPending = false
  latch.wrapAttempts = 0
  latch.activeAttemptId = 0
}

// The values a reload must not forget: outcomes, never work in flight. An
// attempt still running (submitted, busy, pending) lives only in the copy that
// started it; a fresh copy restoring it would have nothing to finish it.
// `lastPersisted` is what this copy last saved or read.
let lastPersisted = ''

function snapshot() {
  return {
    isWrapDone: latch.isWrapDone,
    turnsCompleted: latch.turnsCompleted,
    isNudgeFired: latch.isNudgeFired,
    // Written only once true, so a store from before stage two reads as not sent
    ...(latch.isCeilingNudgeFired ? { isCeilingNudgeFired: true } : {}),
  }
}

function describe(error) {
  return error && error.message ? error.message : String(error)
}

// The one writer. At most one $.state.set is in flight, so the store sees the
// writes in order, and every write is followed by a fresh read of the latch:
// the latest state always wins, including a change made mid-write.
// `isDraining` is cleared in the same synchronous step as the last look at the
// latch, so a persist made after that look starts a new drain instead of
// joining one that has nothing left to write.
let isDraining = false
let draining = null

async function drain($) {
  try {
    // The snapshot whose write just failed: not retried until the next persist,
    // unless the latch changed meanwhile, so a failing store cannot spin this loop.
    let failed = ''
    for (;;) {
      const value = snapshot()
      const serialized = JSON.stringify(value)
      if (serialized === lastPersisted || serialized === failed) return
      try {
        await $.state.set({ plugin: 'wrap', key: 'session' }, value)
        lastPersisted = serialized
        failed = ''
      } catch (error) {
        failed = serialized
        $.ui.log('could not save wrap state: ' + describe(error))
      }
    }
  } finally {
    isDraining = false
  }
}

// Losing state is not fatal: the mod falls back to a session that starts fresh.
// A failure is logged once per failed write and never thrown into the event.
// A call made while the writer runs joins it and resolves once the store holds
// the state that was current when the writer finished.
export function persist($) {
  if (!isDraining) {
    isDraining = true
    draining = drain($)
  }
  return draining
}

// Resolves once no write is in flight, including one started while it waited.
async function settleWrites() {
  while (isDraining) await draining
}

// A start after a session end in this same copy: the ended session's state
// is dropped, and the store is applied again as a fresh copy would. Waits for
// the writer first, so no write in flight can mark the store as synced after.
export async function resetForNewSession() {
  await settleWrites()
  resetForUser()
  latch.isBusy = false
  latch.turnsCompleted = 0
  latch.isNudgeFired = false
  latch.isCeilingNudgeFired = false
  latch.nudgeReservation = null
  latch.pendingModSubmission = false
  latch.wrapAttemptSeq = 0
  lastPersisted = ''
}

// What a fresh copy of the mod does not know yet. The store is applied only
// while this copy has never written or read it: after that this copy is its
// only writer, so its latch is at least as new as anything stored, and a
// value read back (perhaps from before a change still being written) would
// only undo newer work.
export async function restore($) {
  // Never read the store under a write in flight: it could return the old value
  await settleWrites()
  try {
    const held = await $.state.get({ plugin: 'wrap', key: 'session' })
    const value = held?.value
    if (!value || typeof value !== 'object') return
    if (lastPersisted !== '') return
    latch.isWrapDone = value.isWrapDone === true
    // Outside a live attempt a wrap counts as submitted exactly when it is
    // done; a stored submission flag (older copies wrote one) is not read
    latch.isWrapSubmitted = latch.isWrapDone || latch.isWrapInFlight
    latch.turnsCompleted = Number.isFinite(value.turnsCompleted) ? value.turnsCompleted : 0
    latch.isNudgeFired = value.isNudgeFired === true
    latch.isCeilingNudgeFired = value.isCeilingNudgeFired === true
    lastPersisted = JSON.stringify(snapshot())
  } catch (error) {
    $.ui.log('could not restore wrap state: ' + describe(error))
  }
}
