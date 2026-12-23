// Kept together so lifecycle race cases share the same mock-clock hook harness.
import { expect, test } from 'claude-code/testing'

import { start, startTurn, completeTurn, completeWrapTurn, runWrapSkill, holdPoint, TICK_MS, FIFTY_MINUTES, TEN_MINUTES, ONE_MESSAGE, WRAP_COMMAND } from './harness'

for (const tc of [
  { id: 'baseline' },
  { id: 'deferred-usage-activity' },
  { id: 'deferred-usage-session-end' },
  { id: 'overlapping-deferred-ticks' },
  { id: 'rejected-slash-command' },
  { id: 'rejected-slash-command-recovery-overlap' },
  { id: 'rejected-plain-prompt-empty', dropReason: '' },
  { id: 'rejected-plain-prompt-nonempty', dropReason: 'prompt refused by hook' },
]) {
  test(`runs the wrap once the session has idled past the threshold [${tc.id}]`, async ($, on) => {
    if (tc.id === 'baseline') {
      const { clock, ran, logged } = await start($, on)
      await clock.advance(FIFTY_MINUTES - TICK_MS)
      expect(ran).toEqual([])
      await clock.advance(TICK_MS)
      expect(ran).toEqual(['/wrap --fast'])
      expect(logged.length).toBe(1)
      // Later ticks do not run a second wrap
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
    } else if (tc.id === 'deferred-usage-activity') {
      // Only the tick's usage read is deferred; the prompt hook reads usage too (the nudge).
      const usage = { value: { context: { tokens: 150000, window: 1000000, percent: 15 }, rateLimits: [] } }
      let resolveUsage: any = null
      const { clock, ran } = await start($, on, {
        onUsage: () => {
          if (resolveUsage) return usage
          return new Promise((resolve) => {
            resolveUsage = resolve
          })
        },
      })
      await clock.advance(FIFTY_MINUTES)
      // Activity arrives while usage read is deferred
      await $.prompt.submit({ text: 'user is back', wait: false })
      resolveUsage(usage)
      await clock.advance(TICK_MS)
      expect(ran).toEqual([])
    } else if (tc.id === 'deferred-usage-session-end') {
      let finalClockCount = 0
      let deferFinalClock: any = null
      const { clock, ran } = await start($, on, {
        onClockNow: (nowMs: number) => {
          if (nowMs >= FIFTY_MINUTES) {
            finalClockCount++
            // The tick at 50 min calls clock.now() twice:
            // 1. tick start (now = await $.clock.now())
            // 2. final clock read (nowAfter = await $.clock.now())
            if (finalClockCount === 2) {
              return new Promise((resolve) => {
                deferFinalClock = resolve
              })
            }
          }
        },
      })
      await clock.advance(FIFTY_MINUTES)
      expect(deferFinalClock).not.toBeNull()
      // Session ends while the final clock read is pending
      await $.session.end({ sessionId: 'abc123' })
      deferFinalClock()
      await clock.advance(TICK_MS)
      expect(ran).toEqual([])
    } else if (tc.id === 'overlapping-deferred-ticks') {
      let finalClockCount = 0
      let deferFirstTickClock: any = null
      const { clock, ran } = await start($, on, {
        onClockNow: (nowMs: number) => {
          if (nowMs >= FIFTY_MINUTES) {
            finalClockCount++
            // Defer final clock read of the first eligible tick at 50 min
            if (finalClockCount === 2) {
              return new Promise((resolve) => {
                deferFirstTickClock = resolve
              })
            }
          }
        },
      })
      await clock.advance(FIFTY_MINUTES)
      expect(deferFirstTickClock).not.toBeNull()
      // Advance to trigger a second tick while the first tick's final clock read is still pending
      await clock.advance(TICK_MS)
      expect(ran).toEqual(['/wrap --fast'])
      // Now resolve the first tick's final clock read; it must recheck latches and not submit a duplicate
      deferFirstTickClock()
      await clock.advance(TICK_MS)
      expect(ran).toEqual(['/wrap --fast'])
    } else if (tc.id === 'rejected-slash-command') {
      let rejectCommand: any = null
      let shouldReject = true
      const { clock, ran, statuses } = await start($, on, {
        onCommandRun: () => {
          if (shouldReject) {
            shouldReject = false
            return new Promise((_, reject) => {
              rejectCommand = () => reject(new Error('command run failed'))
            })
          }
          return { text: '' }
        },
      })
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      expect(statuses).toEqual([])
      // Compact does not claim the session was wrapped
      expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).not.toEqual({
        skip: 'wrap: the session was wrapped instead of compacted',
      })
      // User resumes with a new prompt while wrap submission is still pending
      await $.prompt.submit({ text: 'user turn while submission pending', wait: false })
      // Now the older submission rejects; stale failure must not clear user's busy state
      expect(rejectCommand).not.toBeNull()
      rejectCommand()
      await clock.advance(TICK_MS)
      // User's turn is unfinished; advancing past threshold must not submit a wrap
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      // User's turn completes
      await completeTurn($)
      // Now idling past threshold submits a new wrap
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
      // Once succeeded, subsequent ticks do not run another wrap
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
    } else if (tc.id === 'rejected-slash-command-recovery-overlap') {
      let clockNowCount = 0
      let deferRecoveryClock: any = null
      const { clock, ran } = await start($, on, {
        onCommandRun: () => {
          return Promise.reject(new Error('command run failed'))
        },
        onClockNow: (nowMs: number) => {
          if (nowMs >= FIFTY_MINUTES && !deferRecoveryClock) {
            clockNowCount++
            // Recovery clock read in handleSubmissionFailure is the 3rd clock.now() at 50 min
            if (clockNowCount === 3) {
              return new Promise((resolve) => {
                deferRecoveryClock = resolve
              })
            }
          }
        },
      })
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      expect(deferRecoveryClock).not.toBeNull()
      // Advance to trigger the next timer tick while recovery clock read is still pending
      await clock.advance(TICK_MS)
      // Must not submit a duplicate attempt while recovery clock read is pending
      expect(ran).toEqual(['/wrap --fast'])
      // Resolve the recovery clock read
      deferRecoveryClock()
      await clock.advance(TICK_MS)
      // Idling past another full threshold retries wrap submission
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
    } else if (tc.id.startsWith('rejected-plain-prompt')) {
      let promptOutcome: 'drop' | 'ok' = 'drop'
      const env = { WRAP_MOD_PROMPT: 'reply with PING' }
      const { clock, submitted } = await start($, on, {
        env,
        onPromptSubmit: ($, e) => {
          if (e.text === 'reply with PING') {
            if (promptOutcome === 'drop') {
              promptOutcome = 'ok'
              return { drop: tc.dropReason }
            }
          }
          return { text: e.text }
        },
      })
      await clock.advance(FIFTY_MINUTES)
      expect(submitted).toEqual(['reply with PING'])
      // Retries after next threshold following explicit prompt refusal
      await clock.advance(FIFTY_MINUTES)
      expect(submitted).toEqual(['reply with PING', 'reply with PING'])
      // Once succeeded, subsequent ticks do not retry
      await clock.advance(FIFTY_MINUTES)
      expect(submitted).toEqual(['reply with PING', 'reply with PING'])
    }
  })
}

