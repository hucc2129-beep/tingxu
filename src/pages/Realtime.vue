<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import { api, capabilities, dominantLanguage, languageNames, toast, type Mode, type Segment, type Task } from '../lib/api'
import { createSpeakerColors, speakerStyle as colorsForSpeaker } from '../lib/speakers'
import { realtimeSession } from '../lib/realtime'

const route = useRoute(), router = useRouter()
const { recorder, language, error, starting, speakers } = realtimeSession
const mode = ref(realtimeSession.mode.value)
const { active, stopping, seconds, level, partial, segments, taskId, speaker, partialSpeaker, speakerChanging } = recorder
const ownsSession = computed(() => taskId.value === String(route.params.id))
const changingMode = ref(false), retryingTranslation = ref(false), translationError = ref(''), requestedMode = ref<Mode | null>(null)
const updateError = ref('')
const search = ref(''), largeText = ref(false), copying = ref(false)
const speakerNames = ref(['发言人 1', '发言人 2']), addingSpeaker = ref(false), newSpeakerName = ref(''), speakerInput = ref<HTMLInputElement>()
const knownSpeakers = computed(() => [...new Set([...speakerNames.value, ...segments.value.map(segment => segment.speaker).filter((name): name is string => !!name), speaker.value])])
const speakerColors = computed(() => createSpeakerColors([...segments.value, ...knownSpeakers.value.map(name => ({ speaker: name }))]))
const filtered = computed(() => segments.value.filter(segment => !search.value.trim() || `${segment.original || ''} ${segment.translation_zh || ''} ${segment.translation_en || ''} ${segment.speaker || ''}`.toLowerCase().includes(search.value.trim().toLowerCase())))
const translating = computed(() => segments.value.some(segment => segment.translation_status === 'pending'))
const needsTranslation = computed(() => segments.value.some(segment => ['none', 'failed', 'stale'].includes(segment.translation_status || 'none')))
const failedTranslation = computed(() => segments.value.some(segment => segment.translation_status === 'failed'))
const identifiedSpeakers = computed(() => [...new Set(segments.value.map(segment => segment.speaker).filter((name): name is string => !!name))])
const pendingSpeakers = computed(() => segments.value.filter(segment => segment.speaker_status === 'pending').length)
const uncertainSpeakers = computed(() => segments.value.filter(segment => segment.speaker_status === 'uncertain').length)
const failedSpeakers = computed(() => segments.value.filter(segment => segment.speaker_status === 'failed').length)
const awaitingUpdates = computed(() => translating.value || pendingSpeakers.value > 0)
const scrollArea = ref<HTMLElement>(), followLatest = ref(true), hasNewContent = ref(false)
const wordCount = computed(() => segments.value.reduce((sum, segment) => sum + (segment.original?.length || 0), 0))
const status = computed(() => stopping.value ? '正在保存最后一句' : active.value ? '正在聆听' : error.value ? '转写已中断' : '转写已结束')
const bars = Array.from({ length: 64 }, (_, index) => 8 + Math.abs(Math.sin(index * 1.72) * Math.cos(index * .27)) * 32)
let disposed = false, leavingSession = false
let translationTimer: ReturnType<typeof setTimeout> | undefined, polling = false, pollFailures = 0
let pollRequest: AbortController | undefined

watch([active, stopping], ([isActive, isStopping], [wasActive, wasStopping]) => {
  if ((wasActive || wasStopping) && !isActive && !isStopping && !starting.value && !disposed && !leavingSession && !error.value && ownsSession.value) {
    void router.push(`/tasks/${taskId.value}`)
  }
}, { flush: 'post' })

function scheduleTranslationPoll() {
  if (disposed || !ownsSession.value || active.value || !awaitingUpdates.value || polling || translationTimer || pollFailures >= 3) return
  translationTimer = setTimeout(pollTranslations, 1200)
}
async function pollTranslations() {
  translationTimer = undefined
  if (disposed || !ownsSession.value || active.value || !awaitingUpdates.value) return
  polling = true; pollRequest = new AbortController()
  try {
    mergeTask(await api<Task>(`/tasks/${taskId.value}`, { signal: pollRequest.signal }))
    pollFailures = 0; updateError.value = ''
  } catch (e) {
    if (!disposed && ++pollFailures >= 3) updateError.value = (e as Error).message
  } finally { polling = false; pollRequest = undefined; scheduleTranslationPoll() }
}
watch([active, awaitingUpdates], () => {
  if (active.value || !awaitingUpdates.value) { clearTimeout(translationTimer); translationTimer = undefined }
  else scheduleTranslationPoll()
})
async function retryUpdates() {
  pollFailures = 0; updateError.value = ''
  clearTimeout(translationTimer); translationTimer = undefined
  if (!polling) await pollTranslations()
}

function onScroll() {
  const area = scrollArea.value
  if (!area) return
  followLatest.value = area.scrollHeight - area.clientHeight - area.scrollTop < 96
  if (followLatest.value) hasNewContent.value = false
}
async function scrollToLatest() {
  followLatest.value = true; hasNewContent.value = false
  await nextTick()
  if (!disposed && scrollArea.value) scrollArea.value.scrollTop = scrollArea.value.scrollHeight
}
watch([segments, partial, mode], async () => {
  if (search.value.trim()) return
  const shouldFollow = followLatest.value
  await nextTick()
  if (disposed) return
  if (shouldFollow) await scrollToLatest()
  else hasNewContent.value = true
}, { deep: true, flush: 'post' })

