// What the wrap mod keeps through a reload, and the two "already wrapped" reply cases.
import { expect, test } from 'claude-code/testing'
import { start, startTurn, completeTurn, completeWrapTurn, runWrapSkill, holdPoint, TICK_MS, FIFTY_MINUTES, TEN_MINUTES, ONE_MESSAGE, WRAP_COMMAND } from './harness'
// The test's own copy of the latch module, apart from the one the mod loads:
// the writer is driven directly with a hand-made `$`.
import { latch as ownLatch, persist as ownPersist, whenStarted as ownWhenStarted } from '../../hooks/latch.js'

test('a manual wrap is written to session state', async ($, on) => {
  const { stored } = await start($, on)
  await $.prompt.submit({ text: '/wrap', wait: false })
  await runWrapSkill($)
  await completeWrapTurn($)
  expect(stored.get('session')).toEqual({
    isWrapDone: true,
    turnsCompleted: 1,
    isNudgeFired: false,
  })
})

test('a reload restores a finished wrap, so the idle check stays off and compaction stays vetoed', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: true, turnsCompleted: 4, isNudgeFired: true }],
  ])
  const { clock, submitted, ran } = await start($, on, { stored })
  await clock.advance(FIFTY_MINUTES * 3)
  expect(submitted).toEqual([])
  expect(ran).toEqual([])
  expect((await $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })).skip).toBeDefined()
})

test('an owner prompt after a restored wrap clears the stored wrap', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: true, turnsCompleted: 4, isNudgeFired: true }],
  ])
  await start($, on, { stored })
  await $.prompt.submit({ text: 'one more thing', wait: false })
  expect(stored.get('session')).toEqual({
    isWrapDone: false,
    turnsCompleted: 4,
    isNudgeFired: true,
  })
})

test('a reply that only quotes the already-wrapped line is a resume, not a wrap', async ($, on) => {
  const { clock, submitted } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(1)
  await $.turn.complete({
    turnId: 't1',
    answer: 'Still building. I will not say "Already wrapped; nothing to do." until the deploy lands.',
    durationMs: 10,
    isAborted: false,
    reason: 'answer',
    usage: null,
  })
  await clock.advance(FIFTY_MINUTES)
  expect(submitted.length).toBe(2)
})

test('an already-wrapped reply clears a pinned status line', async ($, on) => {
  const { clock, statuses } = await start($, on, { useDefaultPrompt: true })
  await clock.advance(FIFTY_MINUTES)
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/resumed unfinished work/)
  await clock.advance(FIFTY_MINUTES)
  await $.turn.complete({
    turnId: 't2',
    answer: 'Already wrapped; nothing to do.',
    durationMs: 10,
    isAborted: false,
    reason: 'answer',
    usage: null,
  })
  expect(statuses[statuses.length - 1]).toBe(undefined)
})

test('a state read that throws still arms the mod, and the idle wrap fires', async ($, on) => {
  const { clock, ran, logged } = await start($, on, { failState: true })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast'])
  expect(logged.some((line) => /could not restore wrap state/.test(line))).toBe(true)
})

test('a state write that throws still lets turn.complete through, and the write is retried', async ($, on) => {
  const { logged } = await start($, on, { failState: true })
  await $.prompt.submit({ text: '/wrap', wait: false })
  await runWrapSkill($)
  await completeTurn($)
  await completeTurn($)
  // The prompt and each of the two turns try the write: a failure is not remembered as saved.
  expect(logged.filter((line) => /could not save wrap state/.test(line)).length).toBe(3)
})

test('the same snapshot is written again after a failed write, and saved once the store recovers', async ($, on) => {
  let isFailing = true
  const { logged, stored } = await start($, on, { failState: () => isFailing })
  const failures = () => logged.filter((line) => /could not save wrap state/.test(line)).length
  // Neither prompt changes the persisted values, so both persist the same snapshot
  await $.prompt.submit({ text: 'one', wait: false })
  expect(failures()).toBe(1)
  await $.prompt.submit({ text: 'two', wait: false })
  expect(failures()).toBe(2)
  expect(stored.has('session')).toBe(false)
  isFailing = false
  await $.prompt.submit({ text: 'three', wait: false })
  expect(failures()).toBe(2)
  expect(stored.get('session')).toEqual({
    isWrapDone: false,
    turnsCompleted: 0,
    isNudgeFired: false,
  })
})