for (const tc of [
  { id: 'empty-drop', kind: 'drop' as const, dropReason: '' },
  { id: 'nonempty-drop', kind: 'drop' as const, dropReason: 'refused by hook' },
  { id: 'rejected-prompt', kind: 'reject' as const, dropReason: '' },
  { id: 'F4-1-newer-drop-before-older-acceptance', kind: 'reverse' as const, dropReason: 'refused' },
  { id: 'F4-2-newer-empty-drop-before-older-acceptance', kind: 'reverse' as const, dropReason: '' },
  { id: 'F4-3-newer-rejection-before-older-acceptance', kind: 'reverse' as const },
  { id: 'F4-4-newer-completion-before-older-acceptance', kind: 'reverse' as const, isAborted: false },
  { id: 'F4-4-newer-abort-before-older-acceptance', kind: 'reverse' as const, isAborted: true },
]) {
  test(`a finished turn resets the idle clock [${tc.id}]`, async ($, on) => {
    if (tc.kind === 'reverse') {
      let acceptOlder: any = null
      const { clock, ran } = await start($, on, {
        onPromptSubmit: ($, e) => {
          if (e.text === 'older prompt') {
            return new Promise((resolve) => { acceptOlder = () => resolve({ text: e.text }) })
          }
          if (tc.dropReason !== undefined) return { drop: tc.dropReason }
          if (tc.isAborted !== undefined) return { text: e.text }
          throw new Error('newer submission rejected')
        },
      })
      const older = $.prompt.submit({ text: 'older prompt', wait: false })
      await $.prompt.submit({ text: 'newer prompt', wait: false }).catch(() => {})
      if (tc.isAborted !== undefined) {
        await $.turn.complete({ turnId: 'newer', answer: '', durationMs: 10,
          isAborted: tc.isAborted, reason: tc.isAborted ? 'aborted' : 'answer', usage: null })
      }
      expect(acceptOlder).not.toBeNull()
      acceptOlder()
      await older
      await clock.advance(FIFTY_MINUTES + TEN_MINUTES)
      expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
      expect(ran).toEqual([])
      await completeTurn($)
      await clock.advance(FIFTY_MINUTES - TICK_MS)
      expect(ran).toEqual([])
      await clock.advance(TICK_MS)
      expect(ran).toEqual(['/wrap --fast'])
      return
    }
    let deferredDropResolve: any = null
    let deferredRejectReject: any = null
    const { clock, ran } = await start($, on, {
      onPromptSubmit: ($, e) => {
        if (e.text === 'refused prompt' || e.text === 'refused while active') {
          return { drop: tc.dropReason }
        }
        if (e.text === 'rejected while active') {
          throw new Error('prompt submission failed')
        }
        if (e.text === 'deferred drop prompt') {
          return new Promise((resolve) => {
            deferredDropResolve = () => resolve({ drop: tc.dropReason })
          })
        }
        if (e.text === 'deferred reject prompt') {
          return new Promise((_, reject) => {
            deferredRejectReject = () => reject(new Error('deferred prompt failed'))
          })
        }
        return { text: e.text }
      },
    })

    if (tc.kind === 'drop') {
      // Refused user prompt does not leave session busy; idles past threshold and wraps
      await $.prompt.submit({ text: 'refused prompt', wait: false })
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      await completeTurn($)

      // Unfinished turn: session remains busy past threshold, no wrap submitted
      await $.prompt.submit({ text: 'long running turn', wait: false })

      // Refusal during an unfinished turn preserves active-turn state
      await $.prompt.submit({ text: 'refused while active', wait: false })
      await clock.advance(FIFTY_MINUTES + TEN_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])

      // Older deferred refusal settling after newer prompt acceptance preserves active-turn state
      const pendingDeferredDrop = $.prompt.submit({ text: 'deferred drop prompt', wait: false })
      await $.prompt.submit({ text: 'newer accepted prompt', wait: false })
      expect(deferredDropResolve).not.toBeNull()
      deferredDropResolve()
      await pendingDeferredDrop

      await clock.advance(FIFTY_MINUTES + TEN_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])

      // Completing the long turn resets idle clock; no wrap reported for this turn
      await completeTurn($)
      expect(ran).toEqual(['/wrap --fast'])

      // A finished turn resets the idle clock
      await clock.advance(FIFTY_MINUTES - TEN_MINUTES)
      await completeTurn($)
      await clock.advance(TEN_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      await clock.advance(FIFTY_MINUTES - TEN_MINUTES)
      expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
    } else {
      // Unfinished turn: session remains busy past threshold
      await $.prompt.submit({ text: 'long running turn', wait: false })

      // Older deferred rejection settling after newer prompt acceptance preserves active-turn state
      const pendingDeferredReject = $.prompt.submit({ text: 'deferred reject prompt', wait: false }).catch(() => {})
      await $.prompt.submit({ text: 'newer accepted prompt', wait: false })
      expect(deferredRejectReject).not.toBeNull()
      deferredRejectReject()
      await pendingDeferredReject

      // Newer turn is still unfinished: no wrap submitted
      await clock.advance(FIFTY_MINUTES + TEN_MINUTES)
      expect(ran).toEqual([])

      // Completing the turn resets idle clock; then idling past threshold wraps
      await completeTurn($)
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])
      await completeTurn($)

      // Start a second active turn and verify rejected submission during active turn preserves busy state
      await $.prompt.submit({ text: 'second running turn', wait: false })
      await $.prompt.submit({ text: 'rejected while active', wait: false }).catch(() => {})

      // Still unfinished: no new wrap submitted past threshold
      await clock.advance(FIFTY_MINUTES + TEN_MINUTES)
      expect(ran).toEqual(['/wrap --fast'])

      // Completing second turn resets idle clock; idling past threshold wraps again
      await completeTurn($)
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
    }
  })
}

test('leaves a small session alone', async ($, on) => {
  const { clock, ran } = await start($, on, { tokens: 20000 })
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual([])
})

test('does nothing in a non-interactive session', async ($, on) => {
  const { clock, ran, statuses, logged } = await start($, on, { isInteractive: false })
  await runWrapSkill($)
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual([])
  expect(statuses).toEqual([])
  expect(logged).toEqual([])
})

test('environment overrides change the delay, threshold, and command', async ($, on) => {
  const env = { WRAP_MOD_IDLE_MINUTES: '2', WRAP_MOD_MIN_TOKENS: '1000', WRAP_MOD_PROMPT: '/wrap' }
  const { clock, ran } = await start($, on, { tokens: 5000, env })
  await clock.advance(2 * 60000)
  expect(ran).toEqual(['/wrap'])
})

test('a prompt without a slash goes to the model as a prompt', async ($, on) => {
  const env = { WRAP_MOD_IDLE_MINUTES: '1', WRAP_MOD_MIN_TOKENS: '1', WRAP_MOD_PROMPT: 'reply with the word PING' }
  const { clock, ran, submitted } = await start($, on, { tokens: 10, env })
  await clock.advance(60000)
  expect(ran).toEqual([])
  expect(submitted).toEqual(['reply with the word PING'])
})

test('WRAP_MOD_DISABLED turns the mod off', async ($, on) => {
  const { clock, ran } = await start($, on, { env: { WRAP_MOD_DISABLED: '1' } })
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual([])
})

