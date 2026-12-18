import { ref } from 'vue'
import { api, clock, type Language, type Mode, type RealtimeSpeakers, type Segment } from './api'

export function useRecorder() {
  const active = ref(false), stopping = ref(false), seconds = ref(0), level = ref(0)
  const partial = ref(''), segments = ref<Partial<Segment>[]>([]), taskId = ref('')
  const speaker = ref('发言人 1'), partialSpeaker = ref(''), speakerChanging = ref(false)
  let speakerMode: RealtimeSpeakers = 'auto'
  let context: AudioContext | undefined, stream: MediaStream | undefined, socket: WebSocket | undefined
  let processor: AudioWorkletNode | undefined, timer: ReturnType<typeof setInterval> | undefined
  let connectionTimeout: ReturnType<typeof setTimeout> | undefined
  let flushTimeout: ReturnType<typeof setTimeout> | undefined, finishTimeout: ReturnType<typeof setTimeout> | undefined
  let flushed: (() => void) | undefined, finish: (() => void) | undefined
  let rejectStart: ((reason: Error) => void) | undefined, request: AbortController | undefined
  let onError: (message: string) => void = () => {}
  let generation = 0, starting = false, reportedError = false
  let stopPromise: Promise<void> | undefined
  let speakerRequest: { name: string; resolve: () => void; reject: (error: Error) => void; timeout: ReturnType<typeof setTimeout> } | undefined

  function completeSpeaker(error?: Error) {
    const pending = speakerRequest
    speakerRequest = undefined; speakerChanging.value = false
    if (!pending) return
    clearTimeout(pending.timeout)
    if (error) pending.reject(error)
    else pending.resolve()
  }

  async function setSpeaker(value: string) {
    const name = value.trim()
    if (!name || name.length > 40 || /[\x00-\x1f]/.test(name)) throw new Error('发言人名称需要为 1–40 个字符。')
    if (!active.value || stopping.value || socket?.readyState !== WebSocket.OPEN) throw new Error('请在录音进行中切换发言人。')
    if (speakerChanging.value) throw new Error('正在切换发言人，请稍后。')
    if (speaker.value === name) return
    const ws = socket
    speakerChanging.value = true
    await new Promise<void>((resolve, reject) => {
      const timeout = setTimeout(() => completeSpeaker(new Error('发言人切换未确认，请重试。')), 5000)
      speakerRequest = { name, resolve, reject, timeout }
      try { ws.send(JSON.stringify({ type: 'speaker', speaker: name })) }
      catch { completeSpeaker(new Error('无法发送发言人切换，请检查连接。')) }
    })
  }

  function cleanup(reason = new Error('录音已停止。')) {
    completeSpeaker(reason)
    generation++
    starting = false; active.value = false; stopping.value = false; level.value = 0
    clearInterval(timer); clearTimeout(connectionTimeout); clearTimeout(flushTimeout); clearTimeout(finishTimeout)
    timer = connectionTimeout = flushTimeout = finishTimeout = undefined
    request?.abort(); request = undefined
    stream?.getTracks().forEach(track => track.stop()); stream = undefined
    if (processor) { processor.port.onmessage = null; processor.disconnect(); processor = undefined }
    context?.close().catch(() => {}); context = undefined
    const ws = socket; socket = undefined
    if (ws) {
      ws.onmessage = ws.onerror = ws.onclose = null
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) ws.close()
    }
    const reject = rejectStart, flush = flushed, complete = finish
    rejectStart = flushed = finish = undefined
    partial.value = ''; partialSpeaker.value = ''
    reject?.(reason); flush?.(); complete?.()
  }

  function fail(message: string) {
    if (!reportedError) { reportedError = true; onError(message) }
    cleanup(new Error(message))
  }

  async function start(language: Language, display_mode: Mode, errorHandler: (message: string) => void, maxMinutes = 30, speakers: RealtimeSpeakers = 'auto') {
    if (starting || active.value || stopping.value) return
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) throw new Error('麦克风需要 HTTPS 或 localhost 环境，请使用安全地址访问。')
    if (!window.AudioContext || !window.AudioWorkletNode) throw new Error('浏览器不支持实时音频采集，请使用新版 Chrome、Edge 或 Safari。')
    cleanup()
    speakerMode = speakers
    const run = generation
    starting = true; reportedError = false; onError = errorHandler
    const assertCurrent = () => { if (run !== generation) throw new Error('录音已取消。') }
    try {
      // Resume during the start gesture, before waiting for the cloud connection.
      const audio = new AudioContext(); context = audio
      await audio.resume()
      assertCurrent()
      const media = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } }).catch((e: DOMException) => {
        throw new Error(e.name === 'NotAllowedError' ? '麦克风未授权。请点击地址栏权限图标，允许使用麦克风后重试。' : e.name === 'NotFoundError' ? '没有找到麦克风，请连接设备后重试。' : '无法打开麦克风，请检查是否被其他应用占用。')
      })
      if (run !== generation) { media.getTracks().forEach(track => track.stop()); assertCurrent() }
      stream = media
      await audio.audioWorklet.addModule('/pcm-worklet.js')
      assertCurrent()
      request = new AbortController()
      const session = await api<{ id: string }>('/realtime/sessions', { method: 'POST', signal: request.signal, body: JSON.stringify({ language, display_mode, speakers }) })
      assertCurrent()
      taskId.value = session.id; segments.value = []; partial.value = ''; partialSpeaker.value = ''; speaker.value = speakers === 'auto' ? '' : '发言人 1'; seconds.value = 0
      const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/api/realtime/sessions/${session.id}/stream`)
      socket = ws
      await new Promise<void>((resolve, reject) => {
        rejectStart = reject
        connectionTimeout = setTimeout(() => fail('实时服务连接超时，请稍后重试。'), 35000)
        ws.onmessage = event => {
          if (run !== generation) return
          let data: { type?: string; text?: string; speaker?: string | null; command?: string; message?: string; error?: string; status?: string; segment?: Partial<Segment> }
          try { data = JSON.parse(event.data) } catch { fail('实时服务返回了无法识别的消息。'); return }
          if (data.type === 'ready') {
            if (data.speaker) speaker.value = data.speaker
            clearTimeout(connectionTimeout); connectionTimeout = undefined; rejectStart = undefined; resolve()
          } else if (data.type === 'speaker' && data.speaker) {
            speaker.value = data.speaker
            if (speakerRequest?.name === data.speaker) completeSpeaker()
          } else if (data.type === 'control_error' && data.command === 'speaker') {
            completeSpeaker(new Error(data.message || '发言人切换未完成。'))
          } else if (data.type === 'error') {
            fail(data.message || '实时服务返回错误。')
          } else if (data.type === 'partial') {
            partial.value = data.text || ''
            partialSpeaker.value = partial.value ? data.speaker || (speakerMode === 'auto' ? '' : speaker.value) : ''
          } else if (data.type === 'segment' && data.segment) {
            partial.value = ''; partialSpeaker.value = ''
            const existing = segments.value.find(s => s.id === data.segment!.id)
            if (existing) Object.assign(existing, data.segment)
            else segments.value.push(data.segment)
          } else if ((data.type === 'translation' || data.type === 'speaker_update') && data.segment) {
            const segment = segments.value.find(s => s.id === data.segment!.id)
            if (segment) {
              const update = { ...data.segment }
              if (update.speaker_status === 'pending' && segment.speaker_status && segment.speaker_status !== 'pending') {
                delete update.speaker; delete update.speaker_status; delete update.speaker_confidence; delete update.speaker_note
              }
              Object.assign(segment, update)
            }
          } else if (data.type === 'finishing') {
            stopping.value = true
            clearInterval(timer); timer = undefined; level.value = 0
            stream?.getTracks().forEach(track => track.stop())
            processor?.disconnect()
            clearTimeout(finishTimeout)
            finishTimeout = setTimeout(() => fail('等待最后一句超时，已确认的文字已保留。'), 45000)
          } else if (data.type === 'done') {
            if (data.status === 'interrupted') fail(data.error || '实时录音已中断，已确认的文字已保留。')
            else cleanup()
          }
        }
        ws.onerror = () => { if (run === generation) fail('无法连接实时服务，请检查网络和实时服务配置。') }
        ws.onclose = () => {
          if (run === generation) fail(starting ? '实时服务未能建立会话，请检查实时模型和接口配置。' : '连接已中断，已确认的文字已保留。请查看本次记录或重新开始。')
        }
      })
      assertCurrent()
      const source = audio.createMediaStreamSource(media)
      processor = new AudioWorkletNode(audio, 'pcm-processor', { channelCount: 1, channelCountMode: 'explicit' })
      const analyser = audio.createAnalyser(); analyser.fftSize = 256
      const silence = audio.createGain(); silence.gain.value = 0
      source.connect(analyser); source.connect(processor); processor.connect(silence); silence.connect(audio.destination)
      processor.port.onmessage = event => {
        if (run !== generation) return
        if (event.data === 'flushed') { flushed?.(); return }
        if (ws.readyState === WebSocket.OPEN) {
          if (ws.bufferedAmount > 160000) { fail('网络发送过慢，录音已停止，已确认的文字已保留。'); return }
          ws.send(event.data)
        }
      }
      media.getAudioTracks().forEach(track => track.addEventListener('ended', () => {
        if (run === generation && !stopping.value) fail('麦克风已断开，已确认的文字已保留，请连接设备后重试。')
      }))
      starting = false; active.value = true
      const startTime = Date.now(), data = new Uint8Array(analyser.frequencyBinCount)
      timer = setInterval(() => {
        seconds.value = Math.floor((Date.now() - startTime) / 1000)
        analyser.getByteFrequencyData(data); level.value = data.reduce((a, b) => a + b, 0) / data.length / 128
        if (seconds.value >= maxMinutes * 60) void stop()
      }, 120)
    } catch (error) {
      if (run === generation) cleanup()
      throw error
    }
  }

  async function stop() {
    if (stopping.value) return stopPromise
    if (!active.value) return
    stopping.value = true
    clearInterval(timer); timer = undefined; level.value = 0
    const run = generation
    const completion = new Promise<void>(resolve => { finish = resolve })
    stopPromise = completion
    await new Promise<void>(resolve => {
      flushed = () => { clearTimeout(flushTimeout); flushTimeout = undefined; flushed = undefined; resolve() }
      flushTimeout = setTimeout(() => fail('音频采集未能正常结束，已确认的文字已保留。'), 2000)
      processor?.port.postMessage('flush')
    })
    if (run === generation) {
      stream?.getTracks().forEach(track => track.stop())
      processor?.disconnect()
      if (socket?.readyState === WebSocket.OPEN) {
        // All PCM messages precede this command on the same WebSocket.
        socket.send(JSON.stringify({ type: 'finish' }))
        clearTimeout(finishTimeout)
        finishTimeout = setTimeout(() => fail('等待最后一句超时，已确认的文字已保留，请在历史记录中查看。'), 45000)
      } else fail('实时连接已中断，已确认的文字已保留。')
    }
    await completion
    if (stopPromise === completion) stopPromise = undefined
  }
  return { active, stopping, seconds, level, partial, partialSpeaker, speaker, speakerChanging, segments, taskId, start, stop, setSpeaker, cleanup, clock }
}