// The engine raises no session.start after a /clear: the mod stays off for the
// rest of the process, as the idle-wrap mod did.
test('a /clear stops the idle check, the nudge and the exit reminder', async ($, on) => {
  const { clock, ran, contexts, processRuns } = await start($, on, { tokens: 250000 })
  await $.prompt.submit({ text: 'work', wait: false })
  await completeTurn($)
  await $.session.end({ reason: 'clear', sessionId: 'abc123', resume: { id: 'abc123' } })
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual([])
  await $.prompt.submit({ text: 'after the clear', wait: false })
  await completeTurn($)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } })
  // Only the first prompt, before the clear, carried the nudge
  expect(contexts.map((context) => context.length)).toEqual([1, 0])
  expect(processRuns).toEqual([])
})

// An in-REPL /resume raises session.end with reason resume and no session.start
// (seen live on Claude Code 2.1.332): the mod re-arms for the resumed conversation,
// and the ended conversation's wrap, turn count and nudge do not carry over.
test('a /resume keeps the idle check armed for the resumed conversation and clears the ended conversation outcomes', async ($, on) => {
  const { clock, ran, contexts, processRuns, statuses, stored } = await start($, on, { tokens: 250000 })
  await $.prompt.submit({ text: 'work', wait: false })
  await completeTurn($)
  expect(contexts[0].length).toBe(1)
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual(['/wrap --fast'])
  await runWrapSkill($)
  await completeTurn($)
  expect(statuses[statuses.length - 1]).toMatch(/wrapped while idle/)
  expect(stored.get('session')).toEqual({
    isWrapDone: true,
    turnsCompleted: 2,
    isNudgeFired: true,
  })
  await $.session.end({ reason: 'resume', sessionId: 'abc123', resume: { id: 'abc123' } })
  expect(statuses[statuses.length - 1]).toBe(undefined)
  expect(stored.get('session')).toEqual({
    isWrapDone: false,
    turnsCompleted: 0,
    isNudgeFired: false,
  })
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual(['/wrap --fast'])
  await clock.advance(TICK_MS)
  expect(ran).toEqual(['/wrap --fast', '/wrap --fast'])
  // A prompt in the resumed conversation gets its own nudge
  await $.prompt.submit({ text: 'resumed work', wait: false })
  expect(contexts[contexts.length - 1].length).toBe(1)
  // Leaving a resumed conversation that completed no turns prints no exit reminder
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'def456', resume: { id: 'def456' } })
  expect(processRuns).toEqual([])
})

test('leaving the session stops the idle check', async ($, on) => {
  const { clock, ran } = await start($, on)
  await $.session.end({ reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } })
  await clock.advance(FIFTY_MINUTES * 2)
  expect(ran).toEqual([])
})

const CLEAN = { isWrapDone: false, turnsCompleted: 0, isNudgeFired: false }

// Only a finished wrap is stored: an attempt still running belongs to the copy
// that started it, and a fresh copy that restored it would have nothing to
// finish it, so the idle check would stay off until the owner came back.
test('an idle wrap dispatched while an older write is acknowledged is not stored as submitted', async ($, on) => {
  const write = holdPoint()
  let isHolding = true
  const { clock, ran, stored, stateWrites } = await start($, on, {
    tokens: 150000,
    onPromptSubmit: () => ({ drop: 'refused' }),
    onStateSet: () => {
      if (!isHolding) return
      isHolding = false
      return write.pause()
    },
  })
  // The refused prompt's clean write is applied, its acknowledgement held
  await $.prompt.submit({ text: 'refused', wait: false })
  await write.isReached
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
  write.release()
  await clock.settle()
  expect(stateWrites[stateWrites.length - 1]).toEqual({ isWrapDone: false, turnsCompleted: 0, isNudgeFired: false })
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 0, isNudgeFired: false })
  // A same-copy reload keeps the live attempt, and its turn finishes the wrap
  await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  await completeTurn($)
  expect(stored.get('session')).toEqual({ isWrapDone: true, turnsCompleted: 1, isNudgeFired: false })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
})

