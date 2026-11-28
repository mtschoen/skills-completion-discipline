// The context nudge: once per session, when the context has grown large, one
// soft note beside the next prompt asking the model to chain through the wrap
// skill at a natural stopping point. It never runs the wrap itself.

import { latch, isWrapActive, isPromptDropped, persist } from './latch.js'

// The figure the text points at; past here a wrap is overdue.
const SOFT_CEILING_TOKENS = 300000

export function nudgeText(tokens) {
  const usedThousands = Math.round(tokens / 1000)
  const ceilingThousands = SOFT_CEILING_TOKENS / 1000
  return (
    'This session is around ' + usedThousands + 'K tokens of context. Model recall ' +
    'degrades as the window fills, and every turn re-reads the full ' +
    'context, so past ~' + ceilingThousands + 'K it is usually worth winding ' +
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
  if (e.agentId || e.command) return false
  if (!latch.isSessionActive || !latch.isInteractive || latch.isDisabled) return false
  if (latch.isNudgeFired || latch.nudgeReservation || latch.pendingModSubmission) return false
  return !isWrapActive()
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
  if (tokens < latch.nudgeTokens || !isNudgeable(e)) return next(e)
  // Reserved before the hand-off so an overlapping prompt cannot also carry
  // it. A new session drops the token, so the outcome counts only in this one.
  const reservation = {}
  latch.nudgeReservation = reservation
  let result
  try {
    result = await next({ ...e, context: [...(e.context ?? []), nudgeText(tokens)] })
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
    // Started, not awaited: the write never rejects, and a slow store must not
    // hold back the prompt's acceptance
    persist($)
  }
  return result
}

function release(reservation) {
  if (latch.nudgeReservation === reservation) latch.nudgeReservation = null
}