test('vetoes automatic compaction of an idle session and lets the rest through', async ($, on) => {
  const { clock } = await start($, on)
  // Active session: the context-window compaction goes ahead
  await clock.advance(TEN_MINUTES)
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })

  // Long active turn: compaction goes ahead even past the threshold
  await $.prompt.submit({ text: 'working on a long task', wait: false })
  await clock.advance(FIFTY_MINUTES)
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
  await completeTurn($)

  // Active wrap: compaction during the wrap turn passes through
  await clock.advance(FIFTY_MINUTES)
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })

  // Idle session after wrap: vetoed
  await completeTurn($)
  const vetoed = await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })
  expect(vetoed.skip).toBeDefined()

  // A manual /compact is always the owner's call
  expect(await $.session.compact({ trigger: 'manual', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
})

test('shows a status line when the wrap turn finishes and re-arms on the next user prompt', async ($, on) => {
  const { clock, ran, statuses } = await start($, on)

  // Unfinished turn does not emit wrap status
  await $.prompt.submit({ text: 'unfinished turn', wait: false })
  await clock.advance(TEN_MINUTES)
  await completeTurn($)
  expect(statuses.some((s) => s?.includes('wrapped while idle'))).toBe(false)

  // Idle session reaches threshold and wrap is submitted
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast'])

  // Aborted wrap completion does not emit successful wrap status and restores retry eligibility
  await $.turn.complete({ turnId: 't-aborted', answer: '', durationMs: 10, isAborted: true, reason: 'aborted', usage: null })
  expect(statuses.some((s) => s?.includes('wrapped while idle'))).toBe(false)

  // Retries after next threshold
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])

  // Successful wrap completion shows status line
  await completeTurn($)
  expect(statuses.length).toBeGreaterThan(0)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)

  // Command-only resumption clears status and re-arms without starting a model turn
  await $.command.run({ command: 'help', args: '' })
  expect(statuses[statuses.length - 1]).toBeUndefined()
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast', '/wrap --fast', '/help', '/wrap --fast'])
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)

  // Prompt resumption clears status and re-arms
  await $.prompt.submit({ text: 'continue with the next issue', wait: false })
  expect(statuses[statuses.length - 1]).toBeUndefined()
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast', '/wrap --fast', '/help', '/wrap --fast', '/wrap --fast'])

  // A slash-command prompt is the wrap itself: its completion counts without
  // the skill signal, and the wrapped session is not prompted again
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual(['/wrap --fast', '/wrap --fast', '/help', '/wrap --fast', '/wrap --fast'])
})

test('the default prompt goes to the model and asks it to resume unfinished work before wrapping', async ($, on) => {
  const { clock, ran, submitted, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([])
  expect(submitted.length).toBe(1)
  expect(submitted[0]).toMatch(/pick up exactly where you left off/)
  expect(submitted[0]).toMatch(/run \/wrap --fast/)

  // The model wrapped: the wrap skill expanded during the turn
  await runWrapSkill($)
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()

  // A wrapped session is not prompted again
  await clock.advance(FIFTY_MINUTES * 2)
  expect(submitted.length).toBe(1)
})

test('a turn that resumed work instead of wrapping arms the next idle stretch', async ($, on) => {
  const { clock, submitted, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)

  // Another skill expanding is not the wrap; the turn ends without one
  await $.skill.prompt({ skill: 'commit', text: 'commit body', frontmatter: {}, source: 'userSettings' })
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
  // Compaction right after the resumed turn is live work, not an idle session
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })

  // The next idle stretch prompts again, and this time the model wraps
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(submitted.length).toBe(1)
  await clock.advance(TICK_MS)
  expect(submitted.length).toBe(2)
  await runWrapSkill($)
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  await clock.advance(FIFTY_MINUTES * 2)
  expect(submitted.length).toBe(2)
})

test('a wrap skill run by a subagent does not count as the session wrapping', async ($, on) => {
  const { clock, submitted, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  await $.skill.prompt({ skill: 'wrap', text: 'wrap skill body', frontmatter: {}, source: 'userSettings', agentId: 'sub-1' })
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(2)
})

test('repeated resumes stop at the attempt cap until the owner prompts again', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  for (let attempt = 1; attempt <= 3; attempt++) {
    await clock.advance(FIFTY_MINUTES)
    expect(submitted.length).toBe(attempt)
    await completeTurn($)
  }
  // Fourth idle stretch: capped
  await clock.advance(FIFTY_MINUTES * 2)
  expect(submitted.length).toBe(3)

  // The owner's own prompt resets the cap
  await $.prompt.submit({ text: 'back at the keyboard', wait: false })
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(5)
  expect(submitted[4]).toMatch(/Idle check from the wrap mod/)
})

const SESSION_MODE = { plugin: 'wrap', component: 'SessionMode', requestId: 'session-mode', props: { modes: ['focus'] } } as const

test('an armed session shows wrap among the footer mode labels, and no status line', async ($, on) => {
  const { statuses } = await start($, on)
  const ui = await $.ui.mount({ ...SESSION_MODE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /wrap/ }))?.text).toBe('focus & wrap')
  await ui.unmount()
  // Nothing pinned under the prompt until the idle turn has run
  expect(statuses.filter((s) => s !== undefined)).toEqual([])
})

test('a disabled or non-interactive session adds no footer label', async ($, on) => {
  const { statuses, logged } = await start($, on, { env: { WRAP_MOD_DISABLED: '1' } })
  const ui = await $.ui.mount({ ...SESSION_MODE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /focus/ }))?.text).toBe('focus')
  await ui.unmount()
  await runWrapSkill($)
  await completeTurn($)
  expect(statuses).toEqual([])
  expect(logged).toEqual([])
})

for (const tc of [
  { id: 'rejected-delivery' },
  { id: 'F2-1-delayed-across-abort' },
  { id: 'F2-2-started-before-idle-attempt' },
  { id: 'F2-3-delayed-across-resumed-completion' },
  { id: 'F2-4-delayed-across-owner-command' },
  { id: 'F2-5-delayed-across-session-restart' },
  { id: 'F2-6-delayed-across-owner-prompt' },
]) {
  test(`a rejected wrap skill delivery is not a wrap [${tc.id}]`, async ($, on) => {
    let resolveSkill: ((value: { text: string }) => void) | null = null
    const { clock, submitted, statuses } = await start($, on, {
      useDefaultPrompt: true,
      onSkillPrompt: ($, e) => {
        if (tc.id === 'rejected-delivery') {
          throw new Error('skill delivery failed')
        }
        return new Promise((resolve) => {
          resolveSkill = () => resolve({ text: e.text })
        })
      },
    })

    if (tc.id === 'rejected-delivery') {
      await clock.advance(FIFTY_MINUTES)
      expect(submitted.length).toBe(1)
      await runWrapSkill($).catch(() => {})
      await completeTurn($)
      expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
      expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
      // The next idle stretch prompts again
      await clock.advance(FIFTY_MINUTES)
      expect(submitted.length).toBe(2)
      return
    }

    let pendingSkill: Promise<any>
    if (tc.id === 'F2-2-started-before-idle-attempt') {
      pendingSkill = runWrapSkill($)
      await clock.advance(FIFTY_MINUTES)
      expect(submitted.length).toBe(1)
    } else {
      await clock.advance(FIFTY_MINUTES)
      expect(submitted.length).toBe(1)
      pendingSkill = runWrapSkill($)
      if (tc.id === 'F2-1-delayed-across-abort') {
        await $.turn.complete({
          turnId: 't-aborted',
          answer: '',
          durationMs: 10,
          isAborted: true,
          reason: 'aborted',
          usage: null,
        })
      } else if (tc.id === 'F2-3-delayed-across-resumed-completion') {
        await completeTurn($)
      } else if (tc.id === 'F2-4-delayed-across-owner-command') {
        await $.command.run({ command: 'help', args: '' })
      } else if (tc.id === 'F2-5-delayed-across-session-restart') {
        await $.session.end({ sessionId: 'abc123' })
        await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
      } else if (tc.id === 'F2-6-delayed-across-owner-prompt') {
        await $.prompt.submit({ text: 'owner follow-up', wait: false })
        await completeTurn($)
      }
      await clock.advance(FIFTY_MINUTES)
    }

    const expectedBeforeRearm =
      tc.id === 'F2-2-started-before-idle-attempt' ? 1 : tc.id === 'F2-6-delayed-across-owner-prompt' ? 3 : 2
    expect(submitted.length).toBe(expectedBeforeRearm)

    expect(resolveSkill).not.toBeNull()
    resolveSkill!({ text: 'wrap skill body' })
    await pendingSkill

    await completeTurn($)
    expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
    expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })

    // The next idle stretch prompts again
    await clock.advance(FIFTY_MINUTES)
    expect(submitted.length).toBe(expectedBeforeRearm + 1)
  })
}

