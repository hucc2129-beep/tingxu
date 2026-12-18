import { ref } from 'vue'
import { type Language, type Mode, type RealtimeSpeakers } from './api'
import { useRecorder } from './recorder'

// Keep the microphone and WebSocket alive when the setup page hands off to
// the live transcript page. The live page owns cleanup after that handoff.
export const realtimeSession = {
  recorder: useRecorder(),
  language: ref<Language>('zh'),
  mode: ref<Mode>('original'),
  speakers: ref<RealtimeSpeakers>('auto'),
  error: ref(''),
  starting: ref(false),
}

export async function startRealtime(language: Language, mode: Mode, maxMinutes = 30, speakers: RealtimeSpeakers = 'auto') {
  const session = realtimeSession
  if (session.starting.value || session.recorder.active.value || session.recorder.stopping.value) return
  session.language.value = language
  session.mode.value = mode
  session.speakers.value = speakers
  session.error.value = ''
  session.recorder.taskId.value = ''
  session.recorder.segments.value = []
  session.recorder.partial.value = ''
  session.starting.value = true
  try {
    await session.recorder.start(language, mode, message => { session.error.value = message }, maxMinutes, speakers)
  } catch (error) {
    session.error.value = (error as Error).message
    throw error
  } finally {
    session.starting.value = false
  }
}
