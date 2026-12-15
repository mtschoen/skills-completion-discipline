// The closing lines the wrap skill ends its summary with (SKILL.md, Phase 4).
// A turn whose answer ends in one ran the wrap to its end, whether or not the
// skill loaded during that turn: once the skill is in context the model wraps
// again without loading it, so the skill expanding is not the only evidence.
// The interrupted sentinel is left out on purpose: that wrap did not finish.

const COMPLETED_SENTINEL = "That's a /wrap. Go ahead and close the session."
const CHAINED_SENTINEL_START = 'That was a chained /wrap. Link '

function lastLine(answer) {
  const lines = answer.split('\n')
  for (let index = lines.length - 1; index >= 0; index--) {
    const line = lines[index].trim()
    if (line) return line
  }
  return ''
}

// Only the answer's last line counts, so a sentinel quoted in passing is not a wrap
export function endsWithClosingSentinel(answer) {
  if (typeof answer !== 'string') return false
  const line = lastLine(answer)
  return line.includes(COMPLETED_SENTINEL) || line.includes(CHAINED_SENTINEL_START)
}