// The exact snapshot the writer used to save in that case, read by a fresh copy
test('a fresh copy given a stored submission with no finished wrap runs the idle wrap on time', async ($, on) => {
  const stored = new Map<string, unknown>([
    ['session', { isWrapSubmitted: true, isWrapDone: false, turnsCompleted: 0, isNudgeFired: false }],
  ])
  const { clock, ran } = await start($, on, { tokens: 150000, stored })
  await clock.advance(FIFTY_MINUTES - TICK_MS)
  expect(ran).toEqual([])
  await clock.advance(TICK_MS)
  expect(ran).toEqual([WRAP_COMMAND])
})

test('overlapping persists never run two state writes at once and the store ends at the latest snapshot', async ($, on) => {
  let inFlight = 0
  let mostInFlight = 0
  let release: any = null
  let reachedWrite: any = null
  const isReached = new Promise((resolve) => { reachedWrite = resolve })
  let isFirst = true
  const { clock, stored } = await start($, on, {
    onStateSet: () => {
      inFlight++
      mostInFlight = Math.max(mostInFlight, inFlight)
      const hold = isFirst
        ? new Promise((resolve) => { release = resolve; reachedWrite() })
        : Promise.resolve()
      isFirst = false
      return hold.finally(() => { inFlight-- })
    },
  })
  const first = $.prompt.submit({ text: 'one', wait: false })
  await isReached
  const turn = completeTurn($)
  const second = $.prompt.submit({ text: 'two', wait: false })
  // Both run until they wait on the writer
  await clock.settle()
  release()
  await Promise.all([first, turn, second])
  expect(mostInFlight).toBe(1)
  expect((stored.get('session') as { turnsCompleted: number }).turnsCompleted).toBe(1)
})

test('a write that fails while another change is pending does not lose the later change', async ($, on) => {
  let isFailing = true
  let release: any = null
  let reachedWrite: any = null
  const isReached = new Promise((resolve) => { reachedWrite = resolve })
  let isFirst = true
  const { clock, stored, logged } = await start($, on, {
    failState: () => isFailing,
    onStateSet: () => {
      if (!isFirst) return
      isFirst = false
      reachedWrite()
      return new Promise((resolve) => { release = resolve })
    },
  })
  const first = $.prompt.submit({ text: 'one', wait: false })
  await isReached
  const turn = completeTurn($)
  await clock.settle()
  isFailing = false
  release()
  await Promise.all([first, turn])
  await $.prompt.submit({ text: 'two', wait: false })
  expect((stored.get('session') as { turnsCompleted: number }).turnsCompleted).toBe(1)
  // One log line per failed write attempt
  expect(logged.filter((line) => /could not save wrap state/.test(line)).length).toBe(1)
})

test('a restore issued during an in-flight write reads the value written after it', async ($, on) => {
  let release: any = null
  let reachedWrite: any = null
  const isReached = new Promise((resolve) => { reachedWrite = resolve })
  const { clock, stored, stateOperations } = await start($, on, {
    tokens: 250000,
    onStateSet: (value: any) => {
      if (value.isNudgeFired !== true) return
      reachedWrite()
      return new Promise((resolve) => { release = resolve })
    },
  })
  const old = $.prompt.submit({ text: 'old', wait: false })
  await isReached
  const readsBefore = stateOperations.filter((operation) => operation === 'get').length
  // Reload while the isNudgeFired write is applied but not yet acknowledged
  const reload = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  // The reload runs as far as it can: up to the read, or to the wait before it
  await clock.settle()
  release()
  await old
  await reload
  expect(stateOperations.filter((operation) => operation === 'get').length).toBe(readsBefore + 1)
  // The read came after the last acknowledgement of the held write, not before it
  expect(stateOperations[stateOperations.length - 1]).toBe('get')
  expect(stored.get('session')).toEqual({ ...CLEAN, isNudgeFired: true })
})

