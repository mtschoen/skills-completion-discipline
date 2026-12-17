// wrap mod: the idle check, the context nudge and the exit reminder for the
// wrap skill this directory also holds. Each lives in its own file; this one
// only says which handler answers which event.

import {
  onSessionStart,
  onSessionEnd,
  onPromptSubmit,
  onCommandRun,
  onSkillPrompt,
  onTurnStart,
  onTurnComplete,
  onSessionCompact,
  onSessionModeRender,
} from './idle.js'
import { withNudge, withToolNudge } from './nudge.js'
import { latch, whenStarted } from './latch.js'
import { shouldRemind, printReminder } from './exit-reminder.js'

export function register(on, options) {
  on('session.start', async ($, e, next) => {
    await onSessionStart($, e, options)
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    // A start still running would otherwise resume after this end and re-arm
    if (latch.ready) await whenStarted()
    const isReminderDue = shouldRemind(e)
    const wasInteractive = latch.isInteractive
    onSessionEnd()
    if (isReminderDue) await printReminder($, e)
    // An in-REPL /resume ends the session and raises no session.start for the
    // resumed conversation, so the mod starts it itself, as a new session
    if (e.reason === 'resume') await onSessionStart($, { isInteractive: wasInteractive, isResume: true }, options)
    return next(e)
  }).catch(async ($, e, next) => next(e))

  // Both layers run behind the start gate, which hands events on in the order they came
  on('prompt.submit', async ($, e, next) => {
    if (!e.agentId && latch.ready) await whenStarted()
    return onPromptSubmit($, e, (inner) => withNudge($, inner, next))
  }).catch(async ($, e, next) => next(e))

  // A failure here never reruns the tool: `next` answers with the result it has
  on('tool.call', withToolNudge).catch(async ($, e, next) => next(e))

  on('command.run', onCommandRun).catch(async ($, e, next) => next(e))

  on('skill.prompt', { skill: 'wrap' }, onSkillPrompt)

  on('turn.start', onTurnStart)

  on('turn.complete', onTurnComplete)

  on('session.compact', onSessionCompact).catch(async ($, e, next) => next(e))

  on('ui.render', { component: 'SessionMode' }, onSessionModeRender)
}
