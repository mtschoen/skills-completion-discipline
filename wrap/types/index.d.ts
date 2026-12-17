// What the wrap mod keeps for the session so a mod reload does not forget it.
export type WrapSession = {
  isWrapDone: boolean
  turnsCompleted: number
  isNudgeFired: boolean
  isCeilingNudgeFired?: boolean
}

declare module 'claude-code' {
  interface PluginState {
    wrap: { session: WrapSession }
  }
}
