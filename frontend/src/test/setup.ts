import '@testing-library/jest-dom/vitest'

// jsdom lacks the layout and pointer APIs that Radix popovers and selects call.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver

const elementProto = Element.prototype as Element & Record<string, unknown>
elementProto.hasPointerCapture ??= () => false
elementProto.setPointerCapture ??= () => {}
elementProto.releasePointerCapture ??= () => {}
elementProto.scrollIntoView ??= () => {}

window.matchMedia ??= (query: string) =>
  ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  }) as MediaQueryList