// Each pass moves the latch on at a different microtask after the held write
// is acknowledged, so one pass lands between the writer's last look at the
// latch and its end: a persist there must start a write, not join a finished one.
test('a persist that arrives as the writer finishes is still written', async () => {
  const lost: number[] = []
  for (let ticks = 0; ticks < 12; ticks++) {
    let release: any = null
    const writes: any[] = []
    const $ = {
      state: {
        set: (ref: unknown, value: unknown) => {
          writes.push(value)
          if (writes.length > 1) return Promise.resolve({ isSet: true, version: 1 })
          return new Promise((resolve) => { release = () => resolve({ isSet: true, version: 1 }) })
        },
      },
      ui: { log: () => {} },
    }
    ownLatch.turnsCompleted++
    const first = ownPersist($)
    release()
    for (let step = 0; step < ticks; step++) await Promise.resolve()
    ownLatch.isNudgeFired = !ownLatch.isNudgeFired
    const expected = ownLatch.isNudgeFired
    const second = ownPersist($)
    await Promise.all([first, second])
    if (writes[writes.length - 1].isNudgeFired !== expected) lost.push(ticks)
  }
  expect(lost).toEqual([])
})

// The first session.start of a process is awaited, a later one is not: each
// case delivers an event while a start waits on one of its reads.
const WRAPPED = { isWrapDone: true, turnsCompleted: 4, isNudgeFired: true }

test('an owner prompt delivered while the start reads the store is applied after the restore', async ($, on) => {
  const read = holdPoint()
  let isFirst = true
  const stored = new Map<string, unknown>([['session', WRAPPED]])
  const { started, clock, ran } = await start($, on, {
    stored,
    deferStart: true,
    onStateGet: () => {
      if (!isFirst) return
      isFirst = false
      return read.pause()
    },
  })
  await read.isReached
  const prompt = $.prompt.submit({ text: 'one more thing', wait: false })
  await clock.settle()
  read.release()
  await started
  await prompt
  await completeTurn($)
  // The prompt cleared the restored wrap, in the latch and in the store
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 5, isNudgeFired: true })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
})

for (const holdAt of ['settings', 'store'] as const) {
  for (const isStoredNudgeFired of [false, true]) {
    test('a prompt delivered while the start reads its ' + holdAt + ' spends the nudge at most once [stored nudge ' + isStoredNudgeFired + ']', async ($, on) => {
      const held = holdPoint()
      let isFirst = true
      const once = () => {
        if (!isFirst) return
        isFirst = false
        return held.pause()
      }
      const stored = new Map<string, unknown>([
        ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: isStoredNudgeFired }],
      ])
      const { started, clock, contexts } = await start($, on, {
        stored,
        tokens: 260000,
        deferStart: true,
        ...(holdAt === 'settings' ? { onEnvGet: once } : { onStateGet: once }),
      })
      await held.isReached
      const prompt = $.prompt.submit({ text: 'one', wait: false })
      await clock.settle()
      held.release()
      await started
      await prompt
      await completeTurn($)
      await $.prompt.submit({ text: 'two', wait: false })
      expect(contexts.map((context) => context.length)).toEqual(isStoredNudgeFired ? [0, 0] : [1, 0])
      expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 3, isNudgeFired: true })
    })
  }
}

test('the start gate lets an event through when the gate itself fails', async () => {
  const broken = Promise.reject(new Error('broken gate'))
  await expect(ownWhenStarted(broken)).resolves.toBe(undefined)
  ownLatch.ready = broken
  await expect(ownWhenStarted()).resolves.toBe(undefined)
  ownLatch.ready = null
})

test('a turn start delivered while the start reads the store waits for the gate and marks the session busy', async ($, on) => {
  const read = holdPoint()
  let isFirst = true
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: false }],
  ])
  const { started, clock, ran } = await start($, on, {
    stored,
    deferStart: true,
    onStateGet: () => {
      if (!isFirst) return
      isFirst = false
      return read.pause()
    },
  })
  await read.isReached
  const turnStart = startTurn($, { turnId: 't-gated' })
  await clock.settle()
  read.release()
  await started
  await turnStart
  await clock.advance(FIFTY_MINUTES + 5 * TICK_MS)
  expect(ran).toEqual([])
  await completeTurn($)
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
})

