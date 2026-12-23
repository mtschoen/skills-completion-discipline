import { expect, test } from 'claude-code/testing'
import { start, completeTurn, completeWrapTurn, holdPoint } from './harness'

const LEAVE = { reason: 'prompt_input_exit', sessionId: 'abc123', resume: { id: 'abc123' } } as const
const LINE = 'wrap: this session ended without a wrap. To go back: claude --resume abc123, then /wrap'

async function oneTurn($) {
  await $.prompt.submit({ text: 'do a thing', wait: false })
  await completeTurn($)
}

test('prints one line to the terminal when a session that did work ends without a wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await oneTurn($)
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
  expect(processRuns[0][0]).toBe('sh')
  expect(processRuns[0][processRuns[0].length - 1]).toBe(LINE)
  expect(processRuns[0].join(' ')).toMatch(/\/dev\/tty/)
})

test('says nothing when the session was wrapped', async ($, on) => {
  const { processRuns } = await start($, on)
  await $.prompt.submit({ text: '/wrap', wait: false })
  await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
  await completeWrapTurn($)
  await $.session.end(LEAVE)
  expect(processRuns).toEqual([])
})

for (const command of ['exit', 'quit']) {
  test('says nothing when the ' + command + ' command arrives between the wrap and the end', async ($, on) => {
    const { processRuns } = await start($, on)
    await $.prompt.submit({ text: '/wrap', wait: false })
    await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
    await completeWrapTurn($)
    await $.command.run({ command, args: '' })
    await $.session.end(LEAVE)
    expect(processRuns).toEqual([])
  })
}

test('speaks again when the owner prompted after the wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await $.prompt.submit({ text: '/wrap', wait: false })
  await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
  await completeWrapTurn($)
  await oneTurn($)
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
})

test('says nothing for a session that ran no turn', async ($, on) => {
  const { processRuns } = await start($, on)
  await $.session.end(LEAVE)
  expect(processRuns).toEqual([])
})

test('says nothing for a non-interactive session', async ($, on) => {
  const { processRuns } = await start($, on, { isInteractive: false })
  await oneTurn($)
  await $.session.end({ ...LEAVE, reason: 'other' })
  expect(processRuns).toEqual([])
})

for (const reason of ['clear', 'resume', 'logout'] as const) {
  test('says nothing on ' + reason, async ($, on) => {
    const { processRuns } = await start($, on)
    await oneTurn($)
    await $.session.end({ ...LEAVE, reason })
    expect(processRuns).toEqual([])
  })
}

test('says nothing on Windows until its terminal write is verified', async ($, on) => {
  const { processRuns } = await start($, on, { sysname: 'Windows_NT' })
  await oneTurn($)
  await $.session.end(LEAVE)
  expect(processRuns).toEqual([])
})

test('a failed terminal write does not stop the session ending', async ($, on) => {
  await start($, on, {
    onProcessRun: () => {
      throw new Error('no terminal')
    },
  })
  await oneTurn($)
  const result = await $.session.end(LEAVE)
  expect(result.sessionId).toBe('abc123')
})

// A reload's session.start is not awaited by the engine: the owner can leave
// while it still reads the stored state.
for (const isWrapped of [false, true]) {
  test('an exit while a reload reads the store ' + (isWrapped ? 'stays silent for a wrapped session' : 'still reminds an unwrapped session'), async ($, on) => {
    const read = holdPoint()
    let isHolding = false
    const { clock, processRuns } = await start($, on, {
      onStateGet: () => {
        if (!isHolding) return
        isHolding = false
        return read.pause()
      },
    })
    if (isWrapped) {
      await $.prompt.submit({ text: '/wrap', wait: false })
      await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
      await completeWrapTurn($)
    } else {
      await oneTurn($)
    }
    isHolding = true
    const reload = $.session.start({ surface: 'terminal', isInteractive: true, cwd: '/work' })
    await read.isReached
    const ended = $.session.end(LEAVE)
    await clock.settle()
    read.release()
    await reload
    await ended
    expect(processRuns.length).toBe(isWrapped ? 0 : 1)
  })
}

const COMPLETED_SENTINEL = "That's a /wrap. Go ahead and close the session."
const CHAINED_SENTINEL =
  'That was a chained /wrap. Link 7 is closed; settle-and-cure-8 is already running in tmux. Open it with the command above; do not start another.'
