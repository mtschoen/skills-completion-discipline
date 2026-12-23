// Shared by the wrap mod's test files: stubs every call the mod makes and drives its mock clock.
import { mock } from 'claude-code/testing'

export const TICK_MS = 60000
export const FIFTY_MINUTES = 50 * 60000
export const TEN_MINUTES = 10 * 60000
export const ONE_MESSAGE = [{ role: 'user', text: 'hello', toolUses: [] }]
// The command path, which most cases drive; the default prompt is plain text
// and has cases of its own below.
export const WRAP_COMMAND = '/wrap --fast'

// Stubs every call the mod makes, records what it ran and showed, and starts
// the session. Returns the clock the test drives and the records.
export async function start(
  $,
  on,
  {
    tokens = 150000,
    isInteractive = true,
    env = {},
    useDefaultPrompt = false,
    onCommandRun = null,
    onPromptSubmit = null,
    onSkillPrompt = null,
    onUsage = null,
    onClockNow = null,
    sysname = 'Linux',
    onProcessRun = null,
    stored = new Map<string, unknown>(),
    failState = false,
    onStateSet = null,
    onStateGet = null,
    onEnvGet = null,
    deferStart = false,
  }: {
    tokens?: number
    isInteractive?: boolean
    env?: Record<string, string>
    useDefaultPrompt?: boolean
    onCommandRun?: (($, e: any) => Promise<any> | any) | null
    onPromptSubmit?: (($, e: any) => Promise<any> | any) | null
    onSkillPrompt?: (($, e: any) => Promise<any> | any) | null
    onUsage?: (() => Promise<any> | any) | null
    onClockNow?: ((nowMs: number) => Promise<any> | any) | null
    sysname?: string
    onProcessRun?: (() => void) | null
    stored?: Map<string, unknown>
    failState?: boolean | (() => boolean)
    // Runs after a state write reaches the store (or is refused), before its
    // acknowledgement returns; a test holds the acknowledgement by returning a promise.
    onStateSet?: ((value: unknown) => Promise<any> | any) | null
    // Runs when a state read arrives, before it answers; a test holds the read
    // by returning a promise, and learns that the read was reached by being called.
    onStateGet?: ((value: unknown) => Promise<any> | any) | null
    // The same for each environment read, by variable name; an answer it
    // returns replaces the environment's
    onEnvGet?: ((name: string) => Promise<any> | any) | null
    // Delivers session.start without waiting for it: `started` settles when it does
    deferStart?: boolean
  } = {}
) {
  let clockNowHandler: any = null
  const wrappedOn = (event: string, handler: any) => {
    if (event === 'clock.now') {
      clockNowHandler = handler
      return on(event, async (...args: any[]) => {
        const result = clockNowHandler(...args)
        if (onClockNow) {
          // An answer of the test's own (such as `{ deny }`) replaces the clock's
          const replaced = await onClockNow(result?.value)
          if (replaced !== undefined) return replaced
        }
        return result
      })
    }
    if (event === 'env.get') {
      return on(event, async ($: any, e: any, ...rest: any[]) => {
        // An answer of the test's own (such as `{ value }`) replaces the environment's
        const replaced = onEnvGet ? await onEnvGet(e.name) : undefined
        if (replaced !== undefined) return replaced
        return handler($, e, ...rest)
      })
    }
    return on(event, handler)
  }
  const isStateFailing = () => (typeof failState === 'function' ? failState() : failState)
  const clock = mock.clock(wrappedOn)
  mock.env(wrappedOn as any, useDefaultPrompt ? env : { WRAP_MOD_PROMPT: WRAP_COMMAND, ...env })
  const ran: string[] = []
  const submitted: string[] = []
  const contexts: (readonly string[])[] = []
  const processRuns: string[][] = []
  const logged: string[] = []
  const statuses: string[] = []
  const stateWrites: unknown[] = []
  const stateOperations: string[] = []
  on('session.start', () => ({ cwd: '/work' }))
  on('session.end', () => ({ sessionId: 'abc123' }))
  on('turn.start', ($, e) => ({ turnId: e.turnId }))
  on('turn.complete', () => ({ text: '' }))
  on('skill.prompt', async ($, e) => {
    if (onSkillPrompt) return await onSkillPrompt($, e)
    return { text: e.text }
  })
  on('ui.render', ($, e) => ({ type: 'Text', children: [(e.props.modes ?? []).join(' & ')] }))
  on('session.compact', () => ({ messages: ONE_MESSAGE }))
  on('session.usage', async () => {
    if (onUsage) return await onUsage()
    return { value: { context: { tokens, window: 1000000, percent: 15 }, rateLimits: [] } }
  })
  on('command.run', async ($, e) => {
    ran.push('/' + e.command + (e.args ? ' ' + e.args : ''))
    if (onCommandRun) return await onCommandRun($, e)
    return { text: '' }
  })
  on('prompt.submit', async ($, e) => {
    submitted.push(e.text)
    contexts.push(e.context ?? [])
    if (onPromptSubmit) return await onPromptSubmit($, e)
    return { text: e.text }
  })
  on('ui.log', ($, e) => {
    logged.push(e.text)
    return { value: undefined }
  })
  on('ui.status', ($, e) => {
    statuses.push(e.text)
    return { value: undefined }
  })
  on('process.run', ($, e) => {
    processRuns.push([...e.argv])
    if (onProcessRun) onProcessRun()
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('session.machine', () => ({
    value: { sysname, release: '1', machine: 'x86_64', packageManagers: [], runtimes: [] },
  }))
  on('state.get', async ($, e) => {
    stateOperations.push('get')
    if (isStateFailing()) return { deny: 'state unavailable' }
    const value = stored.get(e.key)
    if (onStateGet) await onStateGet(value)
    return { value: { value, version: stored.has(e.key) ? 1 : 0 } }
  })
  on('state.set', async ($, e) => {
    const isFailing = isStateFailing()
    if (!isFailing) stored.set(e.key, e.value)
    stateWrites.push(e.value)
    if (onStateSet) await onStateSet(e.value)
    stateOperations.push('acknowledged')
    if (isFailing) return { deny: 'state unavailable' }
    return { value: { isSet: true, version: 1 } }
  })
  const started = $.session.start({ surface: isInteractive ? 'terminal' : null, isInteractive, cwd: '/work' })
  if (!deferStart) await started
  return { started, clock, ran, submitted, contexts, logged, statuses, processRuns, stored, stateWrites, stateOperations }
}

// One held step. The held hook returns `pause()`; `isReached` resolves once it
// was called, which is how a test knows the event got that far, and `release`
// lets it go on.
export function holdPoint() {
  let release: any = null
  let reached: any = null
  const isReached = new Promise<void>((resolve) => { reached = resolve })
  return {
    isReached,
    pause: () => {
      reached()
      return new Promise<void>((resolve) => { release = resolve })
    },
    release: () => release(),
  }
}

export function startTurn($, overrides: Record<string, unknown> = {}) {
  return $.turn.start({ text: '', turnId: 't1', ...overrides })
}

export function completeTurn($) {
  return $.turn.complete({ turnId: 't1', answer: 'done', durationMs: 10, isAborted: false, reason: 'answer', usage: null })
}

// The turn a finished wrap ends: its last line is the closing sentinel
export function completeWrapTurn($) {
  return $.turn.complete({ turnId: 't1', answer: "Wrap summary.\n\nThat's a /wrap. Go ahead and close the session.", durationMs: 10, isAborted: false, reason: 'answer', usage: null })
}

export function runWrapSkill($) {
  return $.skill.prompt({ skill: 'wrap', text: 'wrap skill body', frontmatter: {}, source: 'userSettings' })
}
