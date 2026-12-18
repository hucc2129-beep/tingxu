import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const source = ts.transpileModule(readFileSync(new URL('../src/lib/recorder.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText

function setup({ delayedMedia = false } = {}) {
  const sockets = [], processors = [], errors = [], timers = new Map()
  let nextTimer = 0, provideMedia
  const track = { stopped: false, stop() { this.stopped = true }, addEventListener() {} }
  const media = { getTracks: () => [track], getAudioTracks: () => [track] }
  const node = { connect() {}, disconnect() {} }
  class AudioContext {
    audioWorklet = { addModule: async () => {} }
    destination = node
    resume() { return Promise.resolve() }
    close() { return Promise.resolve() }
    createMediaStreamSource() { return node }
    createGain() { return { ...node, gain: { value: 1 } } }
    createAnalyser() { return { ...node, fftSize: 256, frequencyBinCount: 128, getByteFrequencyData() {} } }
  }
  class AudioWorkletNode {
    constructor() {
      processors.push(this)
      this.port = {
        onmessage: undefined,
        postMessage: () => {
          // Flush a short remainder before acknowledging it.
          this.port.onmessage?.({ data: new ArrayBuffer(12) })
          this.port.onmessage?.({ data: 'flushed' })
        },
      }
    }
    disconnect() {}
    connect() {}
  }
  class WebSocket {
    static OPEN = 1; static CONNECTING = 0; static CLOSED = 3
    readyState = 1; bufferedAmount = 0; sent = []
    constructor() { sockets.push(this) }
    send(data) { this.sent.push(data) }
    close() { this.readyState = 3 }
    message(data) { this.onmessage?.({ data: JSON.stringify(data) }) }
    disconnect() { this.readyState = 3; this.onclose?.() }
  }
  const exports = {}
  const setTimer = callback => { timers.set(++nextTimer, callback); return nextTimer }
  vm.runInNewContext(source, {
    exports, require: name => name === 'vue' ? { ref: value => ({ value }) } : {
      api: async () => ({ id: 'recording-test' }), clock: () => '',
    },
    window: { isSecureContext: true, AudioContext, AudioWorkletNode },
    navigator: { mediaDevices: { getUserMedia: () => delayedMedia ? new Promise(resolve => { provideMedia = resolve }) : Promise.resolve(media) } },
    location: { protocol: 'http:', host: 'localhost:5173' },
    AudioContext, AudioWorkletNode, WebSocket, AbortController, ArrayBuffer,
    setTimeout: setTimer, setInterval: setTimer,
    clearTimeout: id => timers.delete(id), clearInterval: id => timers.delete(id),
  })
  const recorder = exports.useRecorder()
  return { recorder, sockets, processors, track, errors, timers,
    start: () => recorder.start('zh', 'original', message => errors.push(message)),
    resolveMedia: () => provideMedia(media),
  }
}

async function nextTurn() { await new Promise(resolve => setImmediate(resolve)) }
async function ready(env) {
  const startup = env.start()
  await nextTurn()
  assert.equal(env.sockets.length, 1)
  env.sockets[0].message({ type: 'ready' })
  await startup
  assert.equal(env.recorder.active.value, true)
  return env.sockets[0]
}

test('stop flushes remaining PCM before finish, keeps the final segment and releases resources', async () => {
  const env = setup(), ws = await ready(env)
  ws.message({ type: 'segment', segment: { id: 1, original: '第一句' } })
  ws.message({ type: 'segment', segment: { id: 1, original: '第一句' } })
  assert.equal(env.recorder.segments.value.length, 1)
  const stopping = env.recorder.stop()
  await nextTurn()
  assert.equal(env.track.stopped, true)
  assert.equal(env.recorder.stopping.value, true)
  assert.equal(ws.sent[0].byteLength, 12)
  assert.equal(JSON.parse(ws.sent[1]).type, 'finish')
  ws.message({ type: 'segment', segment: { id: 2, original: '停止时的最后一句' } })
  ws.message({ type: 'done', status: 'succeeded' })
  await stopping
  assert.equal(env.recorder.segments.value[1].original, '停止时的最后一句')
  assert.equal(env.recorder.taskId.value, 'recording-test')
  assert.equal(env.recorder.active.value, false)
  assert.equal(env.recorder.stopping.value, false)
  assert.equal(env.timers.size, 0)
  assert.equal(env.errors.length, 0)
})

for (const kind of ['error', 'disconnect', 'interrupted']) {
  test(`${kind} while finishing resolves stop and keeps confirmed text`, async () => {
    const env = setup(), ws = await ready(env)
    ws.message({ type: 'segment', segment: { id: 1, original: '已确认文字' } })
    const stopping = env.recorder.stop()
    await nextTurn()
    if (kind === 'disconnect') ws.disconnect()
    else ws.message(kind === 'error' ? { type: 'error', message: '云端错误' } : { type: 'done', status: 'interrupted', error: '会话中断' })
    await stopping
    assert.equal(env.errors.length, 1)
    assert.equal(env.recorder.segments.value[0].original, '已确认文字')
    assert.equal(env.recorder.active.value, false)
    assert.equal(env.recorder.stopping.value, false)
    assert.equal(env.timers.size, 0)
  })
}

test('cancelled startup stops a microphone permission request that resolves later', async () => {
  const env = setup({ delayedMedia: true }), startup = env.start()
  const cancelled = assert.rejects(startup, /录音已取消/)
  await nextTurn()
  env.recorder.cleanup()
  env.resolveMedia()
  await cancelled
  assert.equal(env.track.stopped, true)
  assert.equal(env.sockets.length, 0)
  assert.equal(env.recorder.active.value, false)
})

test('cleanup rejects a pending connection and ignores late ready events', async () => {
  const env = setup(), startup = env.start()
  const cancelled = assert.rejects(startup, /录音已停止/)
  await nextTurn()
  const oldMessage = env.sockets[0].onmessage
  env.recorder.cleanup()
  oldMessage({ data: JSON.stringify({ type: 'ready' }) })
  await cancelled
  assert.equal(env.recorder.active.value, false)
  assert.equal(env.track.stopped, true)
  assert.equal(env.timers.size, 0)
})

test('network backpressure stops capture and reports a single actionable error', async () => {
  const env = setup(), ws = await ready(env)
  ws.bufferedAmount = 160001
  env.processors[0].port.onmessage({ data: new ArrayBuffer(3200) })
  assert.equal(env.recorder.active.value, false)
  assert.equal(env.track.stopped, true)
  assert.equal(env.errors.length, 1)
  assert.match(env.errors[0], /网络发送过慢/)
  assert.equal(ws.sent.length, 0)
})

test('server duration limit stops the microphone while waiting for the final transcript', async () => {
  const env = setup(), ws = await ready(env)
  ws.message({ type: 'finishing', reason: 'duration_limit' })
  assert.equal(env.track.stopped, true)
  assert.equal(env.recorder.stopping.value, true)
  ws.message({ type: 'segment', segment: { id: 1, original: '达到时限时的最后一句' } })
  ws.message({ type: 'done', status: 'succeeded' })
  assert.equal(env.recorder.segments.value[0].original, '达到时限时的最后一句')
  assert.equal(env.recorder.active.value, false)
  assert.equal(env.timers.size, 0)
  assert.equal(env.errors.length, 0)
})

test('server duration limit arriving during manual stop clears both finish timers', async () => {
  const env = setup(), ws = await ready(env)
  const stopping = env.recorder.stop()
  await nextTurn()
  ws.message({ type: 'finishing', reason: 'duration_limit' })
  ws.message({ type: 'done', status: 'succeeded' })
  await stopping
  assert.equal(env.timers.size, 0)
  assert.equal(env.errors.length, 0)
})