test('a manual wrap on the main loop counts as done, so idle stretches stop prompting', async ($, on) => {
  const { clock, submitted, statuses, logged } = await start($, on, { useDefaultPrompt: true })
  // An aborted manual wrap does not mark the session done or veto compaction
  await runWrapSkill($)
  expect(statuses).toEqual([])
  expect(logged).toEqual([])
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
  await $.turn.complete({ turnId: 't-aborted', answer: '', durationMs: 10, isAborted: true, reason: 'aborted', usage: null })
  expect(statuses).toEqual([])
  expect(logged).toEqual([])
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  await completeTurn($)

  // The owner asked for /wrap and it ran to its end: the session is now done
  const statusesBeforeManualWrap = statuses.length
  await runWrapSkill($)
  await completeWrapTurn($)
  for (let stretch = 0; stretch < 3; stretch++) {
    await clock.advance(FIFTY_MINUTES)
  }
  expect(submitted.length).toBe(1)
  // A manual wrap pins no status line (the engine draws one as a warning);
  // the dim transcript line is the only acknowledgement
  expect(statuses.length).toBe(statusesBeforeManualWrap)
  expect(logged[logged.length - 1]).toMatch(/already wrapped/)
  // Idle compaction is vetoed exactly as after an idle wrap
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()
})

// The model may load the skill mid-task only to read the procedure: the
// expansion alone is not a finished wrap, only the closing sentinel is.
for (const [label, answer] of [
  ['with no closing sentinel', 'Waiting on the lint run; I will report when it ends.'],
  ['with the interrupted sentinel', 'Cancelled.\n\nThat was an interrupted /wrap. The session is NOT in a clean wrap state.'],
] as const) {
  test('a turn that loads the wrap skill and ends ' + label + ' stays armed', async ($, on) => {
    const { clock, submitted, stored } = await start($, on, { useDefaultPrompt: true })
    await $.prompt.submit({ text: 'keep going', wait: false, origin: { kind: 'composer' } })
    await runWrapSkill($)
    await $.turn.complete({ turnId: 't1', answer, durationMs: 10, isAborted: false, reason: 'answer', usage: null })
    expect((stored.get('session') as { isWrapDone: boolean }).isWrapDone).toBe(false)
    expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
    await clock.advance(FIFTY_MINUTES)
    expect(submitted.filter((text) => /Idle check/.test(text)).length).toBe(1)
  })
}

test('a real prompt after a manual wrap re-arms the idle check', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await runWrapSkill($)
  await completeWrapTurn($)
  await clock.advance(FIFTY_MINUTES * 2)
  expect(submitted).toEqual([])

  await $.prompt.submit({ text: 'one more thing', wait: false })
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(2)
  expect(submitted[1]).toMatch(/Idle check from the wrap mod/)
})

test('a manual wrap by a subagent does not latch the done state', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await $.skill.prompt({ skill: 'wrap', text: 'wrap skill body', frontmatter: {}, source: 'userSettings', agentId: 'sub-1' })
  // No turn end: a pending manual wrap would hold the idle check off here
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
})

test('a manual wrap whose skill delivery fails does not latch the done state', async ($, on) => {
  const { clock, submitted } = await start($, on, {
    useDefaultPrompt: true,
    onSkillPrompt: () => {
      throw new Error('skill delivery failed')
    },
  })
  await runWrapSkill($).catch(() => {})
  // No turn end: a pending manual wrap would hold the idle check off here
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
})

const TASK_NOTIFICATION = { text: '<task-notification>done</task-notification>', wait: false, isMeta: true, origin: { kind: 'task-notification' } } as const

test('a background task notification during or after a manual wrap does not forget the wrap', async ($, on) => {
  const { clock, submitted, logged } = await start($, on, { useDefaultPrompt: true })
  await $.prompt.submit({ text: 'wrap it up', wait: false, origin: { kind: 'composer' } })
  await runWrapSkill($)
  // A background command the wrap was waiting on reports into the running turn
  await $.prompt.submit({ ...TASK_NOTIFICATION, turnId: 't1' })
  await completeWrapTurn($)
  expect(logged[logged.length - 1]).toMatch(/already wrapped/)

  // Another one lands after the wrap and gets a turn of its own
  await $.prompt.submit(TASK_NOTIFICATION)
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES * 3)
  expect(submitted.filter((text) => /Idle check/.test(text))).toEqual([])
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()

  // The owner's own prompt still re-arms the check
  await $.prompt.submit({ text: 'one more thing', wait: false, origin: { kind: 'composer' } })
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.filter((text) => /Idle check/.test(text)).length).toBe(1)
})

test('a background task notification during the idle wrap turn does not forget the wrap', async ($, on) => {
  const { clock, submitted, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  await runWrapSkill($)
  await $.prompt.submit({ ...TASK_NOTIFICATION, turnId: 't1' })
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  await clock.advance(FIFTY_MINUTES * 3)
  expect(submitted.filter((text) => /Idle check/.test(text)).length).toBe(1)
})

test('a background task notification in an unwrapped session still counts as activity', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  await $.prompt.submit(TASK_NOTIFICATION)
  await completeTurn($)
  await clock.advance(TICK_MS * 2)
  expect(submitted.filter((text) => /Idle check/.test(text))).toEqual([])
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.filter((text) => /Idle check/.test(text)).length).toBe(1)
})

test('the default idle prompt sends a wait that outlasts its last attempt to a handoff with a resume time', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  expect(submitted[0]).toMatch(/will not end before the last attempt of this idle check/)
  expect(submitted[0]).toMatch(/does not count as being in the middle of something/)
  expect(submitted[0]).toMatch(/handoff that says when to resume/)
})

