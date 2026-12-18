import type { ObjectDirective } from 'vue'

const observers = new WeakMap<HTMLTextAreaElement, ResizeObserver>()
const lastSnapshot = new WeakMap<HTMLTextAreaElement, { value: string; fontSize: string }>()
let measureContext: CanvasRenderingContext2D | null | undefined

function resize(element: HTMLTextAreaElement) {
  const style = getComputedStyle(element)
  const parent = element.parentElement
  if (parent) {
    const parentStyle = getComputedStyle(parent)
    measureContext ??= document.createElement('canvas').getContext('2d')
    if (measureContext) {
      measureContext.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`
      const spacing = parseFloat(style.letterSpacing) || 0
      const textWidth = element.value.split('\n').reduce((width, line) => Math.max(width,
        measureContext!.measureText(line.replace(/\t/g, '    ')).width + Math.max(0, line.length - 1) * spacing), 0)
      const inset = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
        + parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth)
      const available = parent.clientWidth - parseFloat(parentStyle.paddingLeft) - parseFloat(parentStyle.paddingRight)
      element.style.width = `${Math.min(available, Math.max(parseFloat(style.minWidth) || 0, Math.ceil(textWidth + inset + 3)))}px`
    }
  }
  element.style.height = 'auto'
  const border = element.offsetHeight - element.clientHeight
  element.style.height = `${element.scrollHeight + border}px`
  lastSnapshot.set(element, { value: element.value, fontSize: style.fontSize })
}

export const vAutoGrow: ObjectDirective<HTMLTextAreaElement> = {
  mounted(element) {
    resize(element)
    element.addEventListener('input', onInput)
    if (typeof ResizeObserver === 'undefined') return
    const container = element.parentElement || element
    let width = container.getBoundingClientRect().width
    const observer = new ResizeObserver(() => {
      const nextWidth = container.getBoundingClientRect().width
      if (nextWidth !== width) { width = nextWidth; resize(element) }
    })
    observer.observe(container)
    observers.set(element, observer)
  },
  updated(element) {
    const previous = lastSnapshot.get(element)
    const fontSize = getComputedStyle(element).fontSize
    if (!previous || previous.value !== element.value || previous.fontSize !== fontSize) {
      resize(element)
    }
  },
  beforeUnmount(element) {
    element.removeEventListener('input', onInput)
    observers.get(element)?.disconnect()
    observers.delete(element)
    lastSnapshot.delete(element)
  },
}

function onInput(event: Event) { resize(event.currentTarget as HTMLTextAreaElement) }
