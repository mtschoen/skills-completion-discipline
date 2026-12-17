// The context nudge: when the context has grown large, one soft note asking the
// model to chain through the wrap skill at a natural stopping point; one more,
// once the context reaches 300K, telling it to wrap now. Each is sent once per
// session, beside the next prompt or the next tool result, whichever comes
// first, so one long turn cannot pass both marks unseen. Both stages are
// intended behavior the owner relies on (owner rulings 2026-12-16 and
// 2026-12-17; see AGENTS.md). It never runs the wrap itself.

import { latch, isWrapActive, isPromptDropped, persist } from './latch.js'

// Where the soft note gives way to the instruction to wrap now
const WRAP_NOW_TOKENS = 300000

// 'ceiling' once the context is past the wrap-now mark, 'threshold' before it
export function nudgeText(tokens, stage = 'threshold') {
  const usedThousands = Math.round(tokens / 1000)
  const wrapNowThousands = WRAP_NOW_TOKENS / 1000
  if (stage === 'ceiling') {
    return (
      'This session is around ' + usedThousands + 'K tokens of context, past the ' +
      wrapNowThousands + 'K mark. Wrap now. Start no new work. Hand running lanes over. ' +
      'Run the wrap skill in chain mode: wrap with a handoff and continue in a ' +
      'fresh background session. Skip this only if a wrap or chain already ' +
      'happened or the owner declined this session.'
    )
  }
  return (
    'This session is around ' + usedThousands + 'K tokens of context. Model recall ' +
    'degrades as the window fills, and every turn re-reads the full ' +
    'context, so past ~' + wrapNowThousands + 'K it is usually worth winding ' +
    'down. This is a soft signal: do not interrupt in-progress work. ' +
    'Once the current ask or plan task reaches a natural stopping point, ' +
    'run the wrap skill in chain mode: wrap with a handoff and continue ' +
    'in a fresh background session. If work genuinely needs to keep going ' +
    'long, keep going; there is no hard ceiling. Skip this if a wrap or ' +
    'chain already happened or the owner declined this session.'
  )
}

// The nudge's reader is the agent, not the owner: it tells the agent to wrap on
// its own. Engine-queued and meta prompts (a background-task notification, for
// one) therefore count as carriers on purpose. In an unattended session or a
// mid-task chain link the owner may never type a prompt, so such a prompt can
// be the only one that arrives. Do not make this wait for an owner-typed
// prompt (owner ruling 2026-11-28, issue 81; see AGENTS.md).
function isNudgeable(e) {
  if (e.agentId) return false
  if (!latch.isSessionActive || !latch.isInteractive || latch.isDisabled) return false
  if (latch.isCeilingNudgeFired || latch.nudgeReservation || latch.pendingModSubmission) return false
  return !isWrapActive()
}

// The stage this much context calls for, or null when it has been sent. At or
// past 300K only stage two is sent, even when stage one never was.
function stageFor(tokens) {
  if (tokens < latch.nudgeTokens) return null
  if (tokens >= WRAP_NOW_TOKENS) return latch.isCeilingNudgeFired ? null : 'ceiling'
  return latch.isNudgeFired ? null : 'threshold'
}

// Null when the figures cannot be read: the event then goes on without a note
async function readTokens($) {
  try {
    const usage = await $.session.usage()
    return usage?.context?.tokens ?? 0
  } catch {
    return null
  }
}

function markSent($, stage) {
  latch.isNudgeFired = true
  if (stage === 'ceiling') latch.isCeilingNudgeFired = true
  // Started, not awaited: the write never rejects, and a slow store must not
  // hold back the prompt or the tool result
  persist($)
}

// Sits beneath the idle check's prompt handler: `next` is the rest of the chain.
export async function withNudge($, e, next) {
  // A slash command's prompt is not a carrier
  if (e.command || !isNudgeable(e)) return next(e)
  const tokens = await readTokens($)
  const stage = tokens === null ? null : stageFor(tokens)
  // Asked again: the session's state can change during the read
  if (stage === null || !isNudgeable(e)) return next(e)
  // Reserved before the hand-off so an overlapping prompt cannot also carry
  // it. A new session drops the token, so the outcome counts only in this one.
  const reservation = {}
  latch.nudgeReservation = reservation
  let result
  try {
    result = await next({ ...e, context: [...(e.context ?? []), nudgeText(tokens, stage)] })
  } catch (error) {
    release(reservation)
    throw error
  }
  if (isPromptDropped(result)) {
    release(reservation)
    return result
  }
  if (latch.nudgeReservation === reservation) {
    latch.nudgeReservation = null
    markSent($, stage)
  }
  return result
}

function release(reservation) {
  if (latch.nudgeReservation === reservation) latch.nudgeReservation = null
}

// The carrier inside a turn: the note goes after a tool's result, where the
// model reads it before its next step. Nothing is awaited between the last
// check and the mark, so parallel calls cannot both carry it. A denied call has
// nowhere to put a note and leaves it for the next one.
export async function withToolNudge($, e, next) {
  const result = await next(e)
  if (!result || result.deny !== undefined) return result
  if (!isNudgeable(e)) return result
  const tokens = await readTokens($)
  const stage = tokens === null ? null : stageFor(tokens)
  if (stage === null || !isNudgeable(e)) return result
  markSent($, stage)
  return { ...result, context: [...(result.context ?? []), nudgeText(tokens, stage)] }
}
