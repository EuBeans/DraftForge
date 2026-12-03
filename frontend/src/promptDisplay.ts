const ANSWER_PATTERN = /\nYou asked: [\s\S]*\nMy answer: ([\s\S]*)$/
const RESOLVE_PATTERN = /^(?:My last request was: "[\s\S]*"\. )?It failed with these problems:\n([\s\S]*?)\nResolve them:/

/** Answer and resolve buttons send the model extra context; the thread shows only what the user chose. */
export function displayUserText(text: string): { text: string; label: string | null } {
  const answer = ANSWER_PATTERN.exec(text) ?? (text.startsWith('You asked: ') ? /\nMy answer: ([\s\S]*)$/.exec(text) : null)
  if (answer) return { text: answer[1].trim(), label: 'Answer' }
  const resolve = RESOLVE_PATTERN.exec(text)
  if (resolve) {
    const count = resolve[1].split('\n').filter((line) => line.startsWith('- ')).length
    return {
      text: count === 1 ? 'Resolve the problem with my last request.' : `Resolve the ${count} problems with my last request.`,
      label: 'Ask AI to resolve',
    }
  }
  return { text, label: null }
}

const RESOLVE_WRAPPER = /^My last request was: "([\s\S]*)"\. It failed with these problems:\n[\s\S]*?\nResolve them:[\s\S]*$/

/** The request a resolve prompt wraps, unwrapped repeatedly so retries never nest. */
export function rootRequest(text: string): string {
  let current = text
  for (let match = RESOLVE_WRAPPER.exec(current); match; match = RESOLVE_WRAPPER.exec(current)) {
    current = match[1]
  }
  return current
}