function speakerStyle(name?: string | null) { return colorsForSpeaker(speakerColors.value, name) }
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
function segmentNumber(segment: Partial<Segment>) { return (segment.position ?? segments.value.indexOf(segment)) + 1 }
function mergeTask(task: Task) {
  if (disposed || task.id !== taskId.value) return
  for (const segment of task.segments) {
    const existing = segments.value.find(item => item.id === segment.id)
    if (!existing) segments.value.push(segment)
    else {
      const update = { ...segment }
      if (existing.translation_status === 'succeeded' && segment.translation_status === 'pending') {
        update.translation_status = existing.translation_status
        update.translation_zh = existing.translation_zh ?? null; update.translation_en = existing.translation_en ?? null; update.translation_error = existing.translation_error ?? null
      }
      if (existing.speaker_status && existing.speaker_status !== 'pending' && segment.speaker_status === 'pending') {
        update.speaker = existing.speaker ?? null; update.speaker_status = existing.speaker_status
        update.speaker_confidence = existing.speaker_confidence; update.speaker_note = existing.speaker_note
      }
      Object.assign(existing, update)
    }
  }
  segments.value.sort((first, second) => (first.position ?? 0) - (second.position ?? 0))
}
async function selectMode(value: Mode) {
  if (changingMode.value || retryingTranslation.value || value === mode.value) return
  const previous = mode.value
  requestedMode.value = value; translationError.value = ''; changingMode.value = true; pollFailures = 0
  try {
    const updated = await api<Task>(`/tasks/${taskId.value}/mode`, { method: 'PATCH', body: JSON.stringify({ display_mode: value }) })
    if (!disposed) { mergeTask(updated); mode.value = value; realtimeSession.mode.value = value }
  } catch (e) { if (!disposed) { mode.value = previous; translationError.value = (e as Error).message } } finally { changingMode.value = false; scheduleTranslationPoll() }
}
async function retryTranslation() {
  if (changingMode.value || retryingTranslation.value || !capabilities.value?.translation) return
  if (requestedMode.value && requestedMode.value !== 'original' && mode.value === 'original') { await selectMode(requestedMode.value); return }
  retryingTranslation.value = true; translationError.value = ''; pollFailures = 0
  try {
    await api(`/tasks/${taskId.value}/translate`, { method: 'POST' })
    mergeTask(await api<Task>(`/tasks/${taskId.value}`))
  } catch (e) { if (!disposed) translationError.value = (e as Error).message } finally { retryingTranslation.value = false; scheduleTranslationPoll() }
}
async function changeSpeaker(name: string, select?: HTMLSelectElement) {
  if (!active.value || stopping.value || speakerChanging.value || name === speaker.value) { if (select) select.value = speaker.value; return }
  try { await recorder.setSpeaker(name) } catch (e) { if (!disposed) toast((e as Error).message, true) }
  finally { if (!disposed && select) select.value = speaker.value }
}
async function openSpeakerForm() {
  addingSpeaker.value = !addingSpeaker.value
  if (addingSpeaker.value) { await nextTick(); speakerInput.value?.focus() }
}
async function addSpeaker() {
  const name = newSpeakerName.value.trim()
  if (!name || name.length > 40 || knownSpeakers.value.length >= 8 || speakerChanging.value) return
  await changeSpeaker(name)
  if (speaker.value === name) {
    if (!speakerNames.value.includes(name)) speakerNames.value.push(name)
    addingSpeaker.value = false; newSpeakerName.value = ''
  }
}
function displayedText(segment: Partial<Segment>) {
  if (mode.value === 'original' || segment.translation_status !== 'succeeded') return segment.original || ''
  if (mode.value === 'bilingual') return `${segment.translation_zh || ''}\n${segment.translation_en || ''}`
  return dominantLanguage(segment.original || '') === 'zh' ? segment.translation_en || '' : segment.translation_zh || ''
}
async function copyDisplayed() {
  if (!filtered.value.length || copying.value) return
  copying.value = true
  try {
    await navigator.clipboard.writeText(filtered.value.map(segment => `${segment.speaker ? `${segment.speaker}：\n` : ''}${displayedText(segment)}`).join('\n\n'))
    toast(search.value.trim() ? '匹配的文字已复制。' : '已确认的文字已复制。')
  } catch { toast('复制失败，请允许浏览器访问剪贴板，或结束转写后导出。', true) } finally { copying.value = false }
}

