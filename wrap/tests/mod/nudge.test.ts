import { expect, test } from 'claude-code/testing'
import { start, completeTurn, completeWrapTurn, runWrapSkill, holdPoint, FIFTY_MINUTES } from './harness'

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
  await completeWrapTurn($)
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

// The owner relies on both stages: a caution at the threshold and one
// instruction to wrap past 300K (owner rulings 2026-12-16 and 2026-12-17; see
// AGENTS.md). Removing either one must fail here.
const STAGE_ONE_TEXT =
  'This session is around 260K tokens of context. Model recall ' +
  'degrades as the window fills, and every turn re-reads the full ' +
  'context, so past ~300K it is usually worth winding down.' +
  ' This is a soft signal: do not interrupt in-progress work. ' +
  'Once the current ask or plan task reaches a natural stopping point, ' +
  'run the wrap skill in chain mode: wrap with a handoff and continue ' +
  'in a fresh background session. If work genuinely needs to keep going ' +
  'long, keep going; there is no hard ceiling. Skip this if a wrap or ' +
  'chain already happened or the owner declined this session.'
const STAGE_TWO_TEXT =
  'This session is around 310K tokens of context, past the 300K mark. ' +
  'Wrap now. Start no new work. Hand running lanes over. ' +
  'Run the wrap skill in chain mode: wrap with a handoff and continue in a ' +
  'fresh background session. Skip this only if a wrap or chain already ' +
  'happened or the owner declined this session.'

function usageAt(read: () => number) {
  return () => ({ value: { context: { tokens: read(), window: 1000000, percent: 26 }, rateLimits: [] } })
}

test('the two stages carry their exact texts', async ($, on) => {
  let tokens = 260000
  const { contexts } = await start($, on, { onUsage: usageAt(() => tokens) })
  await $.prompt.submit({ text: 'one', wait: false })
  tokens = 310000
  await $.prompt.submit({ text: 'two', wait: false })
  expect(contexts[0]).toEqual([STAGE_ONE_TEXT])
  expect(contexts[1]).toEqual([STAGE_TWO_TEXT])
})

test('each stage fires once as the context grows, and nothing after', async ($, on) => {
  let tokens = 260000
  const { contexts, stored } = await start($, on, { onUsage: usageAt(() => tokens) })
  const sizes = [260000, 270000, 310000, 320000, 350000, 450000]
  for (const [index, size] of sizes.entries()) {
    tokens = size
    await $.prompt.submit({ text: 'prompt ' + index, wait: false })
  }
  expect(contexts.map((context) => context.length)).toEqual([1, 0, 1, 0, 0, 0])
  expect(contexts[0][0]).toMatch(/around 260K tokens/)
  expect(contexts[2][0]).toMatch(/around 310K tokens of context, past the 300K mark/)
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 0, isNudgeFired: true, isCeilingNudgeFired: true })
})

test('a session that jumps straight past 300K gets only the second stage', async ($, on) => {
  let tokens = 310000
  const { contexts } = await start($, on, { onUsage: usageAt(() => tokens) })
  await $.prompt.submit({ text: 'one', wait: false })
  tokens = 200000
  await $.prompt.submit({ text: 'two', wait: false })
  tokens = 270000
  await $.prompt.submit({ text: 'three', wait: false })
  expect(contexts.map((context) => context.length)).toEqual([1, 0, 0])
  expect(contexts[0][0]).toBe(STAGE_TWO_TEXT)
})

test('a reload after the first stage still sends the second', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: true }],
  ])
  const { contexts } = await start($, on, { tokens: 310000, stored })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0]).toEqual([STAGE_TWO_TEXT])
})

test('a reload after the second stage sends nothing', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: true, isCeilingNudgeFired: true }],
  ])
  const { contexts } = await start($, on, { tokens: 450000, stored })
  await $.prompt.submit({ text: 'hello', wait: false })
  expect(contexts[0]).toEqual([])
})

test('a dropped second-stage prompt does not spend it', async ($, on) => {
  let tokens = 260000
  let isDropping = false
  const { contexts } = await start($, on, {
    onUsage: usageAt(() => tokens),
    onPromptSubmit: ($, e) => (isDropping ? { drop: 'refused' } : { text: e.text }),
  })
  await $.prompt.submit({ text: 'one', wait: false })
  tokens = 310000
  isDropping = true
  await $.prompt.submit({ text: 'two', wait: false })
  isDropping = false
  await $.prompt.submit({ text: 'three', wait: false })
  expect(contexts[2]).toEqual([STAGE_TWO_TEXT])
})