test('an already-wrapped reply to the idle check stands the check down instead of re-arming it', async ($, on) => {
  const { clock, submitted, statuses, logged } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  expect(submitted[0]).toMatch(/Already wrapped; nothing to do\./)
  await $.turn.complete({ turnId: 't1', answer: 'Already wrapped; nothing to do.', durationMs: 10, isAborted: false, reason: 'answer', usage: null })
  expect(logged[logged.length - 1]).toMatch(/already wrapped/)
  expect(statuses[statuses.length - 1]).toBe(undefined)
  await clock.advance(FIFTY_MINUTES * 3)
  expect(submitted.length).toBe(1)
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()

  await $.prompt.submit({ text: 'one more thing', wait: false })
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(3)
})

function hold() {
  let release: any = null
  let reached: any = null
  const isReached = new Promise((resolve) => { reached = resolve })
  const wait = new Promise((resolve) => { release = resolve })
  return { isReached, wait, reached: () => reached(), release: () => release() }
}

// Holds only the first clock read made after the start.
function holdNextClockRead() {
  const gate = hold()
  let isArmed = false
  return {
    gate,
    arm: () => { isArmed = true },
    onClockNow: async () => {
      if (!isArmed) return
      isArmed = false
      gate.reached()
      await gate.wait
    },
  }
}

// A later session.start is not awaited by the engine, so a session end can
// arrive while it still waits on one of its reads or on a write in flight.
for (const holdAt of ['write', 'settings', 'store'] as const) {
  test('a session end while a reload waits on its ' + holdAt + ' is not undone by the reload', async ($, on) => {
    const held = holdPoint()
    let isHolding = false
    const once = () => {
      if (!isHolding) return
      isHolding = false
      return held.pause()
    }
    const { clock, ran } = await start($, on, {
      onStateSet: holdAt === 'write' ? once : null,
      onEnvGet: holdAt === 'settings' ? once : null,
      onStateGet: holdAt === 'store' ? once : null,
    })
    isHolding = true
    // A write in flight for the reload to wait on
    const prompt = holdAt === 'write' ? $.prompt.submit({ text: 'one', wait: false }) : Promise.resolve()
    if (holdAt === 'write') await held.isReached
    const reload = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
    if (holdAt !== 'write') await held.isReached
    await clock.settle()
    const ended = $.session.end({ reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } })
    await clock.settle()
    held.release()
    await Promise.all([prompt, reload, ended])
    await clock.advance(FIFTY_MINUTES * 2)
    expect(ran).toEqual([])
  })
}

for (const via of ['prompt', 'command'] as const) {
  test('a slow state write does not hold back the owner ' + via, async ($, on) => {
    const write = holdPoint()
    let isHolding = true
    const { clock, ran, submitted, stored } = await start($, on, {
      onStateSet: () => {
        if (!isHolding) return
        isHolding = false
        return write.pause()
      },
    })
    const delivered = via === 'prompt' ? $.prompt.submit({ text: 'one', wait: false }) : $.command.run({ command: 'help', args: '' })
    await write.isReached
    await clock.settle()
    // Handed on while its write still waits for the store
    expect(via === 'prompt' ? submitted : ran).toEqual([via === 'prompt' ? 'one' : '/help'])
    write.release()
    await delivered
    expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 0, isNudgeFired: false })
  })
}

test('an idle prompt refused after a reload is retried on the next idle stretch', async ($, on) => {
  const refusal = holdPoint()
  let isFirst = true
  const { clock, submitted } = await start($, on, {
    env: { WRAP_MOD_PROMPT: 'reply with PING' },
    onPromptSubmit: async ($, e) => {
      if (e.text === 'reply with PING' && isFirst) {
        isFirst = false
        await refusal.pause()
        return { drop: 'refused' }
      }
      return { text: e.text }
    },
  })
  await clock.advance(FIFTY_MINUTES)
  await refusal.isReached
  // A reload while the idle prompt is still being handed on
  await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  refusal.release()
  await clock.settle()
  await clock.advance(FIFTY_MINUTES)
  expect(submitted).toEqual(['reply with PING', 'reply with PING'])
})

// A reload is not activity: the same copy keeps the idle deadline it had
const RELOAD_EVENT = { surface: 'terminal', isInteractive: true, cwd: '/work' }
const FORTY_NINE_MINUTES = 49 * 60000
const FIFTY_FOUR_MINUTES = 54 * 60000

for (const isReloaded of [false, true]) {
  const label = isReloaded ? 'a same-copy reload' : 'no reload (control)'
  test('the idle wrap fires at the original deadline with ' + label, async ($, on) => {
    const { clock, ran } = await start($, on, { tokens: 150000 })
    await clock.advance(FORTY_NINE_MINUTES)
    if (isReloaded) await $.session.start(RELOAD_EVENT)
    expect(ran).toEqual([])
    await clock.advance(TICK_MS)
    expect(ran).toEqual(['/wrap --fast'])
  })

  test('the idle compaction veto holds at minute 54 with ' + label, async ($, on) => {
    const { clock, ran } = await start($, on, { tokens: 59000 })
    await clock.advance(FORTY_NINE_MINUTES)
    if (isReloaded) await $.session.start(RELOAD_EVENT)
    await clock.advance(FIFTY_FOUR_MINUTES - FORTY_NINE_MINUTES)
    expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({
      skip: 'wrap: wrapping the idle session instead of compacting it',
    })
    expect(ran).toEqual([])
  })
}

// An idle turn's outcome is judged by the prompt that was dispatched, not by
// one a reload read since. The control reloads with the prompt unchanged.
for (const isChanged of [false, true]) {
  const label = isChanged ? 'a reload that changes the prompt' : 'a reload that keeps it (control)'
  test('a plain idle prompt that resumed work is not a wrap after ' + label, async ($, on) => {
    let reloadPrompt: string | undefined
    const { clock, submitted, statuses, stored, processRuns } = await start($, on, {
      tokens: 250000,
      useDefaultPrompt: true,
      onEnvGet: (name: string) => (name === 'WRAP_MOD_PROMPT' && reloadPrompt ? { value: reloadPrompt } : undefined),
    })
    await clock.advance(FIFTY_MINUTES)
    expect(submitted.length).toBe(1)
    if (isChanged) reloadPrompt = WRAP_COMMAND
    await $.session.start(RELOAD_EVENT)
    // The model resumed work: no wrap skill expanded during the turn
    await completeTurn($)
    expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
    expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 1, isNudgeFired: false })
    expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
    await $.session.end({ reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } })
    expect(processRuns.length).toBe(1)
  })

  test('an idle wrap command is a wrap after ' + label, async ($, on) => {
    let reloadPrompt: string | undefined
    const { clock, ran, statuses, stored } = await start($, on, {
      tokens: 250000,
      onEnvGet: (name: string) => (name === 'WRAP_MOD_PROMPT' && reloadPrompt ? { value: reloadPrompt } : undefined),
    })
    await clock.advance(FIFTY_MINUTES)
    expect(ran).toEqual([WRAP_COMMAND])
    if (isChanged) reloadPrompt = 'reply with PING'
    await $.session.start(RELOAD_EVENT)
    await completeTurn($)
    expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
    expect(stored.get('session')).toEqual({ isWrapDone: true, turnsCompleted: 1, isNudgeFired: false })
  })
}