async function finish() {
  if (stopping.value || !active.value) return
  await recorder.stop()
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (ownsSession.value && (active.value || stopping.value || starting.value)) event.preventDefault()
}
function leaveSession() {
  if (!ownsSession.value) return true
  if ((active.value || stopping.value || starting.value) && !window.confirm('实时转写还没有结束，确定离开吗？已确认的文字会保留。')) return false
  leavingSession = true
  recorder.cleanup()
  return true
}
onBeforeRouteLeave(leaveSession)
onBeforeRouteUpdate(to => {
  if (String(to.params.id) === String(route.params.id)) return
  if (!leaveSession()) return false
  return { path: `/tasks/${to.params.id}`, replace: true }
})
onMounted(() => {
  if (!ownsSession.value) { void router.replace(`/tasks/${route.params.id}`); return }
  window.addEventListener('beforeunload', beforeUnload)
  void scrollToLatest()
  scheduleTranslationPoll()
})
onUnmounted(() => {
  disposed = true
  clearTimeout(translationTimer); pollRequest?.abort()
  window.removeEventListener('beforeunload', beforeUnload)
  if (ownsSession.value) recorder.cleanup()
})
</script>

<template>
  <div v-if="ownsSession" class="page-width realtime-page">
    <RouterLink to="/" class="back-link"><Icon name="ChevronLeft" :size="16" />返回工作台</RouterLink>
    <div class="live-heading">
      <div><span class="live-kicker">实时转写</span><h1>{{ active || stopping ? '正在记录你的表达' : error ? '这次转写已中断' : '本次实时记录' }}</h1><p>{{ active || stopping ? '专注说话，每一句文字都在这里。' : '已确认的文字已保留，可继续校对与导出。' }}</p></div>
      <div class="live-record-meta"><span><Icon name="Languages" :size="15" />{{ languageNames[language] }}</span><span><Icon name="ShieldCheck" :size="15" />仅保存文字</span></div>
    </div>

    <section class="live-control-bar" aria-label="录音状态与控制">
      <div class="live-mic" :class="{ listening: active && !stopping }"><Icon name="AudioLines" :size="29" /></div>
      <div class="live-state"><span class="live-status" :class="{ listening: active && !stopping, interrupted: !!error }"><i></i>{{ status }}</span><small>{{ stopping ? '等待完整语句确认后保存' : active ? '麦克风已连接，开始说话吧' : '已确认的文字已保留' }}</small></div>
      <div class="live-wave" aria-hidden="true"><i v-for="(height, index) in bars" :key="index" :style="{ height: `${active && !stopping ? 6 + height * Math.max(.16, Math.min(level, 1.5)) : 6}px` }"></i></div>
      <div class="live-clock"><Icon name="Clock3" :size="17" /><span>{{ recorder.clock(seconds) }}</span></div>
      <button v-if="active || stopping" class="button live-stop" :disabled="stopping" @click="finish"><Icon :name="stopping ? 'LoaderCircle' : 'Square'" :class="{ spin: stopping }" :size="17" />{{ stopping ? '正在保存…' : '结束转写' }}</button>
      <RouterLink v-else :to="`/tasks/${taskId}`" class="button primary"><Icon name="PencilLine" :size="17" />校对与导出</RouterLink>
    </section>

    <div v-if="speakers === 'auto'" class="live-auto-speakers" role="status" aria-label="自动发言人识别">
      <div class="live-auto-heading"><span><Icon name="AudioLines" :size="16" />自动识别</span><span class="live-speaker-count">{{ identifiedSpeakers.length ? `已识别 ${identifiedSpeakers.length} 位发言人` : pendingSpeakers ? '正在识别发言人' : segments.length ? '尚未确定发言人' : active ? '等待声音识别发言人' : '本次暂无发言人记录' }}</span><span v-for="name in identifiedSpeakers" :key="name" class="live-speaker-tag" :style="speakerStyle(name)"><i></i>{{ name }}</span></div>
      <p v-if="pendingSpeakers">正在识别 {{ pendingSpeakers }} 句的发言人，文字已实时保留。</p><p v-else-if="failedSpeakers">部分发言人尚未识别，文字会继续记录，结束后可校对标签。<RouterLink v-if="!active && !stopping" to="/" class="text-button">重新选择识别方式</RouterLink></p><p v-else-if="uncertainSpeakers">部分发言人暂未确定，结束后可校对标签。</p><p v-else>无需手动切换，同一发言人的文字使用同一颜色。</p>
    </div>

    <div v-if="speakers === 'manual'" class="live-speaker-controls" aria-label="发言人标记">
      <div class="live-speaker-picker"><label for="live-speaker">当前发言人</label><div class="live-speaker-select-wrap" :style="speakerStyle(speaker)"><i></i><select id="live-speaker" class="live-speaker-select" :value="speaker" aria-label="当前发言人" :disabled="!active || stopping || speakerChanging" @change="changeSpeaker(($event.target as HTMLSelectElement).value, $event.target as HTMLSelectElement)"><option v-for="name in knownSpeakers" :key="name" :value="name">{{ name }}</option></select><Icon name="ChevronDown" :size="14" /></div><button class="text-button live-add-speaker" :disabled="!active || stopping || speakerChanging || knownSpeakers.length >= 8" :aria-expanded="addingSpeaker" @click="openSpeakerForm"><Icon name="Plus" :size="14" />添加发言人</button></div>
      <p>{{ speakerChanging ? '正在切换发言人…' : '发言人变化时切换，颜色随标签保留。切换从下一句话生效。' }}</p>
      <form v-if="addingSpeaker" class="live-speaker-form" @submit.prevent="addSpeaker"><input ref="speakerInput" v-model="newSpeakerName" maxlength="40" aria-label="新发言人名称" placeholder="输入姓名或称呼" /><button class="button small" :disabled="!newSpeakerName.trim() || speakerChanging" type="submit">添加并切换</button><button class="icon-button" type="button" aria-label="取消添加发言人" @click="addingSpeaker = false"><Icon name="X" :size="16" /></button></form>
    </div>

    <div v-if="error" class="live-error" role="alert"><Icon name="CircleAlert" :size="20" /><div><strong>这次转写已中断</strong><p>{{ error }}</p></div><RouterLink :to="`/tasks/${taskId}`" class="button small">查看已保留文字<Icon name="ArrowRight" :size="15" /></RouterLink></div>

    <section class="panel live-paper" :class="{ 'large-text': largeText }" aria-label="实时转写文字">
      <div class="live-paper-toolbar">
        <div class="live-mode-tabs" role="group" aria-label="显示方式">
          <button v-for="item in ([['original', '原文'], ['translation', '译文'], ['bilingual', '中英双语']] as const)" :key="item[0]" :aria-pressed="mode === item[0]" :class="{ selected: mode === item[0] }" :disabled="changingMode || retryingTranslation || (item[0] !== 'original' && !capabilities?.translation)" :title="item[0] !== 'original' && !capabilities?.translation ? '翻译服务尚未配置' : undefined" @click="selectMode(item[0])">{{ item[1] }}</button>
        </div>
        <div class="live-reading-tools"><button class="text-button live-font-toggle" :aria-pressed="largeText" @click="largeText = !largeText">{{ largeText ? '标准字号' : '大字阅读' }}</button><button class="text-button live-copy" :disabled="!filtered.length || copying" @click="copyDisplayed">{{ copying ? '复制中…' : '复制文字' }}</button><div class="live-search"><Icon name="Search" :size="15" /><input v-model="search" aria-label="搜索实时转写文字" placeholder="搜索文字或发言人…" /><button v-if="search" class="icon-button" aria-label="清除实时搜索" @click="search = ''"><Icon name="X" :size="14" /></button></div></div>
      </div>
      <div class="live-paper-info"><span class="live-text-count">{{ search.trim() ? `${filtered.length} / ${segments.length}` : segments.length }} 个段落<span>·</span>{{ wordCount }} 字</span><span v-if="!capabilities?.translation">翻译暂不可用，原文仍可完整记录。</span><span v-else-if="changingMode">正在切换显示方式…</span><span v-else>{{ mode === 'original' ? '原文实时记录，可随时切换译文' : '完整语句确认后生成译文' }}</span></div>
      <div v-if="updateError" class="live-translation-status failed" role="status"><span>暂时无法更新识别标签或译文：{{ updateError }}</span><button class="text-button live-update-retry" @click="retryUpdates">重新获取</button></div>
      <div v-if="translationError || (mode !== 'original' && (translating || needsTranslation || retryingTranslation))" class="live-translation-status" :class="{ failed: translationError || failedTranslation }" role="status"><span>{{ translationError || (retryingTranslation || translating ? '正在生成译文，原文已保留…' : failedTranslation ? '部分翻译未完成，原文已保留。' : '部分段落尚未生成译文，原文已保留。') }}</span><button v-if="translationError || needsTranslation" class="text-button live-translation-retry" :disabled="changingMode || retryingTranslation || !capabilities?.translation" @click="retryTranslation">{{ retryingTranslation ? '请求中…' : '重试翻译' }}</button></div>

      <div class="live-paper-content">
        <div ref="scrollArea" class="live-scroll-area" tabindex="0" aria-label="实时转写正文" @scroll="onScroll">
          <div v-if="search.trim() && !filtered.length" class="live-empty"><span><Icon name="Search" :size="30" /></span><h2>没有匹配的文字</h2><p>换一个关键词或发言人名称试试，录音会继续。</p><button class="text-button" @click="search = ''">清除搜索</button></div>
          <div v-else-if="!segments.length && !partial" class="live-empty"><span><Icon :name="active ? 'Mic' : 'FileText'" :size="30" /></span><h2>{{ active ? '准备好了，请开始说话' : '本次还没有确认的文字' }}</h2><p>{{ active ? '说完一句话后，文字会自动出现在这里。' : '可以返回工作台，重新开始一段转写。' }}</p></div>
          <div class="live-transcript-text" role="log" aria-live="polite" aria-relevant="additions text" :aria-busy="stopping">
            <article v-for="segment in filtered" :key="segment.id ?? segmentNumber(segment)" class="live-segment" :style="speakerStyle(segment.speaker)">
              <div class="live-segment-meta"><span v-if="segment.speaker" class="live-speaker-tag"><i></i>{{ segment.speaker }}</span><span v-else-if="speakers === 'auto'" class="live-speaker-analysis" :class="segment.speaker_status"><Icon :name="segment.speaker_status === 'pending' ? 'LoaderCircle' : 'CircleHelp'" :class="{ spin: segment.speaker_status === 'pending' }" :size="12" />{{ segment.speaker_status === 'pending' ? '识别发言人中…' : segment.speaker_status === 'failed' ? '发言人识别未完成' : '发言人暂未确定' }}</span><span>段落 {{ segmentNumber(segment) }}</span><span v-if="segment.start_ms != null">{{ recorder.clock(segment.start_ms / 1000) }}</span><span class="live-confirmed"><Icon name="Check" :size="12" />文字已确认</span></div>
              <div class="live-bubble"><p v-if="mode === 'original'" class="live-original"><template v-for="(part, idx) in highlightParts(segment.original)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
              <template v-else-if="segment.translation_status === 'succeeded'">
                <template v-if="mode === 'bilingual'"><span class="live-language-label">中文</span><p class="live-original"><template v-for="(part, idx) in highlightParts(segment.translation_zh)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><span class="live-language-label english">English</span><p class="live-translation"><template v-for="(part, idx) in highlightParts(segment.translation_en)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><p v-if="segment.language === 'mixed'" class="live-original-reference">识别原文：{{ segment.original }}</p></template>
                <p v-else :class="dominantLanguage(segment.original || '') === 'zh' ? 'live-translation' : 'live-original'"><template v-for="(part, idx) in highlightParts(dominantLanguage(segment.original || '') === 'zh' ? segment.translation_en : segment.translation_zh)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p>
              </template>
              <template v-else><span class="live-language-label">原文</span><p class="live-original"><template v-for="(part, idx) in highlightParts(segment.original)" :key="idx"><mark v-if="part.match" class="search-hit">{{ part.text }}</mark><template v-else>{{ part.text }}</template></template></p><p class="live-translation-note"><Icon :name="segment.translation_status === 'failed' ? 'CircleAlert' : 'Languages'" :size="14" />{{ segment.translation_status === 'failed' ? '翻译未完成，原文已保留，可重试翻译。' : segment.translation_status === 'pending' ? '正在翻译，原文已保留…' : '译文尚未生成，原文已保留。' }}</p></template></div><p v-if="speakers === 'auto' && !segment.speaker && ['uncertain', 'failed'].includes(segment.speaker_status || '')" class="live-speaker-note">{{ segment.speaker_note || '暂未确定发言人，结束后可校对标签。' }}</p>
            </article>
            <div v-if="partial && !search.trim()" class="live-partial" :style="speakers === 'auto' ? {} : speakerStyle(partialSpeaker)"><div class="live-segment-meta"><span v-if="partialSpeaker && speakers !== 'auto'" class="live-speaker-tag"><i></i>{{ partialSpeaker }}</span><span>正在识别</span></div><div class="live-bubble"><p v-if="mode !== 'translation'">{{ partial }}<span class="live-caret"></span></p><p v-else class="live-translation-note">正在聆听，完整语句确认后生成译文…</p></div></div>
          </div>
        </div>
        <button v-if="!followLatest && !search.trim()" class="button small live-latest" @click="scrollToLatest"><Icon name="ArrowRight" :size="14" />{{ hasNewContent ? '有新文字 · 回到最新内容' : '回到最新内容' }}</button>
      </div>

      <div class="live-paper-footer"><span><Icon name="CheckCircle2" :size="15" />已确认文字自动保留</span><span>{{ active || stopping ? '结束转写后，可校对与导出' : '可前往记录页校对与导出' }}</span></div>
    </section>
    <p class="live-footnote"><Icon name="Headphones" :size="14" />建议在安静环境下使用，佩戴耳机效果更佳</p>
  </div>