const INTERRUPTED_SENTINEL =
  'That was an interrupted /wrap. The session is NOT in a clean wrap state - some items may still be dirty, uncommitted, or unsaved.'

function completeTurnWith($, answer: string) {
  return $.turn.complete({ turnId: 't1', answer, durationMs: 10, isAborted: false, reason: 'answer', usage: null })
}

async function wrapBySkill($) {
  await $.prompt.submit({ text: '/wrap', wait: false, origin: { kind: 'composer' } })
  await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
  await completeWrapTurn($)
}

// The skill is already in context after the first wrap, so the model wraps
// again without loading it: the closing sentinel is the only evidence.
for (const [label, sentinel] of [['completed', COMPLETED_SENTINEL], ['chained', CHAINED_SENTINEL]] as const) {
  test('says nothing when a later wrap ran without the skill loading again and closed with the ' + label + ' sentinel', async ($, on) => {
    const { processRuns, logged } = await start($, on)
    await wrapBySkill($)
    await $.prompt.submit({ text: 'one more thing', wait: false, origin: { kind: 'composer' } })
    await completeTurn($)
    await $.prompt.submit({ text: 'ok, wrap this session', wait: false, origin: { kind: 'composer' } })
    await completeTurnWith($, '## Wrap summary\n\nAll clean.\n\n' + sentinel + '\n')
    expect(logged[logged.length - 1]).toMatch(/already wrapped/)
    await $.session.end(LEAVE)
    expect(processRuns).toEqual([])
  })
}

test('an interrupted wrap sentinel is not a wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await oneTurn($)
  await $.prompt.submit({ text: 'wrap this session', wait: false, origin: { kind: 'composer' } })
  await completeTurnWith($, 'cancelled - completed: X / pending: Y\n\n' + INTERRUPTED_SENTINEL)
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
})

test('a closing sentinel quoted mid-answer is not a wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await $.prompt.submit({ text: 'what does the wrap print at the end?', wait: false, origin: { kind: 'composer' } })
  await completeTurnWith($, 'It ends with this line:\n\n' + COMPLETED_SENTINEL + '\n\nNothing was wrapped just now.')
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
})

test('a closing sentinel in an aborted turn or from a subagent is not a wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await oneTurn($)
  await $.turn.complete({ turnId: 't2', answer: COMPLETED_SENTINEL, durationMs: 10, isAborted: false, reason: 'answer', usage: null, agentId: 'sub-1' })
  await $.prompt.submit({ text: 'wrap', wait: false, origin: { kind: 'composer' } })
  await $.turn.complete({ turnId: 't3', answer: COMPLETED_SENTINEL, durationMs: 10, isAborted: true, reason: 'aborted', usage: null })
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
})

// A subagent's hand-back, another session's message and another plugin's
// prompt are not the owner coming back.
const NOT_THE_OWNER = [
  ['a peer message', { kind: 'peer' }],
  ['a peer SendMessage delivery', { kind: 'peer-send-message' }],
  ["another plugin's prompt", { kind: 'plugin', name: 'other-mod' }],
] as const

for (const [label, origin] of NOT_THE_OWNER) {
  test('says nothing when ' + label + ' lands during the wrap turn and again after it', async ($, on) => {
    const { processRuns } = await start($, on)
    await $.prompt.submit({ text: '/wrap', wait: false, origin: { kind: 'composer' } })
    await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
    await $.prompt.submit({ text: 'a report', wait: false, isMeta: true, origin, turnId: 't1' })
    await completeWrapTurn($)
    await $.prompt.submit({ text: 'another report', wait: false, isMeta: true, origin })
    await completeTurn($)
    await $.session.end(LEAVE)
    expect(processRuns).toEqual([])
  })
}

test("a plugin prompt submitted as the owner's own words clears a finished wrap", async ($, on) => {
  const { processRuns } = await start($, on)
  await wrapBySkill($)
  await $.prompt.submit({ text: 'keep going', wait: false, origin: { kind: 'plugin', name: 'other-mod', asUser: true } })
  await completeTurn($)
  await $.session.end(LEAVE)
  expect(processRuns.length).toBe(1)
})