test('a first start initializes the idle clock at the start time', async ($, on) => {
  const held = holdPoint()
  let isHolding = true
  const { started, clock, ran } = await start($, on, {
    tokens: 150000,
    deferStart: true,
    onEnvGet: () => {
      if (!isHolding) return
      isHolding = false
      return held.pause()
    },
  })
  await held.isReached
  // Ten minutes pass before the start reads the clock
  await clock.advance(TEN_MINUTES)
  held.release()
  await started
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual([])
  await clock.advance(TICK_MS)
  expect(ran).toEqual(['/wrap --fast'])
})

test('a start after a session end initializes the idle clock', async ($, on) => {
  const { clock, ran } = await start($, on, { tokens: 150000 })
  await clock.advance(FORTY_NINE_MINUTES)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'abc123' })
  await $.session.start(RELOAD_EVENT)
  // Fifty minutes counted from the new start, not the first one
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual([])
  await clock.advance(TICK_MS)
  expect(ran).toEqual(['/wrap --fast'])
})

// The event that ends an idle stretch invalidates the old deadline before it
// reads the clock: a tick that lands during that read must not fire on the
// deadline the event is replacing. The control delivers the same event with
// no read held, and both fire at the new deadline, one tick and no sooner.
for (const isHeld of [false, true]) {
  const label = isHeld ? 'its clock read held' : 'no hold (control)'
  test('a turn completing after a long turn starts the new idle deadline, with ' + label, async ($, on) => {
    const held = holdNextClockRead()
    const { clock, ran } = await start($, on, { tokens: 150000, onClockNow: held.onClockNow })
    await $.prompt.submit({ text: 'long work', wait: false })
    // The turn runs past the prompt's idle deadline; busy, so nothing fires
    await clock.advance(FIFTY_FOUR_MINUTES)
    expect(ran).toEqual([])
    if (isHeld) held.arm()
    const turn = completeTurn($)
    if (isHeld) await held.gate.isReached
    await clock.advance(TICK_MS)
    expect(ran).toEqual([])
    held.gate.release()
    await turn
    // The turn read the clock at minute 54: the new deadline is minute 104
    await clock.advance(FIFTY_MINUTES - 2 * TICK_MS)
    expect(ran).toEqual([])
    await clock.advance(TICK_MS)
    expect(ran).toEqual([WRAP_COMMAND])
  })
}

// A wrap turn's outcome is decided as the turn completes, before its clock
// read: an exit or an automatic compaction that arrives while the read is
// pending, straight after the completion, or queued with it behind a reload,
// sees the finished wrap, and so does the store a later process restores.
const LEAVE = { reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } } as const
const WRAP_DONE_STORED = { isWrapDone: true, turnsCompleted: 1, isNudgeFired: false }

for (const wrapBy of ['idle', 'manual'] as const) {
  for (const ordering of ['held clock read', 'back to back', 'queued behind a reload'] as const) {
    test('an exit after a finished ' + wrapBy + ' wrap says nothing and the wrap is stored [' + ordering + ']', async ($, on) => {
      const held = holdNextClockRead()
      const read = holdPoint()
      let isReadHeld = false
      const { clock, ran, processRuns, stored } = await start($, on, {
        tokens: 150000,
        onClockNow: held.onClockNow,
        onStateGet: () => {
          if (!isReadHeld) return
          isReadHeld = false
          return read.pause()
        },
      })
      if (wrapBy === 'idle') {
        await clock.advance(FIFTY_MINUTES)
        expect(ran).toEqual([WRAP_COMMAND])
      } else {
        await $.prompt.submit({ text: '/wrap', wait: false })
        await runWrapSkill($)
      }
      let reload: Promise<unknown> = Promise.resolve()
      if (ordering === 'queued behind a reload') {
        isReadHeld = true
        reload = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
        await read.isReached
      }
      if (ordering === 'held clock read') held.arm()
      const turn = completeWrapTurn($)
      if (ordering === 'held clock read') await held.gate.isReached
      const ended = $.session.end(LEAVE)
      if (ordering === 'queued behind a reload') {
        await clock.settle()
        read.release()
      }
      if (ordering === 'held clock read') {
        await ended
        // Saved before the read: a teardown right after the exit keeps it
        expect(stored.get('session')).toEqual(WRAP_DONE_STORED)
        held.gate.release()
      }
      await Promise.all([reload, turn, ended])
      expect(processRuns).toEqual([])
      expect(stored.get('session')).toEqual(WRAP_DONE_STORED)
    })
  }
}

test('an automatic compaction while the idle wrap turn reads the clock is vetoed', async ($, on) => {
  const held = holdNextClockRead()
  const { clock, ran } = await start($, on, { tokens: 150000, onClockNow: held.onClockNow })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
  held.arm()
  const turn = completeTurn($)
  await held.gate.isReached
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({
    skip: 'wrap: the session was wrapped instead of compacted',
  })
  held.gate.release()
  await turn
})

for (const via of ['owner prompt', 'task notification'] as const) {
  test('a ' + via + ' while a finished idle wrap turn reads the clock', async ($, on) => {
    const held = holdNextClockRead()
    const { clock, ran, stored, statuses } = await start($, on, { tokens: 150000, onClockNow: held.onClockNow })
    await clock.advance(FIFTY_MINUTES)
    held.arm()
    const turn = completeTurn($)
    await held.gate.isReached
    if (via === 'owner prompt') await $.prompt.submit({ text: 'one more thing', wait: false })
    if (via === 'task notification') await $.prompt.submit(TASK_NOTIFICATION)
    held.gate.release()
    await turn
    if (via === 'task notification') {
      // The wrap stands through the notification
      expect(stored.get('session')).toEqual(WRAP_DONE_STORED)
      expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
    } else {
      // The owner came back: nothing is wrapped
      expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 1, isNudgeFired: false })
      expect(statuses[statuses.length - 1]).toBeUndefined()
    }
    expect(ran).toEqual([WRAP_COMMAND])
  })
}

// A failed clock read leaves the deadline pending: the next reading that
// succeeds (the minute tick reads every minute) starts it, so it is late by at
// most the outage, never early and never absent. A tick during a pending read
// still never fires.
function denyNextClockRead() {
  let isArmed = false
  return {
    arm: () => { isArmed = true },
    onClockNow: () => {
      if (!isArmed) return
      isArmed = false
      return { deny: 'clock unavailable' }
    },
  }
}

for (const tokens of [59000, 150000]) {
  test('a turn completion whose clock read fails keeps an idle deadline [' + tokens + ' tokens]', async ($, on) => {
    const denied = denyNextClockRead()
    const { clock, ran } = await start($, on, { tokens, onClockNow: denied.onClockNow })
    await $.prompt.submit({ text: 'work', wait: false })
    // Busy for ten minutes, then the turn ends and its clock read is refused
    await clock.advance(TEN_MINUTES)
    denied.arm()
    await completeTurn($).catch(() => {})
    if (tokens < 60000) {
      // Fifty-four minutes after the turn, where idle compaction would run
      await clock.advance(FIFTY_FOUR_MINUTES)
      expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({
        skip: 'wrap: wrapping the idle session instead of compacting it',
      })
      expect(ran).toEqual([])
    } else {
      // Fifty minutes from the first reading after the failure, the tick at minute eleven
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual([])
      await clock.advance(TICK_MS)
      expect(ran).toEqual([WRAP_COMMAND])
    }
  })
}

