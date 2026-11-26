import { expect, test } from 'claude-code/testing'
import { start, completeTurn, holdPoint } from './harness'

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
  await completeTurn($)
  await $.session.end(LEAVE)
  expect(processRuns).toEqual([])
})

for (const command of ['exit', 'quit']) {
  test('says nothing when the ' + command + ' command arrives between the wrap and the end', async ($, on) => {
    const { processRuns } = await start($, on)
    await $.prompt.submit({ text: '/wrap', wait: false })
    await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
    await completeTurn($)
    await $.command.run({ command, args: '' })
    await $.session.end(LEAVE)
    expect(processRuns).toEqual([])
  })
}

test('speaks again when the owner prompted after the wrap', async ($, on) => {
  const { processRuns } = await start($, on)
  await $.prompt.submit({ text: '/wrap', wait: false })
  await $.skill.prompt({ skill: 'wrap', text: 'wrap body', args: '' })
  await completeTurn($)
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
      await completeTurn($)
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