</template>

<style scoped>
.realtime-page{width:min(1320px,calc(100% - 80px));padding:30px 0 26px;min-height:calc(100vh - 180px)}
.realtime-page .back-link{font-size:12px;margin-bottom:24px;color:#75867b}
.live-heading{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;margin-bottom:25px}
.live-kicker{font-size:11px;color:var(--green);letter-spacing:1.5px}
.live-heading h1{font-size:29px;letter-spacing:.4px;margin:8px 0 9px}
.live-heading p{font-size:13px;color:var(--muted);margin:0}
.live-record-meta{display:flex;gap:20px;font-size:12px;color:#7d8d82;padding-bottom:4px}
.live-record-meta>span{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
.live-control-bar{display:flex;align-items:center;gap:20px;padding:20px 24px;background:#edf5f0;border:1px solid #dce9e1;border-radius:12px;margin-bottom:23px}
.live-mic{width:52px;height:52px;border-radius:15px;display:grid;place-items:center;background:#dfece4;color:var(--green);flex-shrink:0}
.live-state{min-width:170px}
.live-status{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:500;color:#587563}
.live-status i{width:6px;height:6px;flex-shrink:0;background:#7b9b86;border-radius:50%}
.live-status.listening i{background:#bd6b5b;box-shadow:0 0 0 4px #bd6b5b12}
.live-status.interrupted{color:#af6554}
.live-status.interrupted i{background:#af6554}
.live-state small{display:block;font-size:11px;color:#879a8c;margin-top:8px}
.live-wave{display:flex;align-items:center;gap:4px;overflow:hidden;flex:1;height:45px;mask-image:linear-gradient(90deg,transparent,#000 8%,#000 92%,transparent)}
.live-wave i{width:3px;flex-shrink:0;border-radius:3px;background:#8aad97;transition:height .12s;opacity:.65}
.live-clock{display:flex;align-items:center;gap:7px;color:#5e7b69;font-size:19px;font-variant-numeric:tabular-nums;letter-spacing:.6px;white-space:nowrap}
.live-clock>svg{color:#8da292}
.live-stop{color:#b06050;border-color:#eacbbf;background:#fff7f3;min-width:130px}
.live-stop:hover:not(:disabled){background:#fceee7}
.live-auto-speakers{margin:-7px 3px 20px}
.live-auto-heading{display:flex;align-items:center;flex-wrap:wrap;gap:10px 13px}
.live-auto-heading>span:first-child{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--green);font-weight:500}
.live-speaker-count{font-size:11px;color:#899b8e}
.live-auto-heading>.live-speaker-tag{font-size:10px;padding:4px 7px}
.live-auto-speakers>p{font-size:11px;line-height:1.8;color:#91a194;margin:9px 0 0}
.live-auto-speakers>p>a{display:inline-flex;font-size:11px;color:var(--green);margin-left:10px}
.live-speaker-analysis{display:inline-flex;align-items:center;gap:5px;font-size:10px;background:#f3f6f3;border:1px solid #e3e9e3;padding:5px 7px;border-radius:5px;color:#8b9b8e}
.live-speaker-analysis.uncertain,.live-speaker-analysis.failed{color:#a08969;background:#faf7f1;border-color:#ede4d6}
.live-speaker-note{font-size:11px;color:#97a092;line-height:1.8;margin:9px 0 0}
.live-speaker-controls{display:flex;align-items:center;justify-content:space-between;gap:12px 20px;flex-wrap:wrap;margin:-7px 3px 20px}
.live-speaker-picker{display:flex;align-items:center;gap:12px;min-width:0}
.live-speaker-picker>label{font-size:12px;color:#7c8d80;white-space:nowrap}
.live-speaker-select-wrap{--speaker-bg:#edf5ef;--speaker-border:#cbded1;--speaker-color:#3b6c50;display:flex;align-items:center;position:relative;min-width:125px;max-width:260px;color:var(--speaker-color)}
.live-speaker-select-wrap>i{position:absolute;left:12px;width:6px;height:6px;border-radius:50%;background:var(--speaker-color);pointer-events:none}
.live-speaker-select-wrap>svg{position:absolute;right:11px;pointer-events:none}
.live-speaker-select-wrap>select{appearance:none;padding:9px 30px 9px 26px;font-size:12px;color:var(--speaker-color);border-color:var(--speaker-border);background:var(--speaker-bg);overflow:hidden;text-overflow:ellipsis}
.live-add-speaker{display:flex;align-items:center;gap:4px;font-size:11px;white-space:nowrap;min-height:36px}
.live-speaker-controls>p{font-size:11px;color:#95a195;line-height:1.8;margin:0}
.live-speaker-form{display:flex;align-items:center;gap:9px;width:100%;max-width:490px}
.live-speaker-form>input{padding:9px 12px;font-size:12px}
.live-speaker-form>.icon-button{display:flex;flex-shrink:0;padding:7px}
.live-error{display:flex;align-items:center;gap:14px;color:#a5604e;background:#fff3ed;border:1px solid #f0ddd1;border-radius:10px;padding:16px 20px;margin:0 0 23px}
.live-error>svg{flex-shrink:0}
.live-error>div{flex:1;min-width:0}
.live-error strong{font-size:13px;font-weight:500}
.live-error p{font-size:12px;line-height:1.8;margin:6px 0 0;overflow-wrap:anywhere}
.live-paper{display:flex;flex-direction:column;overflow:hidden;border-radius:13px}
.live-paper-toolbar{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:18px 30px;border-bottom:1px solid var(--border)}
.live-mode-tabs{display:flex;align-items:center;gap:8px}
.live-mode-tabs button{padding:9px 17px;font-size:13px;color:#829088;border-radius:6px}
.live-mode-tabs button.selected{color:var(--green);background:#edf5f0;font-weight:500}
.live-reading-tools{display:flex;align-items:center;gap:18px;min-width:0}
.live-reading-tools>.text-button{font-size:11px;white-space:nowrap;min-height:32px}
.live-search{display:flex;align-items:center;gap:7px;border:1px solid #e3eae4;border-radius:7px;padding:0 10px;width:220px;min-width:0;background:#fafcfb;color:#95a396}
.live-search>input{border:0!important;background:transparent!important;border-radius:4px!important;padding:9px 0!important;font-size:11px;min-width:0}
.live-search>svg,.live-search>button{flex-shrink:0}
.live-search>button{display:flex;padding:2px}
.live-paper-info{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:13px 31px 5px;font-size:10px;color:#98a49b}
.live-translation-status{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:12px 30px;font-size:11px;line-height:1.8;color:#7c947f;background:#f4f8f1;margin-top:9px}
.live-translation-status.failed{color:#ac7855;background:#fff6ee}
.live-translation-status>button{font-size:11px;white-space:nowrap;min-height:26px}
.live-text-count{display:flex;align-items:center;gap:9px;font-size:11px;color:#8c9a91;white-space:nowrap}
.live-text-count>span{color:#b1bdb5}
.live-paper-content{position:relative}
.live-scroll-area{height:clamp(420px,calc(100dvh - 395px),760px);overflow-y:auto;overscroll-behavior:contain;padding:8px 46px 30px;scrollbar-gutter:stable}
.live-scroll-area:focus-visible{outline-offset:-4px}
.live-segment{--speaker-bg:#f8faf8;--speaker-border:#e1e8e2;--speaker-color:#647c6a;padding:23px 0 22px;border-bottom:1px solid #edf1ee}
.live-segment:last-child{border-bottom:0}
.live-segment-meta{display:flex;align-items:center;gap:12px;font-size:11px;color:#8b9b91;margin-bottom:13px;font-variant-numeric:tabular-nums}
.live-confirmed{display:inline-flex;align-items:center;gap:4px;color:#9aad9d;font-size:10px;margin-left:auto}
.live-speaker-tag{display:inline-flex;align-items:center;gap:6px;padding:5px 8px;border-radius:5px;font-size:11px;color:var(--speaker-color);background:var(--speaker-bg);border:1px solid var(--speaker-border);max-width:55%;overflow-wrap:anywhere}
.live-speaker-tag>i{width:5px;height:5px;border-radius:50%;background:var(--speaker-color);flex-shrink:0}
.live-bubble{width:fit-content;max-width:100%;padding:13px 18px;border:1px solid var(--speaker-border);border-radius:12px;background:var(--speaker-bg)}
.live-original,.live-translation{font-size:17px;color:var(--ink);line-height:2;white-space:pre-wrap;overflow-wrap:anywhere;margin:0}
.live-translation{font-family:'DM Sans','Microsoft YaHei',sans-serif;color:#65786c;font-size:16px;line-height:1.95}
.live-language-label{display:block;font-size:10px;color:#7e9a88;letter-spacing:.4px;margin-bottom:5px}
.live-language-label.english{margin-top:17px;letter-spacing:1px;color:#95a99b}
.live-original-reference{border-top:1px dashed #e4ece6;margin:17px 0 0;padding-top:12px;font-size:12px;color:#8b9b91;white-space:pre-wrap;overflow-wrap:anywhere}
.live-translation-note{display:flex;align-items:flex-start;gap:6px;font-size:12px;color:#8b9b91;margin:11px 0 0;line-height:1.8}
.live-translation-note>svg{margin-top:3px;flex-shrink:0}
.live-partial{--speaker-bg:#f8faf8;--speaker-border:#e1e8e2;--speaker-color:#647c6a;padding:25px 0 6px}
.live-partial .live-bubble{opacity:.72}
.live-partial .live-bubble>p:not(.live-translation-note){font-size:17px;line-height:2;color:#6c8974;white-space:pre-wrap;overflow-wrap:anywhere;margin:0}
.live-paper.large-text .live-original,.live-paper.large-text .live-partial .live-bubble>p:not(.live-translation-note){font-size:21px}
.live-paper.large-text .live-translation{font-size:20px}
.live-partial>p:not(.live-translation-note){font-size:17px;line-height:2;color:#92a399;white-space:pre-wrap;overflow-wrap:anywhere;margin:0}
.live-caret{display:inline-block;width:2px;height:17px;background:var(--green);vertical-align:-2px;margin-left:4px;animation:blink 1.1s step-end infinite}
.live-empty{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:380px;text-align:center;color:#9aaca0}
.live-empty>span{display:grid;place-items:center;width:70px;height:70px;background:#f1f7f2;border:1px solid #e1ebe3;border-radius:21px;color:#83a28d;margin-bottom:22px}
.live-empty h2{font-size:18px;font-weight:500;color:#5b7867;margin:0 0 10px}
.live-empty p{font-size:13px;color:#91a195;margin:0}
.live-empty>.text-button{margin-top:14px;font-size:12px;padding:7px}
.live-latest{position:absolute;bottom:18px;left:50%;transform:translateX(-50%);border-color:#c9dece;color:var(--green);background:#fff;box-shadow:0 4px 18px #244c3214;gap:7px}
.live-latest>svg{transform:rotate(90deg)}
.live-paper-footer{padding:16px 30px;border-top:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:11px;color:#91a293;background:#fcfdfc}
.live-paper-footer>span:first-child{display:flex;align-items:center;gap:7px}
.live-paper-footer>span:last-child{color:#a4aea7}
.search-hit{background:#f7e9a0;color:inherit;border-radius:3px;padding:0 2px}
.live-footnote{display:flex;align-items:center;justify-content:center;gap:6px;font-size:11px;color:#9aaa9d;margin:19px 0 0}
@media(max-width:1050px){.realtime-page{width:calc(100% - 56px)}.live-control-bar{gap:15px;padding:18px 20px}.live-state{min-width:155px}.live-record-meta{gap:13px}.live-scroll-area{padding-left:32px;padding-right:32px}.live-wave{gap:3px}}
@media(max-width:760px){.realtime-page{width:calc(100% - 36px);padding-top:23px}.realtime-page .back-link{margin-bottom:20px}.live-heading{align-items:flex-start;flex-direction:column;gap:15px;margin-bottom:20px}.live-heading h1{font-size:24px;margin-top:7px}.live-heading p{font-size:12px}.live-record-meta{font-size:11px;gap:18px}.live-control-bar{display:grid;grid-template-columns:42px minmax(0,1fr) auto;gap:13px;padding:16px;margin-bottom:19px}.live-mic{width:42px;height:42px;border-radius:12px}.live-mic>svg{width:25px}.live-state{min-width:0}.live-state small{font-size:10px;line-height:1.6;margin-top:5px}.live-status{font-size:13px}.live-clock{font-size:17px;gap:5px}.live-clock>svg{display:none}.live-wave{grid-column:1/3;grid-row:2;height:33px;gap:3px}.live-control-bar>.button{grid-column:3;grid-row:2;padding:8px 10px;min-width:0;min-height:35px;font-size:11px;gap:6px}.live-error{padding:14px;gap:10px;flex-wrap:wrap}.live-error>.button{margin-left:30px}.live-paper-toolbar{padding:14px 15px;gap:10px;flex-wrap:wrap}.live-mode-tabs{gap:4px}.live-mode-tabs button{font-size:12px;padding:8px 12px}.live-text-count{font-size:10px;gap:6px}.live-scroll-area{height:clamp(390px,calc(100dvh - 420px),650px);padding:5px 22px 25px;scrollbar-gutter:auto}.live-segment{padding:22px 0}.live-segment-meta{font-size:10px;gap:10px;margin-bottom:11px}.live-original,.live-partial>p:not(.live-translation-note){font-size:16px;line-height:1.95}.live-translation{font-size:15px}.live-confirmed{font-size:9px}.live-paper-footer{padding:13px 16px;align-items:flex-start;flex-wrap:wrap;font-size:10px;gap:8px}.live-paper-footer>span:last-child{font-size:9px}.live-empty{min-height:355px}.live-empty h2{font-size:16px}.live-empty p{font-size:12px}.live-footnote{font-size:10px;gap:5px}.live-latest{font-size:11px;max-width:calc(100% - 30px);white-space:nowrap}}
@media(max-width:380px){.live-paper-toolbar{padding-left:12px;padding-right:12px}.live-mode-tabs button{padding:8px 9px}.live-text-count{width:100%;padding-left:9px}.live-clock{font-size:15px}.live-control-bar{gap:10px;padding:14px}.live-control-bar>.button{font-size:10px;padding:7px 8px}.live-scroll-area{padding-left:18px;padding-right:18px}}
@media(max-width:1050px){.live-reading-tools{gap:12px}.live-search{width:190px}.live-paper-toolbar{padding-left:23px;padding-right:23px}.live-paper-info{padding-left:25px;padding-right:25px}}
@media(max-width:760px){.live-speaker-controls{margin:-3px 1px 18px;gap:8px}.live-speaker-picker{width:100%;gap:9px;flex-wrap:wrap}.live-speaker-picker>label{font-size:11px}.live-speaker-select-wrap{flex:1;max-width:180px;min-width:110px}.live-speaker-select-wrap>select{font-size:11px;padding-top:8px;padding-bottom:8px}.live-add-speaker{font-size:10px;margin-left:auto}.live-speaker-controls>p{font-size:10px}.live-speaker-form{gap:7px}.live-speaker-form>input{min-width:0;font-size:11px}.live-speaker-form>.button{font-size:11px;padding:7px 9px}.live-paper-toolbar{padding:13px 15px;gap:9px}.live-reading-tools{width:100%;flex-wrap:wrap;gap:8px 17px}.live-reading-tools>.text-button{font-size:11px;min-height:29px}.live-search{width:100%;font-size:11px}.live-search>input{padding:8px 0!important}.live-paper-info{padding:12px 17px 4px;align-items:flex-start;flex-wrap:wrap;gap:7px}.live-paper-info>span:last-child{font-size:9px}.live-text-count{width:auto;padding-left:0}.live-translation-status{padding:10px 17px;font-size:10px;gap:10px}.live-translation-status>button{font-size:10px}.live-bubble{padding:11px 13px}.live-speaker-tag{font-size:10px;padding:4px 7px;max-width:50%}.live-segment-meta{flex-wrap:wrap;gap:8px}.live-partial .live-bubble>p:not(.live-translation-note){font-size:16px;line-height:1.95}.live-paper.large-text .live-original,.live-paper.large-text .live-partial .live-bubble>p:not(.live-translation-note){font-size:19px}.live-paper.large-text .live-translation{font-size:18px}.live-scroll-area{height:clamp(390px,calc(100dvh - 510px),650px)}}
@media(max-width:760px){.live-auto-speakers{margin:-3px 1px 18px}.live-auto-heading{gap:8px 10px}.live-auto-heading>span:first-child{font-size:11px}.live-speaker-count,.live-auto-speakers>p,.live-auto-speakers>p>a{font-size:10px}.live-auto-heading>.live-speaker-tag,.live-speaker-analysis{font-size:9px}.live-speaker-note{font-size:10px}}
@media(prefers-reduced-motion:reduce){.live-wave i{transition:none}.live-caret{animation:none}}
</style>