test('a turn completion still reading the clock does not rewind the activity a newer prompt recorded', async ($, on) => {
  const held = holdNextClockRead()
  let isFirst = true
  const { clock, ran } = await start($, on, {
    tokens: 150000,
    onClockNow: held.onClockNow,
    onPromptSubmit: ($, e) => {
      if (isFirst) {
        isFirst = false
        return { text: e.text }
      }
      return { drop: 'refused' }
    },
  })
  await $.prompt.submit({ text: 'work', wait: false })
  await clock.advance(TEN_MINUTES)
  held.arm()
  // The turn reads the clock at minute 10 and holds it
  const turn = completeTurn($)
  await held.gate.isReached
  await clock.advance(TEN_MINUTES)
  // A refused prompt at minute 20 records the newer activity
  await $.prompt.submit({ text: 'new', wait: false })
  held.gate.release()
  await turn
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual([])
  await clock.advance(TICK_MS)
  expect(ran).toEqual([WRAP_COMMAND])
})

// Owner activity takes effect as it is delivered: the wrap state resets and
// the old deadline goes before the prompt or command reads the clock, so a
// tick during the read cannot win, and the new deadline comes from its read.
for (const via of ['prompt', 'command'] as const) {
  for (const isHeld of [false, true]) {
    const label = isHeld ? 'its clock read held' : 'no hold (control)'
    test('an owner ' + via + ' just before the idle deadline is not beaten by the tick, with ' + label, async ($, on) => {
      const held = holdNextClockRead()
      const { clock, ran } = await start($, on, {
        tokens: 150000,
        onClockNow: held.onClockNow,
        // Refused, so no turn runs and the new deadline shows
        onPromptSubmit: () => ({ drop: 'refused' }),
      })
      await clock.advance(FORTY_NINE_MINUTES)
      if (isHeld) held.arm()
      const delivered = via === 'prompt' ? $.prompt.submit({ text: 'back', wait: false }) : $.command.run({ command: 'help', args: '' })
      if (isHeld) await held.gate.isReached
      await clock.advance(TICK_MS)
      expect(ran.filter((command) => command === WRAP_COMMAND)).toEqual([])
      held.gate.release()
      await delivered
      // The read came at minute 49: the new deadline is minute 99
      await clock.advance(FIFTY_MINUTES - 2 * TICK_MS)
      expect(ran.filter((command) => command === WRAP_COMMAND)).toEqual([])
      await clock.advance(TICK_MS)
      expect(ran.filter((command) => command === WRAP_COMMAND)).toEqual([WRAP_COMMAND])
    })
  }

  test('an owner ' + via + ' whose clock read is refused still clears the wrap and sets a deadline', async ($, on) => {
    const denied = denyNextClockRead()
    const { clock, ran, submitted, stored } = await start($, on, {
      tokens: 150000,
      onClockNow: denied.onClockNow,
      onPromptSubmit: ($, e) => (e.text === 'more' ? { drop: 'refused' } : { text: e.text }),
    })
    await $.prompt.submit({ text: '/wrap', wait: false })
    await runWrapSkill($)
    await completeWrapTurn($)
    expect((stored.get('session') as { isWrapDone: boolean }).isWrapDone).toBe(true)
    await clock.advance(TEN_MINUTES)
    denied.arm()
    if (via === 'prompt') await $.prompt.submit({ text: 'more', wait: false })
    else await $.command.run({ command: 'help', args: '' })
    // Passed on, and the owner's return clears the wrap
    expect(via === 'prompt' ? submitted[submitted.length - 1] : ran[ran.length - 1]).toBe(via === 'prompt' ? 'more' : '/help')
    expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 1, isNudgeFired: false })
    // Fifty minutes from the first reading after the failure, the tick at minute eleven
    await clock.advance(FIFTY_MINUTES)
    expect(ran.filter((command) => command === WRAP_COMMAND)).toEqual([])
    await clock.advance(TICK_MS)
    expect(ran.filter((command) => command === WRAP_COMMAND)).toEqual([WRAP_COMMAND])
  })
}

// With no readable clock there is no idle time to compare: the compaction
// goes through, as any fault in the mod lets one through. A wrapped session
// needs no clock, so it is still vetoed.
for (const isWrapped of [false, true]) {
  test('an automatic compaction whose clock read is refused [' + (isWrapped ? 'wrapped' : 'idle') + ']', async ($, on) => {
    const denied = denyNextClockRead()
    const { clock } = await start($, on, { tokens: 59000, onClockNow: denied.onClockNow })
    if (isWrapped) {
      await $.prompt.submit({ text: '/wrap', wait: false })
      await runWrapSkill($)
      await completeWrapTurn($)
    }
    await clock.advance(FIFTY_FOUR_MINUTES)
    denied.arm()
    expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual(
      isWrapped ? { skip: 'wrap: the session was wrapped instead of compacted' } : { messages: ONE_MESSAGE }
    )
  })
}

test('a failed idle submission whose recovery clock read is refused is still retried', async ($, on) => {
  let readsAtDeadline = 0
  const { clock, ran } = await start($, on, {
    onCommandRun: () => Promise.reject(new Error('command run failed')),
    onClockNow: (nowMs: number) => {
      if (nowMs !== FIFTY_MINUTES) return
      readsAtDeadline++
      // The tick reads twice, then the failure handler reads the third time
      if (readsAtDeadline === 3) return { deny: 'clock unavailable' }
    },
  })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
  await clock.settle()
  // Retried fifty minutes after the tick at minute 51 read the clock
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
  await clock.advance(TICK_MS)
  expect(ran).toEqual([WRAP_COMMAND, WRAP_COMMAND])
})

// A clock outage: fine up to minute 10, refused until minute 41, with the
// owner's prompt and its turn at minute 40. The deadline waits for the first
// reading after the outage, the tick at minute 41, instead of counting from
// the last reading before it.
for (const hasOutage of [false, true]) {
  test('a clock outage delays the idle deadline instead of advancing it [' + (hasOutage ? 'outage' : 'control') + ']', async ($, on) => {
    const FORTY_MINUTES = 40 * 60000
    const FORTY_ONE_MINUTES = 41 * 60000
    const { clock, ran } = await start($, on, {
      tokens: 150000,
      onClockNow: (nowMs: number) => {
        if (hasOutage && nowMs > TEN_MINUTES && nowMs < FORTY_ONE_MINUTES) return { deny: 'clock unavailable' }
      },
    })
    await clock.advance(FORTY_MINUTES)
    await $.prompt.submit({ text: 'work', wait: false })
    await completeTurn($)
    const firstMinute = hasOutage ? 91 : 90
    await clock.advance((firstMinute - 1) * 60000 - FORTY_MINUTES)
    expect(ran).toEqual([])
    await clock.advance(TICK_MS)
    expect(ran).toEqual([WRAP_COMMAND])
  })
}

