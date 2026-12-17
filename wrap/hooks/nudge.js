// The context nudge: when the context has grown large, one soft note beside the
// next prompt asking the model to chain through the wrap skill at a natural
// stopping point; one more, worded as past the soft ceiling, once the context
// reaches 300K. Each is sent once per session. Both stages are intended
// behavior the owner relies on (owner ruling 2026-12-16; see AGENTS.md). It
// never runs the wrap itself.

import { latch, isWrapActive, isPromptDropped, persist } from './latch.js'

// The figure the text points at; past here a wrap is overdue.
const SOFT_CEILING_TOKENS = 300000

// 'ceiling' once the context is past the soft ceiling, 'threshold' before it
export function nudgeText(tokens, stage = 'threshold') {
  const usedThousands = Math.round(tokens / 1000)
  const ceilingThousands = SOFT_CEILING_TOKENS / 1000
  const lead =
    stage === 'ceiling'
      ? 'This session is around ' + usedThousands + 'K tokens of context, past the ' +
        '~' + ceilingThousands + 'K soft ceiling where model recall degrades and every ' +
        'turn re-reads a large prefix.'
      : 'This session is around ' + usedThousands + 'K tokens of context. Model recall ' +
        'degrades as the window fills, and every turn re-reads the full ' +
        'context, so past ~' + ceilingThousands + 'K it is usually worth winding ' +
        'down.'
  return (
    lead +
    ' This is a soft signal: do not interrupt in-progress work. ' +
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
  if (e.agentId || e.command) return false
  if (!latch.isSessionActive || !latch.isInteractive || latch.isDisabled) return false
  if (latch.isCeilingNudgeFired || latch.nudgeReservation || latch.pendingModSubmission) return false
  return !isWrapActive()
}

// The stage this much context calls for, or null when it has been sent. At or
// past the ceiling only stage two is sent, even when stage one never was.
function stageFor(tokens) {
  if (tokens < latch.nudgeTokens) return null
  if (tokens >= SOFT_CEILING_TOKENS) return latch.isCeilingNudgeFired ? null : 'ceiling'
  return latch.isNudgeFired ? null : 'threshold'
}

// Sits beneath the idle check's prompt handler: `next` is the rest of the chain.
export async function withNudge($, e, next) {
  if (!isNudgeable(e)) return next(e)
  let usage
  try {
    usage = await $.session.usage()
  } catch {
    return next(e)
  }
  const tokens = usage?.context?.tokens ?? 0
  const stage = stageFor(tokens)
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
    latch.isNudgeFired = true
    if (stage === 'ceiling') latch.isCeilingNudgeFired = true
    // Started, not awaited: the write never rejects, and a slow store must not
    // hold back the prompt's acceptance
    persist($)
  }
  return result
}

function release(reservation) {
  if (latch.nudgeReservation === reservation) latch.nudgeReservation = null
}
