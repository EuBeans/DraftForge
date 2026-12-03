import { describe, expect, it } from 'vitest'
import { displayUserText, rootRequest } from './promptDisplay'

describe('displayUserText', () => {
  it('shows only the chosen answer of a clarification reply', () => {
    const sent = 'what should we add in this studio\n\nYou asked: The studio is a 24 m × 15 m open shell. ' +
      'What should I lay out first?\nMy answer: Lay out the main studio room across the full 24 m × 15 m'
    expect(displayUserText(sent)).toEqual({
      text: 'Lay out the main studio room across the full 24 m × 15 m', label: 'Answer' })
    expect(displayUserText('You asked: How?\nMy answer: Raise the seat count')).toEqual({
      text: 'Raise the seat count', label: 'Answer' })
  })

  it('summarizes a resolve request and leaves ordinary prompts unchanged', () => {
    const sent = 'My last request was: "add tables". It failed with these problems:\n- a overlaps b\n- c\n' +
      'Resolve them: move, rotate, resize or remove things first.'
    expect(displayUserText(sent)).toEqual({
      text: 'Resolve the 2 problems with my last request.', label: 'Ask AI to resolve' })
    expect(displayUserText('Move the door.\nMy answer: maybe')).toEqual({ text: 'Move the door.\nMy answer: maybe', label: null })
  })

  it('unwraps nested resolve prompts back to the original request', () => {
    const wrap = (inner: string, problem: string) =>
      `My last request was: "${inner}". It failed with these problems:\n- ${problem}\n` +
      'Resolve them: move, rotate, resize or remove things first.'
    const original = 'add desks\n\nYou asked: Which "studio" use?\nMy answer: Design studio'
    expect(rootRequest(wrap(wrap(original, 'No approved symbol'), 'Model-call budget exhausted'))).toBe(original)
    expect(rootRequest('Move the door.')).toBe('Move the door.')
  })
})