// A refused read while a start runs still arms the session: settings fall
// back to the defaults and the idle deadline waits for the next reading.
for (const when of ['first start', 'start after a session end'] as const) {
  test('a ' + when + ' whose clock read is refused still arms the idle check', async ($, on) => {
    const denied = denyNextClockRead()
    if (when === 'first start') denied.arm()
    const { started, clock, ran } = await start($, on, { tokens: 150000, onClockNow: denied.onClockNow, deferStart: true })
    await started.catch(() => {})
    if (when === 'start after a session end') {
      await clock.advance(TEN_MINUTES)
      await $.session.end({ reason: 'other', sessionId: 'abc123', resume: { id: 'abc123' } })
      denied.arm()
      await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' }).catch(() => {})
    }
    // Armed, with the start as the last activity
    const ui = await $.ui.mount({ ...SESSION_MODE, surface: 'terminal' })
    expect((await ui.find({ type: 'Text', text: /wrap/ }))?.text).toBe('focus & wrap')
    await ui.unmount()
    // The deadline starts at the first tick after the start, one minute in
    await clock.advance(FIFTY_MINUTES)
    expect(ran).toEqual([])
    await clock.advance(TICK_MS)
    expect(ran).toEqual([WRAP_COMMAND])
  })
}

test('a start whose settings read is refused keeps the defaults and still arms', async ($, on) => {
  let isFirst = true
  const { started, clock, ran, logged } = await start($, on, {
    tokens: 150000,
    deferStart: true,
    onEnvGet: (name: string) => {
      if (!isFirst || name !== 'WRAP_MOD_IDLE_MINUTES') return
      isFirst = false
      throw new Error('env unavailable')
    },
  })
  await started.catch(() => {})
  expect(logged.filter((line) => /could not read the settings/.test(line)).length).toBe(1)
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual([])
  await clock.advance(TICK_MS)
  expect(ran).toEqual([WRAP_COMMAND])
})

// A clock read that began before a deadline became pending carries an older
// time: it must not start that deadline. An automatic compaction's read at
// minute 10 is held; at minute 20 an event resets the deadline and its own
// read is refused; the held read is then released. The deadline starts at
// the first tick that reads after the failure, minute 21. The control lets
// the old read finish before the event.
for (const via of ['prompt', 'turn', 'new session'] as const) {
  for (const isReleasedFirst of [true, false]) {
    const label = isReleasedFirst ? 'released before it (control)' : 'released after it'
    test('a stale clock read does not start the deadline a ' + via + ' left pending [' + label + ']', async ($, on) => {
      const held = holdNextClockRead()
      const denied = denyNextClockRead()
      const { clock, ran } = await start($, on, {
        tokens: 150000,
        onPromptSubmit: () => ({ drop: 'refused' }),
        onClockNow: async (nowMs: number) => {
          const denial = denied.onClockNow()
          if (denial) return denial
          await held.onClockNow()
        },
      })
      await clock.advance(TEN_MINUTES)
      held.arm()
      const compaction = $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })
      await held.gate.isReached
      if (isReleasedFirst) {
        held.gate.release()
        await compaction
      }
      await clock.advance(TEN_MINUTES)
      denied.arm()
      if (via === 'prompt') await $.prompt.submit({ text: 'back', wait: false })
      if (via === 'turn') await completeTurn($)
      if (via === 'new session') {
        // The end reads no clock, so the refusal falls on the new start's read
        await $.session.end({ reason: 'other', sessionId: 'abc123', resume: { id: 'abc123' } })
        await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
      }
      if (!isReleasedFirst) {
        held.gate.release()
        await compaction
      }
      // Minute 70 is fifty after the first tick that read after the failure
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual([])
      await clock.advance(TICK_MS)
      expect(ran).toEqual([WRAP_COMMAND])
    })
  }
}

for (const isQueued of [true, false]) {
  const label = isQueued ? 'queued mid-turn' : 'control without queued prompt'
  test(`a prompt queued mid-turn keeps the session busy for its own turn [${label}]`, async ($, on) => {
    const { clock, ran } = await start($, on, { tokens: 150000 })
    await $.prompt.submit({ text: 'first', wait: false })
    await startTurn($, { text: 'first', turnId: 't1' })
    if (isQueued) {
      await clock.advance(TICK_MS)
      await $.prompt.submit({ text: 'second, typed mid-turn', wait: false, turnId: 't1' })
    }
    await clock.advance(TICK_MS)
    await completeTurn($)
    if (isQueued) {
      await startTurn($, { text: 'second, typed mid-turn', turnId: 't2' })
      await clock.advance(FIFTY_MINUTES + 5 * TICK_MS)
      expect(ran).toEqual([])
      await completeTurn($)
      await clock.advance(FIFTY_MINUTES)
      expect(ran).toEqual([WRAP_COMMAND])
    } else {
      await clock.advance(FIFTY_MINUTES + 5 * TICK_MS)
      expect(ran).toEqual([WRAP_COMMAND])
    }
  })
}

test('automatic compaction passes through during a queued prompt turn even under minTokens', async ($, on) => {
  const { clock, ran } = await start($, on, { tokens: 20000 })
  await $.prompt.submit({ text: 'first', wait: false })
  await startTurn($, { text: 'first', turnId: 't1' })
  await clock.advance(TICK_MS)
  await $.prompt.submit({ text: 'second, typed mid-turn', wait: false, turnId: 't1' })
  await clock.advance(TICK_MS)
  await completeTurn($)
  await startTurn($, { text: 'second, typed mid-turn', turnId: 't2' })
  await clock.advance(FIFTY_MINUTES + 5 * TICK_MS)
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
  expect(ran).toEqual([])
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()
})

for (const tokens of [150000, 20000]) {
  test(`a subagent turn.start does not mark the main loop busy [tokens=${tokens}]`, async ($, on) => {
    const { clock, ran } = await start($, on, { tokens })
    await startTurn($, { turnId: 'sub-t1', agentId: 'sub-1' })
    await clock.advance(FIFTY_MINUTES)
    if (tokens >= 60000) {
      expect(ran).toEqual([WRAP_COMMAND])
    } else {
      expect(ran).toEqual([])
      expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()
    }
  })
}

test('a turn.start after session.end is ignored and does not affect the next session', async ($, on) => {
  const { clock, ran } = await start($, on, { tokens: 150000 })
  await $.session.end({ reason: 'clear', sessionId: 'abc123', resume: { id: 'abc123' } })
  await startTurn($, { turnId: 'stale-t1' })
  await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
})

test('a main-loop turn.start on a wrapped session keeps the session busy without clearing the wrap', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await runWrapSkill($)
  await completeWrapTurn($)

  // Standalone main-loop turn.start (e.g. engine prompt) marks the session busy
  await startTurn($, { turnId: 'engine-t1' })
  await clock.advance(FIFTY_MINUTES + 5 * TICK_MS)
  expect(await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).toEqual({ messages: ONE_MESSAGE })
  expect(submitted).toEqual([])

  // Once that turn completes, the earlier wrap still stands
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES * 2)
  expect(submitted).toEqual([])
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()
})

test('an idle check answered by wrapping without loading the skill again counts as a wrap', async ($, on) => {
  const { clock, submitted, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  // The skill was loaded earlier in the session, so no skill.prompt is raised
  await $.turn.complete({
    turnId: 't1',
    answer: "Fast wrap done.\n\nThat's a /wrap. Go ahead and close the session.",
    durationMs: 10,
    isAborted: false,
    reason: 'answer',
    usage: null,
  })
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  await clock.advance(FIFTY_MINUTES * 3)
  expect(submitted.length).toBe(1)
})
