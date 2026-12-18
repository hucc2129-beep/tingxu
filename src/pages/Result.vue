<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute } from 'vue-router'
import Icon from '../components/Icon.vue'
import TranscriptInsights from '../components/TranscriptInsights.vue'
import { vAutoGrow } from '../lib/autoGrow'
import { createSpeakerColors, speakerStyle as colorsForSpeaker } from '../lib/speakers'
import { api, authReady, capabilities, clock, date, dominantLanguage, languageNames, statusNames, toast, user, type Mode, type Task, type Segment, type TranscriptInsights as Insights } from '../lib/api'
const route = useRoute(), task = ref<Task | null>(null), loading = ref(true), error = ref(''), saving = ref(false), saved = ref(false), dirty = ref(false)
const search = ref(''), mode = ref<Mode>('original'), showOriginal = ref(false), exportFormat = ref('txt'), exporting = ref(false)
const audio = ref<HTMLAudioElement>(), audioUrl = ref(''), playing = ref(false), time = ref(0), speed = ref('1'), audioLoading = ref(false)
const audioError = ref('')
const requestingTranslation = ref(false), changingMode = ref(false), copying = ref(false), largeText = ref(false)
const regenerating = ref(false), pendingSeek = ref<number | null>(null)
const locatedSegmentId = ref<number | null>(null)
const renamingSpeaker = ref<string | null>(null), renameSpeakerValue = ref(''), renameSpeakerInput = ref<HTMLInputElement>()
const retryDialog = ref<HTMLDialogElement>()
let resumeOnMetadata = false
let timer: ReturnType<typeof setTimeout>, audioTimer: ReturnType<typeof setTimeout>, locateTimer: ReturnType<typeof setTimeout>, disposed = false
const example = computed(() => route.params.id === 'example')
const pending = computed(() => !!task.value && ['queued', 'submitting', 'processing', 'recording'].includes(task.value.status))
const translating = computed(() => task.value?.segments.some(s => s.translation_status === 'pending'))
const identifyingSpeakers = computed(() => task.value?.segments.some(segment => segment.speaker_status === 'pending'))
const unidentifiedSpeakers = computed(() => task.value?.speakers === 'auto' && task.value.segments.some(segment => !segment.speaker && segment.speaker_status !== 'pending'))
const needsTranslation = computed(() => task.value?.segments.some(s => ['failed', 'stale', 'none'].includes(s.translation_status)))
const filtered = computed(() => task.value?.segments.filter(s => !search.value.trim() || `${s.edited ?? s.original} ${s.translation_zh || ''} ${s.translation_en || ''} ${s.speaker || ''}`.toLowerCase().includes(search.value.trim().toLowerCase())) || [])
const wordCount = computed(() => task.value?.segments.reduce((sum, s) => sum + (s.edited ?? s.original).length, 0) || 0)
const speakerColors = computed(() => createSpeakerColors(task.value?.segments || []))
const distinctSpeakers = computed(() => {
  const counts = new Map<string, number>()
  for (const segment of task.value?.segments || []) {
    const name = segment.speaker?.trim()
    if (name) counts.set(name, (counts.get(name) || 0) + 1)
  }
  return Array.from(counts.entries()).map(([name, count]) => ({ name, count }))
})
function highlightParts(text: string | null | undefined) {
  const value = text || ''
  const query = search.value.trim()
  if (!query) return [{ text: value, match: false }]
  const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return value.split(new RegExp(`(${escaped})`, 'gi')).filter(Boolean).map(part => ({
    text: part,
    match: part.toLowerCase() === query.toLowerCase(),
  }))
}
function needsPolling() {
  if (!task.value || example.value) return false
  return pending.value || !!translating.value || !!identifyingSpeakers.value || ['pending', 'processing'].includes(task.value.insights?.status || '')
}
function schedulePoll() {
  clearTimeout(timer)
  if (disposed || !user.value || !needsPolling()) return
  if (typeof document !== 'undefined' && document.hidden) return
  timer = setTimeout(load, 3000)
}
function onVisibilityChange() {
  if (typeof document === 'undefined') return
  if (document.hidden) clearTimeout(timer)
  else if (needsPolling()) void load()
}
function speakerStyle(speaker: string | null) {
  return colorsForSpeaker(speakerColors.value, speaker)
}
function preserveSpeakerUpdates(data: Task) {
  for (const segment of data.segments) {
    const existing = task.value?.segments.find(current => current.id === segment.id)
    if (existing?.speaker_status && existing.speaker_status !== 'pending' && segment.speaker_status === 'pending') {
      segment.speaker = existing.speaker; segment.speaker_status = existing.speaker_status
      segment.speaker_confidence = existing.speaker_confidence; segment.speaker_note = existing.speaker_note
    }
  }
  return data
}
const sample: Task = { id: 'example', title: '设计小组 · 灵感讨论', kind: 'file', status: 'succeeded', language: 'zh', display_mode: 'bilingual', speakers: 'two', duration: 24, created_at: Date.now() / 1000, finished_at: Date.now() / 1000, error: null, has_audio: false, has_timestamps: true, revision: 0, segments: [{ id: 1, position: 0, start_ms: 0, end_ms: 12000, speaker: '发言人 1', original: '好的，我们开始今天的讨论。关于这次的课程项目，大家有没有新的想法？', edited: null, language: 'zh', translation_zh: '好的，我们开始今天的讨论。关于这次的课程项目，大家有没有新的想法？', translation_en: "Let's start today's discussion. Does anyone have any new ideas for our course project?", translation_status: 'succeeded', translation_error: null }, { id: 2, position: 1, start_ms: 12000, end_ms: 24000, speaker: '发言人 2', original: '我在想，能不能让记录这件事变得更轻松一点，让大家更专注于交流本身。', edited: null, language: 'zh', translation_zh: '我在想，能不能让记录这件事变得更轻松一点，让大家更专注于交流本身。', translation_en: 'I was wondering if we could make note-taking a little easier, so everyone can focus on the conversation itself.', translation_status: 'succeeded', translation_error: null }] }
async function load() {
  clearTimeout(timer)
  if (example.value) { task.value = structuredClone(sample); task.value.insights = { status: 'empty', keywords: [], summary: '', chapters: [], error: null }; mode.value = 'bilingual'; loading.value = false; return }
  if (!user.value) { loading.value = false; return }
  try {
    const data = await api<Task>(`/tasks/${route.params.id}`)
    if (disposed) return
    if (!task.value) mode.value = data.display_mode
    if (!dirty.value) task.value = preserveSpeakerUpdates(data)
    else if (task.value) task.value.insights = data.insights
    schedulePoll()
    error.value = ''
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
async function refreshAudio() {
  if (!task.value?.has_audio || audioLoading.value || disposed) return
  audioLoading.value = true; audioError.value = ''
  try {
    const position = audio.value?.currentTime || 0, wasPlaying = playing.value
    const data = await api<{ url: string; expires_in: number }>(`/tasks/${route.params.id}/audio-url`)
    if (disposed) return
    if (!data.url) throw new Error('暂时无法获取原音频播放地址，请重试。')
    const sameUrl = data.url === audioUrl.value
    audioUrl.value = data.url
    if (pendingSeek.value === null && position) pendingSeek.value = position * 1000
    resumeOnMetadata = resumeOnMetadata || wasPlaying
    clearTimeout(audioTimer); audioTimer = setTimeout(refreshAudio, Math.max(30, data.expires_in - 60) * 1000)
    // A quick retry can receive the same signature. Reload even if Vue has
    // no changed src attribute, so a previous network failure can recover.
    if (sameUrl) { await nextTick(); if (!disposed) audio.value?.load() }
  } catch (e) { if (!disposed) audioError.value = (e as Error).message } finally { audioLoading.value = false }
}
watch(user, () => load())
watch(() => route.params.id, () => {
  clearTimeout(timer); clearTimeout(audioTimer); clearTimeout(locateTimer)
  audio.value?.pause()
  task.value = null; loading.value = true; error.value = ''; dirty.value = false; saved.value = false
  audioUrl.value = ''; playing.value = false; time.value = 0; audioError.value = ''; pendingSeek.value = null
  renamingSpeaker.value = null; locatedSegmentId.value = null
  void load()
})
onMounted(() => {
  load()
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibilityChange)
  window.addEventListener('keydown', onKeydown)
})
watch(() => task.value?.has_audio, value => { if (value && !audioUrl.value) refreshAudio() })
watch(speed, value => { if (audio.value) audio.value.playbackRate = Number(value) })
function changed() { dirty.value = true; saved.value = false }
async function startRenameSpeaker(name: string) {
  if (pending.value) return
  renamingSpeaker.value = name; renameSpeakerValue.value = name
  await nextTick(); renameSpeakerInput.value?.focus(); renameSpeakerInput.value?.select()
}
function applyRenameSpeaker() {
  const from = renamingSpeaker.value, to = renameSpeakerValue.value.trim()
  renamingSpeaker.value = null
  if (!task.value || !from || !to || from === to || to.length > 40) return
  let updated = 0
  for (const segment of task.value.segments) {
    if (segment.speaker?.trim() === from && segment.speaker_status !== 'pending') {
      segment.speaker = to; updated++
    }
  }
  if (updated) { changed(); toast(`已将 ${updated} 处“${from}”替换为“${to}”，请记得保存。`) }
}
function locateSegment(segmentId: number) {
  if (typeof document === 'undefined') return
  if (search.value.trim()) search.value = ''
  locatedSegmentId.value = segmentId
  clearTimeout(locateTimer)
  locateTimer = setTimeout(() => { if (locatedSegmentId.value === segmentId) locatedSegmentId.value = null }, 2200)
  void nextTick(() => {
    const el = document.getElementById(`segment-${segmentId}`)
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  })
}
function onKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    if (task.value && dirty.value && !pending.value && !saving.value && task.value.title.trim()) {
      event.preventDefault(); void save()
    }
    return
  }
  if (event.code === 'Space' && !event.ctrlKey && !event.metaKey && !event.altKey && task.value?.has_audio && audioUrl.value) {
    const tag = (event.target as HTMLElement | null)?.tagName
    if (tag && ['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'A'].includes(tag)) return
    event.preventDefault(); void togglePlay()
  }
}
async function save() {
  if (!task.value) return
  if (example.value) {
    for (const segment of task.value.segments) {
      if (segment.edited !== null && segment.edited !== segment.original) { segment.translation_status = 'stale'; segment.translation_en = null; segment.translation_zh = null }
    }
    dirty.value = false; saved.value = true; toast('示例修改已保留在当前页面，刷新后恢复。'); return
  }
  saving.value = true
  try {
    task.value = await api<Task>(`/tasks/${task.value.id}/segments`, { method: 'PATCH', body: JSON.stringify({ revision: task.value.revision, title: task.value.title, segments: task.value.segments.map(s => ({ id: s.id, edited: s.edited ?? s.original, speaker: s.speaker, speaker_status: s.speaker_status })) }) })
    dirty.value = false; saved.value = true; toast('校对内容已保存。')
    schedulePoll()
  } catch (e) { toast((e as Error).message, true) } finally { saving.value = false }
}
async function togglePlay() { if (!audio.value || !audioUrl.value) return; try { if (playing.value) audio.value.pause(); else await audio.value.play() } catch { audioError.value = '原音频暂时无法播放，可刷新播放地址后重试。' } }
function audioFailed() {
  if (disposed || !audioUrl.value || !audio.value?.error) return
  playing.value = false
  audioError.value = '原音频加载失败，可刷新播放地址后重试。'
}
function audioMetadata() {
  if (!audio.value) return
  audioError.value = ''
  audio.value.playbackRate = Number(speed.value)
  if (pendingSeek.value !== null) {
    const duration = Number.isFinite(audio.value.duration) ? audio.value.duration : task.value?.duration || 0
    audio.value.currentTime = Math.max(0, Math.min(pendingSeek.value / 1000, duration))
    time.value = audio.value.currentTime; pendingSeek.value = null
  }
  if (resumeOnMetadata) { resumeOnMetadata = false; audio.value.play().catch(() => { if (!disposed) audioError.value = '点击播放按钮继续回听。' }) }
}
async function seek(ms: number | null) {
  if (!task.value?.has_audio || ms === null || !Number.isFinite(ms)) return
  pendingSeek.value = ms; resumeOnMetadata = true
  if (!audioUrl.value) { await refreshAudio(); await nextTick() }
  if (!audio.value || !audioUrl.value) return
  if (audio.value.readyState >= 1) audioMetadata()
  else audio.value.play().catch(() => {})
}
async function regenerateInsights() {
  if (!task.value || dirty.value || regenerating.value) return
  regenerating.value = true
  try {
    task.value.insights = await api<Insights>(`/tasks/${task.value.id}/insights`, { method: 'POST' })
    schedulePoll()
    toast(task.value.insights?.status === 'empty' ? '对话较短，速览内容保持为空。' : '正在更新内容速览。')
  } catch (e) { toast((e as Error).message, true) } finally { regenerating.value = false }
}
async function askRetry() {
  if (!task.value) return
  await nextTick()
  retryDialog.value?.showModal()
}
async function confirmRetry() {
  retryDialog.value?.close()
  if (!task.value) return
  try { await api(`/tasks/${task.value.id}/retry`, { method: 'POST' }); await load(); toast('已重新排队。') } catch (e) { toast((e as Error).message, true) }
}
async function translate() {
  if (dirty.value) { toast('请先保存校对内容，再更新翻译。', true); return }
  if (!task.value || requestingTranslation.value || pending.value || example.value) return
  requestingTranslation.value = true
  try { await api(`/tasks/${task.value.id}/translate`, { method: 'POST' }); if (!disposed) { await load(); toast('正在更新译文。') } } catch (e) { if (!disposed) toast((e as Error).message, true) } finally { requestingTranslation.value = false }
}
async function selectMode(value: Mode) {
  if (changingMode.value || !task.value || value === mode.value) return
  const previous = mode.value
  mode.value = value
  if (example.value || (value !== 'original' && !capabilities.value?.translation)) return
  if (dirty.value) {
    if (value !== 'original' && needsTranslation.value) toast('请先保存校对内容，再生成译文。', true)
    return
  }
  changingMode.value = true
  try {
    const updated = await api<Task>(`/tasks/${task.value.id}/mode`, { method: 'PATCH', body: JSON.stringify({ display_mode: value }) })
    if (!disposed) { if (!dirty.value) task.value = preserveSpeakerUpdates(updated); schedulePoll() }
  } catch (e) { if (!disposed) { mode.value = previous; toast((e as Error).message, true) } } finally { changingMode.value = false }
}
function displayedText(segment: Segment) {
  if (mode.value === 'original' || segment.translation_status !== 'succeeded') return segment.edited ?? segment.original
  if (mode.value === 'bilingual') return `${segment.translation_zh || ''}\n${segment.translation_en || ''}`
  return dominantLanguage(segment.edited ?? segment.original) === 'zh' ? segment.translation_en || '' : segment.translation_zh || ''
}
async function copyDisplayed() {
  if (!filtered.value.length || copying.value) return
  copying.value = true
  try {
    await navigator.clipboard.writeText(filtered.value.map(segment => `${segment.speaker ? `${segment.speaker}：\n` : ''}${displayedText(segment)}`).join('\n\n'))
    toast(search.value.trim() ? '匹配的文字已复制。' : '当前显示的文字已复制。')
  } catch { toast('复制失败，请允许浏览器访问剪贴板，或使用导出文件。', true) } finally { copying.value = false }
}
async function download() {
  if (!task.value) return
  if (dirty.value) { toast('请先保存修改，再导出。', true); return }
  exporting.value = true
  try {
    let blob: Blob
    if (example.value) {
      if (mode.value !== 'original' && task.value.segments.some(s => s.translation_status !== 'succeeded')) throw new Error('示例译文已因校对失效，请选择原文导出；真实任务可单独更新翻译。')
      const timestamp = (ms: number) => `${Math.floor(ms / 3600000).toString().padStart(2, '0')}:${Math.floor(ms / 60000 % 60).toString().padStart(2, '0')}:${Math.floor(ms / 1000 % 60).toString().padStart(2, '0')},${(ms % 1000).toString().padStart(3, '0')}`
      const text = task.value.segments.map((s, i) => { let text = s.edited ?? s.original; if (mode.value === 'translation') text = s.translation_en || ''; else if (mode.value === 'bilingual') text = `${s.translation_zh}\n${s.translation_en}`; return exportFormat.value === 'srt' ? `${i + 1}\n${timestamp(s.start_ms!)} --> ${timestamp(s.end_ms!)}\n${text}` : text }).join('\n\n')
      blob = new Blob(['\ufeff' + text], { type: 'text/plain;charset=utf-8' })
    } else {
      const response = await fetch(`/api/tasks/${task.value.id}/export?format=${exportFormat.value}&mode=${mode.value}`)
      if (!response.ok) { const data = await response.json().catch(() => ({})); throw new Error(typeof data.detail === 'string' ? data.detail : '导出失败，请重试。') }
      blob = await response.blob()
    }
    const url = URL.createObjectURL(blob), link = document.createElement('a'); link.href = url; link.download = `${task.value.title}.${exportFormat.value}`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000); toast('文字已导出。')
  } catch (e) { toast((e as Error).message, true) } finally { exporting.value = false }
}
function beforeUnload(event: BeforeUnloadEvent) { if (dirty.value) event.preventDefault() }
window.addEventListener('beforeunload', beforeUnload)
onBeforeRouteLeave(() => { if (dirty.value && !window.confirm('校对内容尚未保存，确定离开吗？')) return false })
onUnmounted(() => {
  disposed = true; clearTimeout(timer); clearTimeout(audioTimer); clearTimeout(locateTimer)
  audio.value?.pause()
  window.removeEventListener('beforeunload', beforeUnload)
  window.removeEventListener('keydown', onKeydown)
  if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>
<template>
  <div class="page-width result-page"><RouterLink to="/history" class="back-link"><Icon name="ChevronLeft" :size="16" />返回历史记录</RouterLink>
    <div v-if="loading" class="empty-state panel"><Icon name="LoaderCircle" class="spin" />正在加载记录…</div>
    <div v-else-if="error" class="empty-state panel"><Icon name="CircleAlert" :size="30" /><h2>暂时无法打开记录</h2><p>{{ error }}</p><button class="button" @click="load()">重新加载</button></div>
    <div v-else-if="!task && authReady" class="empty-state panel"><Icon name="FileText" :size="32" /><h2>登录后查看这份记录</h2><p>点击右上角“登录 / 注册”继续。</p></div>
    <template v-if="task">
      <div v-if="example" class="example-banner"><Icon name="CircleHelp" :size="18" /><span>这是交互示例，文字与时间戳为演示内容。可体验校对和导出，不含真实录音，不计入历史记录。</span><RouterLink to="/">转写我的音频<Icon name="ArrowRight" :size="15" /></RouterLink></div>
      <div class="result-heading"><div><input v-model="task.title" class="title-input" aria-label="记录名称" :readonly="pending" maxlength="200" @input="changed" /><div class="record-meta"><span class="status-badge" :class="task.status"><i></i>{{ statusNames[task.status] }}</span><span>{{ task.kind === 'file' ? '上传音频' : '实时转写' }}</span><span>{{ languageNames[task.language] }}</span><span>{{ date(task.created_at) }}</span><span v-if="task.restore_audio" class="restore-meta-pill"><Icon name="Sparkles" :size="12" />AI 音频恢复</span><span v-if="task.speakers === 'auto'">{{ pending || identifyingSpeakers ? '正在识别发言人' : task.speaker_count ? `自动识别 · ${task.speaker_count} 位发言人` : '尚未确定发言人' }}</span></div></div><div class="result-actions"><span class="save-status" aria-live="polite">{{ dirty ? '有未保存的修改' : saved ? '已保存' : '文字已保留' }}</span><button class="button primary" :disabled="pending || saving || !dirty || !task.title.trim()" @click="save"><Icon :name="saving ? 'LoaderCircle' : 'Check'" :class="{ spin: saving }" :size="17" />{{ saving ? '保存中…' : '保存修改' }}</button></div></div>
      <div v-if="pending" class="processing-banner"><Icon name="LoaderCircle" class="spin" :size="24" /><div><strong>{{ task.status === 'queued' ? '音频已上传，正在排队' : task.status === 'recording' ? '实时录音仍在进行' : task.restore_audio && task.status === 'submitting' ? '正在执行 AI 降噪与音频恢复…' : '正在把声音整理成文字' }}</strong><p>任务状态自动更新，你可以离开此页，稍后在历史记录中查看。</p></div><span>{{ statusNames[task.status] }}</span></div>
      <div v-if="task.error" class="error-banner"><Icon name="CircleAlert" :size="21" /><div><strong>{{ task.status === 'interrupted' ? '这次录音已中断' : '任务需要你关注' }}</strong><p>{{ task.error }}</p></div><button v-if="task.status === 'failed' && task.kind === 'file'" class="button small" @click="askRetry"><Icon name="RotateCcw" :size="15" />重新转写</button></div>
      <div v-if="task.speakers === 'auto' && (identifyingSpeakers || unidentifiedSpeakers)" class="speaker-identification-note" role="status"><Icon :name="identifyingSpeakers ? 'LoaderCircle' : 'CircleHelp'" :class="{ spin: identifyingSpeakers }" :size="16" /><span>{{ identifyingSpeakers ? '正在识别发言人标签，文字已保留，识别结果会自动更新。' : '部分段落尚未确定发言人，可直接填写或修改段落旁的名称。' }}</span></div>
      <TranscriptInsights v-if="task.kind === 'file'" :task-id="task.id" :insights="task.insights" :pending="pending || regenerating" :has-audio="task.has_audio" :current-time="time" :can-generate="!!capabilities?.insights && !example" :dirty="dirty" @seek="seek" @locate="locateSegment" @regenerate="regenerateInsights" />
      <div class="result-layout">
        <aside class="result-sidebar"><section class="panel audio-card"><div class="section-kicker">{{ task.has_audio ? (task.restore_audio ? 'AI 已恢复音频' : '原始录音') : '记录信息' }}</div><div class="audio-art"><Icon :name="task.has_audio ? 'AudioLines' : 'FileText'" :size="40" /></div><h3>{{ task.title }}</h3><p class="muted">{{ clock(task.duration) }}<span class="footer-dot">·</span>{{ languageNames[task.language] }}</p>
          <template v-if="task.has_audio"><audio ref="audio" :src="audioUrl || undefined" preload="metadata" @loadedmetadata="audioMetadata" @play="playing = true" @pause="playing = false" @ended="playing = false" @timeupdate="time = audio?.currentTime || 0" @error="audioFailed"></audio><input class="audio-seek" type="range" :max="task.duration || 1" :value="time" step="0.1" aria-label="播放进度" @input="audio && (audio.currentTime = Number(($event.target as HTMLInputElement).value))" /><div class="audio-times"><span>{{ clock(time) }}</span><span>{{ clock(task.duration) }}</span></div><div class="audio-controls"><select v-model="speed" aria-label="播放速度"><option value="0.75">0.75×</option><option value="1">1.0×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2.0×</option></select><button class="play-button" :disabled="!audioUrl" :aria-label="playing ? '暂停' : '播放'" @click="togglePlay"><Icon :name="playing ? 'Pause' : 'Play'" :size="22" /></button><Icon name="Volume2" :size="18" /></div><button class="text-button refresh-audio" :disabled="audioLoading" @click="refreshAudio">{{ audioLoading ? '获取播放地址中…' : '刷新播放地址' }}</button><p v-if="audioError" class="audio-error" role="status">{{ audioError }}</p></template>
          <p v-else class="audio-note">{{ example ? '示例没有附带音频。' : '实时转写仅保存文字，未保存录音。' }}</p><div class="audio-tip"><Icon name="CircleHelp" :size="15" /><span>{{ task.has_audio && task.has_timestamps ? '点击文字旁的时间戳，即可回听对应段落。' : task.has_audio ? '本次识别未返回时间戳，可使用播放器手动回听。' : '原始识别文字始终保留，校对不会覆盖原文。' }}</span></div>
        </section><section class="panel export-card"><h3><Icon name="Download" :size="17" />导出记录</h3><label for="export-mode">导出内容</label><select id="export-mode" :value="mode" @change="selectMode(($event.target as HTMLSelectElement).value as Mode)"><option value="original">原文</option><option value="translation" :disabled="!example && !capabilities?.translation && needsTranslation">仅译文</option><option value="bilingual" :disabled="!example && !capabilities?.translation && needsTranslation">中英双语</option></select><label for="export-format">文件格式</label><select id="export-format" v-model="exportFormat"><option value="txt">TXT 文本</option><option value="srt" :disabled="!task.has_timestamps">SRT 字幕{{ !task.has_timestamps ? '（无时间戳）' : '' }}</option></select><button class="button full" :disabled="!task.segments.length || exporting || (mode !== 'original' && (needsTranslation || translating || requestingTranslation))" @click="download"><Icon name="Download" :size="16" />{{ exporting ? '导出中…' : '导出文件' }}</button><p v-if="mode !== 'original' && (needsTranslation || translating)" class="field-note">译文完成后可导出，原文可随时导出。</p></section></aside>
        <section class="panel transcript-panel" :class="{ 'large-text': largeText }"><div class="transcript-toolbar"><div class="filter-tabs" role="group" aria-label="显示方式"><button v-for="item in ([['original', '原文'], ['translation', '译文'], ['bilingual', '中英双语']] as const)" :key="item[0]" :class="{ selected: mode === item[0] }" :aria-pressed="mode === item[0]" :disabled="item[0] !== 'original' && !example && !capabilities?.translation && needsTranslation" @click="selectMode(item[0])">{{ item[1] }}</button></div><div class="search-box"><Icon name="Search" :size="16" /><input v-model="search" aria-label="搜索转写文字" placeholder="搜索文字或发言人…" /><button v-if="search" class="icon-button" aria-label="清除搜索" @click="search = ''"><Icon name="X" :size="14" /></button></div></div>
          <div class="transcript-info"><span>{{ search.trim() ? `${filtered.length} / ${task.segments.length}` : task.segments.length }} 个段落<span class="footer-dot">·</span>{{ wordCount }} 字</span><div class="result-reading-controls"><button class="text-button" :aria-pressed="largeText" @click="largeText = !largeText">{{ largeText ? '标准字号' : '大字阅读' }}</button><button class="text-button result-copy" :disabled="!filtered.length || copying" @click="copyDisplayed">{{ copying ? '复制中…' : '复制文字' }}</button><button class="text-button" :aria-pressed="showOriginal" @click="showOriginal = !showOriginal">{{ showOriginal ? '隐藏识别原文' : '查看识别原文' }}</button></div></div>
          <div v-if="task.speakers !== 'none' && distinctSpeakers.length && !pending" class="speaker-batch-bar" aria-label="批量修改发言人">
            <span class="speaker-batch-label">发言人（点击批量改名）</span>
            <div class="speaker-batch-chips">
              <button v-for="item in distinctSpeakers" :key="item.name" type="button" class="speaker-batch-chip" :style="speakerStyle(item.name)" :title="`批量重命名 ${item.name}`" @click="startRenameSpeaker(item.name)"><i></i>{{ item.name }}<small>{{ item.count }}</small><Icon name="PencilLine" :size="11" /></button>
            </div>
            <form v-if="renamingSpeaker" class="speaker-batch-form" @submit.prevent="applyRenameSpeaker">
              <span>将“{{ renamingSpeaker }}”全部改为</span>
              <input ref="renameSpeakerInput" v-model="renameSpeakerValue" maxlength="40" aria-label="新发言人名称" placeholder="输入新的称呼" />
              <button class="button small primary" type="submit" :disabled="!renameSpeakerValue.trim() || renameSpeakerValue.trim() === renamingSpeaker">全部替换</button>
              <button class="icon-button" type="button" aria-label="取消批量改名" @click="renamingSpeaker = null"><Icon name="X" :size="15" /></button>
            </form>
          </div>
          <div v-if="mode !== 'original' && (needsTranslation || translating || requestingTranslation)" class="translation-notice"><span>{{ translating || requestingTranslation ? '正在按段落生成译文，原文仍可阅读…' : dirty ? '保存校对内容后，可更新译文。' : '部分译文尚未生成或需要更新，原文已保留。' }}</span><button v-if="needsTranslation && !example" class="text-button" :disabled="!capabilities?.translation || translating || requestingTranslation || pending || dirty" @click="translate">{{ requestingTranslation ? '请求中…' : '更新翻译' }}</button></div>
          <div v-if="!filtered.length" class="empty-state"><Icon :name="pending ? 'AudioLines' : 'Search'" :size="30" /><h3>{{ pending ? '文字正在路上' : search ? '没有匹配的文字' : '暂无转写文字' }}</h3><p>{{ pending ? '转写完成后，内容会自动出现在这里。' : search ? '换一个关键词试试。' : '可在工作台创建一份新的转写记录。' }}</p></div>
          <div v-else class="transcript-body"><article v-for="segment in filtered" :id="`segment-${segment.id}`" :key="segment.id" class="transcript-segment" :style="speakerStyle(segment.speaker)" :class="{ current: playing && segment.start_ms !== null && segment.end_ms !== null && time * 1000 >= segment.start_ms && time * 1000 < segment.end_ms, located: locatedSegmentId === segment.id }"><div class="segment-heading"><button v-if="segment.start_ms !== null" class="timestamp-button" :disabled="!task.has_audio" :aria-label="`回听 ${clock(segment.start_ms / 1000)}`" @click="seek(segment.start_ms)"><Icon name="Play" :size="11" />{{ clock(segment.start_ms / 1000) }}</button><span v-else class="segment-number">段落 {{ segment.position + 1 }}</span><input v-if="segment.speaker || task.speakers === 'auto'" v-model="segment.speaker" class="speaker-input" :readonly="pending || segment.speaker_status === 'pending'" :aria-label="`段落 ${segment.position + 1} 发言人名称`" :placeholder="segment.speaker_status === 'pending' ? '识别发言人中…' : '未确定发言人'" maxlength="40" @input="changed" /><span v-if="segment.translation_status === 'stale'" class="stale-label">译文待更新</span></div>
            <template v-if="mode === 'original'"><textarea v-auto-grow class="transcript-bubble" :value="segment.edited ?? segment.original" :readonly="pending" :aria-label="`段落 ${segment.position + 1} 原文`" rows="1" @input="segment.edited = ($event.target as HTMLTextAreaElement).value; changed()"></textarea></template>
            <div v-else-if="segment.translation_status === 'succeeded'" class="transcript-bubble"><template v-if="mode === 'bilingual'"><span class="language-label">中文</span><p><template v-for="(part, idx) in highlightParts(segment.translation_zh)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><span class="language-label english">ENGLISH</span><p class="english-text"><template v-for="(part, idx) in highlightParts(segment.translation_en)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><p v-if="segment.language === 'mixed'" class="original-reference">混合原文：{{ segment.edited ?? segment.original }}</p></template><p v-else><template v-for="(part, idx) in highlightParts(dominantLanguage(segment.edited ?? segment.original) === 'zh' ? segment.translation_en : segment.translation_zh)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p></div>
            <div v-else class="transcript-bubble translation-fallback"><span class="language-label">原文</span><p><template v-for="(part, idx) in highlightParts(segment.edited ?? segment.original)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><p class="translation-fallback-note">{{ segment.translation_status === 'pending' ? '正在翻译，原文已保留…' : segment.translation_status === 'failed' ? '翻译未完成，可点击“更新翻译”重试。' : segment.translation_status === 'stale' ? '校对后的译文需要更新。' : '译文尚未生成，原文已保留。' }}</p><p v-if="segment.translation_error" class="field-note">{{ segment.translation_error }}</p></div>
            <p v-if="showOriginal" class="original-reference">识别原文：{{ segment.original }}</p>
          </article></div>
          <TranscriptInsights v-if="task.kind === 'realtime' && task.status === 'succeeded'" class="realtime-insights" :task-id="task.id" :insights="task.insights" :pending="regenerating" :has-audio="task.has_audio" :current-time="time" :can-generate="!!capabilities?.insights" :dirty="dirty" @seek="seek" @locate="locateSegment" @regenerate="regenerateInsights" />
          <div class="transcript-bottom"><Icon name="ShieldCheck" :size="14" />原始识别结果已保留<span>转写内容仅供参考，请校对后使用。</span></div>
        </section>
      </div>
    </template>
    <dialog ref="retryDialog" class="confirm-modal" aria-labelledby="retry-confirm-title" @click="e => { if (e.target === retryDialog) retryDialog?.close() }">
      <h2 id="retry-confirm-title">确定重新转写吗？</h2>
      <p class="muted">重新转写可能产生新的识别费用。若上次提交结果不确定，请先核对供应商控制台。</p>
      <div class="confirm-actions"><button class="button" type="button" @click="retryDialog?.close()">取消</button><button class="button primary" type="button" @click="confirmRetry">确认重试</button></div>
    </dialog>
  </div>
</template>
<style scoped>
.realtime-insights{margin:0 24px 24px}
@media(max-width:760px){.realtime-insights{margin:0 17px 18px}}
.transcript-segment{--speaker-bg:#f8faf7;--speaker-border:#e1e8de;--speaker-color:#647155;padding:16px 0 18px}
.segment-heading{margin-bottom:9px;gap:9px}
.timestamp-button{background:var(--speaker-bg);color:var(--speaker-color)}
.speaker-input{color:var(--speaker-color);font-weight:500;background:var(--speaker-bg)!important;border-color:var(--speaker-border)!important;border-radius:5px!important;padding:4px 8px!important}
.speaker-input:focus{border-color:var(--speaker-border)!important}
.speaker-identification-note{display:flex;align-items:center;gap:8px;font-size:11px;line-height:1.8;color:#819884;padding:12px 16px;margin:0 0 22px;background:#f0f6f0;border:1px solid #e0eade;border-radius:8px}
.speaker-identification-note>svg{flex-shrink:0}
.transcript-bubble{display:block;width:fit-content;max-width:100%;border:1px solid var(--speaker-border);border-radius:12px;padding:10px 12px;background:var(--speaker-bg);color:var(--ink);overflow-wrap:anywhere}
.transcript-segment textarea.transcript-bubble{min-width:72px;min-height:0;resize:none;overflow-y:hidden;background:var(--speaker-bg);border-color:var(--speaker-border);line-height:1.8}
.transcript-bubble p{font-size:13px;line-height:1.8;margin:0;white-space:pre-wrap}
.transcript-bubble .language-label{display:block;color:var(--speaker-color);margin-bottom:3px}
.transcript-bubble .english-text{color:#657269;font-size:12px;margin-top:0}
.transcript-bubble .english{margin-top:10px}
.transcript-bubble .original-reference{margin-top:12px;font-size:10px}
.transcript-bubble .translation-fallback-note{font-size:11px;color:#8a988e;margin-top:12px}
.result-reading-controls{display:flex;align-items:center;gap:15px}
.result-reading-controls>button{white-space:nowrap;min-height:28px}
.transcript-panel.large-text .transcript-bubble p,.transcript-panel.large-text .transcript-bubble textarea,.transcript-panel.large-text textarea.transcript-bubble{font-size:17px;line-height:1.95}
.transcript-panel.large-text .transcript-bubble .english-text{font-size:16px}
.transcript-panel.large-text .transcript-bubble .translation-fallback-note,.transcript-panel.large-text .transcript-bubble .original-reference{font-size:12px}
.transcript-panel .transcript-toolbar .search-box{min-width:170px}
.transcript-panel .transcript-toolbar .search-box>button{display:flex;flex-shrink:0;padding:2px}
.transcript-segment.current{background:transparent;box-shadow:none}
.transcript-segment.current .transcript-bubble,.transcript-segment.located .transcript-bubble{box-shadow:0 0 0 2px var(--speaker-color)}
.speaker-batch-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px 10px;padding:10px 22px;border-bottom:1px solid var(--border);background:#fbfcfa}
.speaker-batch-label{font-size:11px;color:#8a988e;white-space:nowrap}
.speaker-batch-chips{display:flex;flex-wrap:wrap;gap:6px}
.speaker-batch-chip{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:4px 8px;border-radius:6px;color:var(--speaker-color);background:var(--speaker-bg);border:1px solid var(--speaker-border);cursor:pointer}
.speaker-batch-chip:hover{filter:brightness(.97)}
.speaker-batch-chip>i{width:5px;height:5px;border-radius:50%;background:var(--speaker-color)}
.speaker-batch-chip>small{opacity:.75;font-size:10px}
.speaker-batch-form{display:flex;align-items:center;gap:8px;flex-wrap:wrap;width:100%;padding-top:4px;font-size:11px;color:#6f7e73}
.speaker-batch-form>input{width:170px;padding:6px 10px;font-size:12px}
.search-hit{background:#f7e9a0;color:inherit;border-radius:3px;padding:0 2px}
.confirm-modal{width:min(400px,calc(100vw - 32px));border:1px solid var(--border);border-radius:14px;padding:24px;background:#fff;box-shadow:0 18px 46px #182b1e22;color:var(--ink)}
.confirm-modal::backdrop{background:#182b1e44;backdrop-filter:blur(3px)}
.confirm-modal h2{font-size:17px;margin:0 0 10px}
.confirm-modal p{font-size:13px;line-height:1.8;margin:0 0 20px}
.confirm-actions{display:flex;justify-content:flex-end;gap:10px}
@media(max-width:760px){.transcript-bubble p{font-size:12px}.speaker-batch-bar{padding:10px 16px}}
@media(max-width:760px){.transcript-info{flex-wrap:wrap;gap:10px}.result-reading-controls{width:100%;justify-content:space-between;gap:9px}.result-reading-controls>button{font-size:10px;min-height:30px}.transcript-panel.large-text textarea.transcript-bubble,.transcript-panel.large-text .transcript-bubble p{font-size:16px}.transcript-panel.large-text .transcript-bubble .english-text{font-size:15px}}
.audio-card .audio-error{color:#b66c5f;font-size:11px;line-height:1.8;margin:12px 0 0;text-align:left}
.restore-meta-pill{display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:999px;background:var(--light);color:var(--green);font-weight:600;font-size:11px}
</style>