test('a turn completion delivered while the start reads the store is counted after the restore', async ($, on) => {
  const read = holdPoint()
  let isFirst = true
  const stored = new Map<string, unknown>([
    ['session', { isWrapDone: false, turnsCompleted: 2, isNudgeFired: false }],
  ])
  const { started, clock } = await start($, on, {
    stored,
    deferStart: true,
    onStateGet: () => {
      if (!isFirst) return
      isFirst = false
      return read.pause()
    },
  })
  await read.isReached
  const turn = completeTurn($)
  await clock.settle()
  read.release()
  await started
  await turn
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 3, isNudgeFired: false })
})

test('a compaction delivered while the start reads a stored wrap is vetoed', async ($, on) => {
  const read = holdPoint()
  let isFirst = true
  const stored = new Map<string, unknown>([['session', WRAPPED]])
  const { started, clock } = await start($, on, {
    stored,
    deferStart: true,
    onStateGet: () => {
      if (!isFirst) return
      isFirst = false
      return read.pause()
    },
  })
  await read.isReached
  const compaction = $.session.compact({ trigger: 'auto', messages: ONE_MESSAGE })
  await clock.settle()
  read.release()
  await started
  expect((await compaction).skip).toBeDefined()
})

test('a second start delivered while the first reads the store runs after it, and so do the events after it', async ($, on) => {
  const read = holdPoint()
  let isFirst = true
  const stored = new Map<string, unknown>([['session', WRAPPED]])
  const { started, clock, ran } = await start($, on, {
    stored,
    deferStart: true,
    onStateGet: () => {
      if (!isFirst) return
      isFirst = false
      return read.pause()
    },
  })
  await read.isReached
  const second = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
  const prompt = $.prompt.submit({ text: 'one more thing', wait: false })
  await clock.settle()
  read.release()
  await Promise.all([started, second, prompt])
  await completeTurn($)
  expect(stored.get('session')).toEqual({ isWrapDone: false, turnsCompleted: 5, isNudgeFired: true })
  await clock.advance(FIFTY_MINUTES)
  expect(ran).toEqual([WRAP_COMMAND])
})

// A session.start after a session.end (the cases use a clear and a logout; a resume end starts the new session itself)
// is a new session in the same copy of the mod: the
// ended session's turns, nudge and wrap do not carry over, and the store is read.
const NEW_SESSION_ENDS = ['clear', 'logout'] as const
const EXIT = { reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } } as const

async function endedSession($, on, { isNudgeFired }: { isNudgeFired: boolean }) {
  let tokens = isNudgeFired ? 260000 : 1000
  const records = await start($, on, {
    onUsage: () => ({ value: { context: { tokens, window: 1000000, percent: 26 }, rateLimits: [] } }),
  })
  for (let turn = 0; turn < 3; turn++) {
    await $.prompt.submit({ text: 'work ' + turn, wait: false })
    await completeTurn($)
  }
  tokens = 260000
  return records
}

for (const reason of NEW_SESSION_ENDS) {
  test('a start after a ' + reason + ' end begins a fresh session when nothing is stored for it', async ($, on) => {
    const { contexts, processRuns, stored } = await endedSession($, on, { isNudgeFired: true })
    expect(contexts[0].length).toBe(1)
    await $.session.end({ reason, sessionId: 'abc123', resume: { id: 'abc123' } })
    stored.delete('session')
    await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
    await $.prompt.submit({ text: 'new session', wait: false })
    expect(contexts[contexts.length - 1].length).toBe(1)
    await $.session.end(EXIT)
    expect(processRuns).toEqual([])
  })

  for (const then of ['exit', 'prompt'] as const) {
    test('a start after a ' + reason + ' end applies the state stored for the new session [' + then + ']', async ($, on) => {
      const { contexts, processRuns, stored } = await endedSession($, on, { isNudgeFired: false })
      await $.session.end({ reason, sessionId: 'abc123', resume: { id: 'abc123' } })
      stored.set('session', { isWrapDone: true, turnsCompleted: 2, isNudgeFired: true })
      await $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
      if (then === 'exit') {
        // The new session was wrapped: leaving it says nothing
        await $.session.end(EXIT)
        expect(processRuns).toEqual([])
      } else {
        // Its nudge was already spent
        await $.prompt.submit({ text: 'new session', wait: false })
        expect(contexts[contexts.length - 1]).toEqual([])
      }
    })
  }
}