test('neither stage fires after a wrap', async ($, on) => {
  let tokens = 1000
  const { contexts } = await start($, on, { onUsage: usageAt(() => tokens) })
  await $.prompt.submit({ text: '/wrap', wait: false })
  await runWrapSkill($)
  tokens = 260000
  await completeWrapTurn($)
  const notification = { text: '<task-notification>x</task-notification>', wait: false, isMeta: true, origin: { kind: 'task-notification' } }
  await $.prompt.submit(notification as any)
  tokens = 310000
  await $.prompt.submit(notification as any)
  expect(contexts[1]).toEqual([])
  expect(contexts[2]).toEqual([])
})

test('a task notification carries the second stage', async ($, on) => {
  const { contexts } = await start($, on, { tokens: 310000 })
  await $.prompt.submit({
    text: '<task-notification>x</task-notification>',
    wait: false,
    isMeta: true,
    origin: { kind: 'task-notification' },
  })
  expect(contexts[0]).toEqual([STAGE_TWO_TEXT])
})

// Inside a turn no prompt arrives, so a tool's result carries the note. A Bash
// call's `command` is the shell's, not a slash command.
const BASH_CALL = { tool: 'Bash', command: 'ls' }

function answerTools(on, answer: (e: any) => any = () => ({ result: 'ok' })) {
  on('tool.call', ($, e) => answer(e))
}

test('one long turn gets each stage once, after a tool result', async ($, on) => {
  let tokens = 200000
  answerTools(on)
  const { contexts, stored } = await start($, on, { onUsage: usageAt(() => tokens) })
  await $.prompt.submit({ text: 'one long turn', wait: false })
  const received: any[] = []
  for (const size of [240000, 260000, 280000, 310000, 350000]) {
    tokens = size
    received.push((await $.tool.call(BASH_CALL as any)).context ?? [])
  }
  expect(received).toEqual([[], [STAGE_ONE_TEXT], [], [STAGE_TWO_TEXT], []])
  await $.prompt.submit({ text: 'next', wait: false })
  expect(contexts.map((context) => context.length)).toEqual([0, 0])
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 0, isNudgeFired: true, isCeilingNudgeFired: true })
})

test('a stage sent with a prompt is not sent again after a tool result', async ($, on) => {
  answerTools(on)
  const { contexts } = await start($, on, { tokens: 310000 })
  await $.prompt.submit({ text: 'one', wait: false })
  const answer = await $.tool.call(BASH_CALL as any)
  expect(contexts[0]).toEqual([STAGE_TWO_TEXT])
  expect(answer.context ?? []).toEqual([])
})

test('the note joins what the tool result already carried and leaves the result alone', async ($, on) => {
  answerTools(on, () => ({ result: 'listing', context: ['from elsewhere'] }))
  await start($, on, { tokens: 310000 })
  const answer = await $.tool.call(BASH_CALL as any)
  expect(answer.result).toBe('listing')
  expect(answer.context).toEqual(['from elsewhere', STAGE_TWO_TEXT])
})

test('parallel tool calls share one note', async ($, on) => {
  answerTools(on)
  await start($, on, { tokens: 310000 })
  const answers = await Promise.all([1, 2, 3].map(() => $.tool.call(BASH_CALL as any)))
  expect(answers.map((answer) => (answer.context ?? []).length).sort()).toEqual([0, 0, 1])
})

test('a denied tool call leaves the note for the next one', async ($, on) => {
  let isDenied = true
  answerTools(on, () => (isDenied ? { deny: 'refused' } : { result: 'ok' }))
  await start($, on, { tokens: 310000 })
  expect((await $.tool.call(BASH_CALL as any)).deny).toBe('refused')
  isDenied = false
  expect((await $.tool.call(BASH_CALL as any)).context).toEqual([STAGE_TWO_TEXT])
})

test('no note after a tool result once the wrap skill has started', async ($, on) => {
  let tokens = 1000
  answerTools(on)
  await start($, on, { onUsage: usageAt(() => tokens) })
  await $.prompt.submit({ text: '/wrap', wait: false })
  await runWrapSkill($)
  tokens = 310000
  expect((await $.tool.call(BASH_CALL as any)).context ?? []).toEqual([])
})

test('a failing usage read returns the tool result as it is', async ($, on) => {
  answerTools(on)
  await start($, on, { onUsage: () => { throw new Error('usage unavailable') } })
  const answer = await $.tool.call(BASH_CALL as any)
  expect(answer.result).toBe('ok')
  expect(answer.context ?? []).toEqual([])
})
