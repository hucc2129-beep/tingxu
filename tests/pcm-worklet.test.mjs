import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

function processor(rate) {
  let Processor
  const messages = []
  class AudioWorkletProcessor {
    port = { postMessage: data => messages.push(data), onmessage: undefined }
  }
  vm.runInNewContext(readFileSync(new URL('../public/pcm-worklet.js', import.meta.url), 'utf8'), {
    AudioWorkletProcessor, sampleRate: rate,
    registerProcessor: (_name, value) => { Processor = value },
  })
  return { worklet: new Processor(), messages }
}

for (const rate of [16000, 44100, 48000]) {
  test(`${rate} Hz capture preserves sample count and interpolation across 128-frame boundaries`, () => {
    const { worklet, messages } = processor(rate)
    const input = Float32Array.from({ length: rate }, (_, i) => .65 * Math.sin(2 * Math.PI * 711 * i / rate))
    for (let i = 0; i < input.length; i += 128) worklet.process([[input.subarray(i, i + 128)]])
    worklet.port.onmessage({ data: 'flush' })
    assert.equal(messages.at(-1), 'flushed')
    const samples = messages.filter(m => m !== 'flushed').flatMap(m => Array.from(new Int16Array(m)))
    assert.equal(samples.length, 16000)
    for (let i = 0; i < samples.length; i++) {
      const position = i * rate / 16000, left = Math.floor(position), fraction = position - left
      const value = input[left] + (input[Math.min(left + 1, input.length - 1)] - input[left]) * fraction
      const expected = Math.trunc(value * (value < 0 ? 32768 : 32767))
      assert.ok(Math.abs(samples[i] - expected) <= 1, `sample ${i}: ${samples[i]} vs ${expected}`)
    }
    assert.ok(messages.filter(m => m !== 'flushed').every(m => m.byteLength <= 3200))
  })
}

test('flush includes the short tail once and stops subsequent capture', () => {
  const { worklet, messages } = processor(16000)
  worklet.process([[new Float32Array(128).fill(.5)]])
  assert.equal(messages.length, 0)
  worklet.port.onmessage({ data: 'flush' })
  assert.equal(new Int16Array(messages[0]).length, 128)
  assert.equal(messages[1], 'flushed')
  worklet.process([[new Float32Array(128).fill(.8)]])
  worklet.port.onmessage({ data: 'flush' })
  assert.equal(messages.filter(m => m !== 'flushed').length, 1)
})
