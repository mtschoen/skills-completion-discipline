import { expect, test } from 'claude-code/testing'
import { start, completeTurn, runWrapSkill, holdPoint, FIFTY_MINUTES } from './harness'

const BIG = 260000

test('nudges once when context is at or past the threshold', async ($, on) => {
  const { contexts, stored } = await start($, on, { tokens: BIG })
  await $.prompt.submit({ text: 'first', wait: false })
  await completeTurn($)
  await $.prompt.submit({ text: 'second', wait: false })
  expect(contexts[0].length).toBe(1)
  expect(contexts[0][0]).toMatch(/around 260K tokens/)
  expect(contexts[0][0]).toMatch(/wrap skill in chain mode/)
  expect(contexts[1]).toEqual([])
  expect((stored.get('session') as any).isNudgeFired).toBe(true)
})

test('does not nudge below the threshold', async ($, on) => {
  const { contexts } = await start($, on, { tokens: 249999 })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0]).toEqual([])
})

test('WRAP_MOD_NUDGE_TOKENS moves the threshold', async ($, on) => {
  const { contexts } = await start($, on, { tokens: 120000, env: { WRAP_MOD_NUDGE_TOKENS: '100000' } })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0].length).toBe(1)
})

test('keeps context another hook attached', async ($, on) => {
  const { contexts } = await start($, on, { tokens: BIG })
  await $.prompt.submit({ text: 'hello', wait: false, context: ['from elsewhere'] })
  expect(contexts[0][0]).toBe('from elsewhere')
  expect(contexts[0].length).toBe(2)
})

test('does not nudge a subagent prompt', async ($, on) => {
  const { contexts } = await start($, on, { tokens: BIG })
  await $.prompt.submit({ text: 'hello', wait: false, agentId: 'a1' })
  expect(contexts[0]).toEqual([])
})

test('does not nudge a non-interactive session', async ($, on) => {
  const { contexts } = await start($, on, { tokens: BIG, isInteractive: false })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0]).toEqual([])
})

test('does not attach the nudge to the idle prompt itself', async ($, on) => {
  const { clock, submitted, contexts } = await start($, on, { tokens: BIG, useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  expect(contexts[0]).toEqual([])
})

test('a dropped prompt does not spend the nudge', async ($, on) => {
  let isFirst = true
  const { contexts } = await start($, on, {
    tokens: BIG,
    onPromptSubmit: ($, e) => {
      if (isFirst) {
        isFirst = false
        return { drop: 'refused' }
      }
      return { text: e.text }
    },
  })
  await $.prompt.submit({ text: 'first', wait: false })
  await $.prompt.submit({ text: 'second', wait: false })
  expect(contexts[1].length).toBe(1)
})

test('a reload does not nudge a second time', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: true }],
  ])
  const { contexts } = await start($, on, { tokens: BIG, stored })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0]).toEqual([])
})

test('a failing usage read passes the prompt on and keeps the idle bookkeeping', async ($, on) => {
  let isFirst = true
  const { clock, submitted } = await start($, on, {
    tokens: BIG,
    useDefaultPrompt: true,
    onUsage: () => {
      if (isFirst) {
        isFirst = false
        throw new Error('usage unavailable')
      }
      return { value: { context: { tokens: BIG, window: 1000000, percent: 26 }, rateLimits: [] } }
    },
  })
  await $.prompt.submit({ text: 'first', wait: false })
  expect(submitted).toEqual(['first'])
  // The turn is still running, so the idle check must not queue its prompt
  await clock.advance(FIFTY_MINUTES)
  expect(submitted).toEqual(['first'])
})

test('does not nudge after a wrap', async ($, on) => {
  // The context is small when the wrap is asked for and large by the time the
  // task notification lands, so only the wrap state can hold the nudge back.
  let tokens = 1000
  const { contexts, stored } = await start($, on, {
    onUsage: () => ({ value: { context: { tokens, window: 1000000, percent: 26 }, rateLimits: [] } }),
  })
  await $.prompt.submit({ text: '/wrap', wait: false })
  await runWrapSkill($)
  tokens = BIG
  await completeTurn($)
  await $.prompt.submit({
    text: '<task-notification>x</task-notification>',
    wait: false,
    isMeta: true,
    origin: { kind: 'task-notification' },
  })
  expect(contexts[1]).toEqual([])
  expect((stored.get('session') as any).isNudgeFired).toBe(false)
})

test('two overlapping submissions at the threshold get one nudge', async ($, on) => {
  let acceptFirst: any = null
  const { contexts } = await start($, on, {
    tokens: 250000,
    onPromptSubmit: ($, e) => {
      if (e.text === 'first') return new Promise((resolve) => { acceptFirst = () => resolve({ text: e.text }) })
      return { text: e.text }
    },
  })
  const first = $.prompt.submit({ text: 'first', wait: false })
  await $.prompt.submit({ text: 'second', wait: false })
  expect(acceptFirst).not.toBeNull()
  acceptFirst()
  await first
  expect(contexts.map((context) => context.length)).toEqual([1, 0])
})

test('a held nudge that is then dropped can still be sent with a later prompt', async ($, on) => {
  let dropFirst: any = null
  const { contexts, stored } = await start($, on, {
    tokens: 250000,
    onPromptSubmit: ($, e) => {
      if (e.text === 'first') return new Promise((resolve) => { dropFirst = () => resolve({ drop: 'refused' }) })
      return { text: e.text }
    },
  })
  const first = $.prompt.submit({ text: 'first', wait: false })
  await $.prompt.submit({ text: 'second', wait: false })
  dropFirst()
  await first
  await $.prompt.submit({ text: 'third', wait: false })
  expect(contexts.map((context) => context.length)).toEqual([1, 0, 1])
  expect((stored.get('session') as any).isNudgeFired).toBe(true)
})

// A reload is the same session: a nudge already handed to the next handler
// when the reload's session.start arrives is still this session's one nudge,
// accepted before or while the start reads the store.
for (const acceptedAt of ['after the start', 'during the restore read'] as const) {
  test('a prompt carrying the nudge across a reload is the one nudge [accepted ' + acceptedAt + ']', async ($, on) => {
    const accept = holdPoint()
    const read = holdPoint()
    let isHoldingRead = false
    const { clock, contexts, stored, ran } = await start($, on, {
      tokens: BIG,
      onPromptSubmit: async ($, e) => {
        if (e.text === 'first') await accept.pause()
        return { text: e.text }
      },
      onStateGet: () => {
        if (!isHoldingRead) return
        isHoldingRead = false
        return read.pause()
      },
    })
    const first = $.prompt.submit({ text: 'first', wait: false })
    await accept.isReached
    isHoldingRead = acceptedAt === 'during the restore read'
    const reload = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
    if (acceptedAt === 'after the start') {
      await reload
      accept.release()
      await first
    } else {
      await read.isReached
      accept.release()
      await first
      read.release()
      await reload
    }
    expect((stored.get('session') as any).isNudgeFired).toBe(true)
    // The turn the prompt started is still running: no idle prompt
    await clock.advance(FIFTY_MINUTES)
    expect(ran).toEqual([])
    await completeTurn($)
    await $.prompt.submit({ text: 'second', wait: false })
    expect(contexts.map((context) => context.length)).toEqual([1, 0])
    expect((stored.get('session') as any).isNudgeFired).toBe(true)
  })
}
