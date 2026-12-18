<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { isNavigationFailure, onBeforeRouteLeave, useRouter } from 'vue-router'
import Icon from '../components/Icon.vue'
import { api, capabilities, dominantLanguage, requireAuth, toast, type Capabilities, type Language, type Mode, type RealtimeSpeakers } from '../lib/api'
import { realtimeSession, startRealtime } from '../lib/realtime'
const router = useRouter(), tab = ref<'realtime' | 'upload'>('realtime')
const settings = ref({ realtime: { language: 'zh' as Language, mode: 'original' as Mode }, upload: { language: 'zh' as Language, mode: 'original' as Mode } })
const speakers = ref('auto'), restoreAudio = ref(false), file = ref<File | null>(null), fileInput = ref<HTMLInputElement>()
const dragging = ref(false), busy = ref(false), progress = ref(0), phase = ref(''), error = ref('')
const consent = ref(false), recorder = realtimeSession.recorder, handingOff = ref(false)
const recordingMode = ref<Mode>('original')
const realtimeSpeakers = ref<RealtimeSpeakers>('auto'), checkingSpeakers = ref(false)
const autoSpeakerUnavailable = computed(() => realtimeSpeakers.value === 'auto' && !capabilities.value?.realtime_diarization)
const { active, stopping, seconds, level, partial, segments } = recorder
const current = computed(() => settings.value[tab.value])
const bars = Array.from({ length: 56 }, (_, i) => 8 + Math.abs(Math.sin(i * 1.72) * Math.cos(i * .27)) * 54)
const maxMb = computed(() => capabilities.value?.max_file_mb ?? 100)
const maxMinutes = computed(() => capabilities.value?.max_duration_minutes ?? 20)
watch(tab, () => { error.value = '' })
function pickFile(value?: File) {
  if (busy.value || active.value) return
  error.value = ''; if (!value) return
  if (!/\.(mp3|wav|m4a)$/i.test(value.name)) { error.value = '请选择 MP3、WAV 或 M4A 格式的音频。'; return }
  if (value.size > maxMb.value * 1024 * 1024 || value.size === 0) { error.value = `文件大小需要在 0–${maxMb.value} MB 之间。`; return }
  file.value = value
}
function drop(event: DragEvent) { dragging.value = false; pickFile(event.dataTransfer?.files[0]) }
async function upload() {
  if (!requireAuth()) return
  if (!file.value) { fileInput.value?.click(); return }
  if (!capabilities.value?.upload) { error.value = '上传转写服务尚未配置，请联系管理员配置文件识别接口和音频存储。'; return }
  if (speakers.value === 'auto' && !capabilities.value?.diarization) { error.value = '自动识别发言人暂不可用，可选择单人后继续。'; return }
  busy.value = true; error.value = ''; progress.value = 0; phase.value = '正在准备上传'
  try {
    const selected = file.value
    const ticket = await api<{ id: string; url: string; headers: Record<string, string> }>('/uploads/presign', { method: 'POST', body: JSON.stringify({ filename: selected.name, size: selected.size }) })
    phase.value = '正在上传音频'
    await new Promise<void>((resolve, reject) => {
      const xhr = new XMLHttpRequest(); xhr.open('PUT', ticket.url); xhr.timeout = 15 * 60 * 1000
      Object.entries(ticket.headers).forEach(([key, value]) => xhr.setRequestHeader(key, value))
      xhr.upload.onprogress = e => { if (e.lengthComputable) progress.value = Math.round(e.loaded / e.total * 100) }
      xhr.onload = () => xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error('音频上传失败，请检查 OSS 上传权限和跨域配置后重试。'))
      xhr.onerror = () => reject(new Error('上传连接中断，请检查网络或 OSS 跨域配置。'))
      xhr.ontimeout = () => reject(new Error('上传超时，请检查网络后重新选择音频。'))
      xhr.send(selected)
    })
    phase.value = restoreAudio.value ? '上传完成，正在校验并准备 AI 恢复音频' : '上传完成，正在校验音频'
    const task = await api<{ id: string }>('/tasks', { method: 'POST', body: JSON.stringify({ upload_id: ticket.id, title: selected.name.replace(/\.[^.]+$/, ''), language: current.value.language, display_mode: current.value.mode, speakers: speakers.value, restore_audio: restoreAudio.value }) })
    busy.value = false; toast('音频已上传，转写任务已创建。'); router.push(`/tasks/${task.id}`)
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
async function record() {
  if (!requireAuth()) return
  if (!capabilities.value?.realtime) { error.value = '实时转写服务尚未配置，请联系管理员配置支持持续音频输入的实时识别接口。'; return }
  if (autoSpeakerUnavailable.value) { error.value = '自动发言人识别暂不可用，可重新检查服务状态，或选择单人记录、手动切换。'; return }
  busy.value = true; error.value = ''
  recordingMode.value = current.value.mode
  try {
    await startRealtime(current.value.language, current.value.mode, capabilities.value.realtime_max_minutes, realtimeSpeakers.value)
    if (!recorder.active.value || !recorder.taskId.value) throw new Error(realtimeSession.error.value || '实时转写未能开始，请重试。')
    handingOff.value = true
    const failure = await router.push(`/realtime/${recorder.taskId.value}`)
    if (isNavigationFailure(failure)) {
      handingOff.value = false
      error.value = '未能打开实时转写页面，请重试。'
      recorder.cleanup()
    }
  } catch (e) { handingOff.value = false; recorder.cleanup(); error.value = (e as Error).message } finally { busy.value = false }
}
async function checkSpeakerService() {
  if (checkingSpeakers.value) return
  checkingSpeakers.value = true; error.value = ''
  try { capabilities.value = await api<Capabilities>('/capabilities') } catch (e) { error.value = (e as Error).message } finally { checkingSpeakers.value = false }
}
async function finish() { await recorder.stop(); if (recorder.taskId.value) router.push(`/tasks/${recorder.taskId.value}`) }
const hasRecording = computed(() => active.value || segments.value.length > 0 || !!recorder.taskId.value)
function beforeUnload(event: BeforeUnloadEvent) { if (active.value || busy.value) event.preventDefault() }
window.addEventListener('beforeunload', beforeUnload)
onBeforeRouteLeave(to => {
  if (handingOff.value && to.path === `/realtime/${recorder.taskId.value}`) return
  if ((active.value || busy.value) && !window.confirm('当前录音或上传还没有结束，确定离开吗？已确认的转写文字会保留。')) return false
  recorder.cleanup()
})
onUnmounted(() => { if (!handingOff.value) recorder.cleanup(); window.removeEventListener('beforeunload', beforeUnload) })
</script>
<template>
  <div class="home page-width">
    <section class="hero">
      <div class="eyebrow"><span class="tiny-wave"><i></i><i></i><i></i><i></i></span>让灵感被听见，让记录更简单</div>
      <h1>让声音成文，<span>让表达有序。</span><svg class="headline-line" viewBox="0 0 360 13" aria-hidden="true"><path d="M4 8 Q170 -1 355 7" /></svg></h1>
      <p>实时记录，上传转写，中英双语，让每一句话都有迹可循。</p>
      <div class="hero-tags"><span><Icon name="Mic" :size="15" />实时语音转写</span><i></i><span><Icon name="Languages" :size="16" />中英双语呈现</span><i></i><span><Icon name="PencilLine" :size="15" />自由校对与导出</span></div>
    </section>
    <section class="workspace" aria-label="语音转写工作台">
      <div class="workspace-controls">
        <div class="tabs" role="tablist" aria-label="选择转写方式"><button id="realtime-tab" role="tab" :aria-selected="tab === 'realtime'" aria-controls="workspace-panel" :tabindex="tab === 'realtime' ? 0 : -1" :class="{ selected: tab === 'realtime' }" :disabled="active || busy" @click="tab = 'realtime'" @keydown.right.prevent="tab = 'upload'; ($event.currentTarget as HTMLElement).nextElementSibling?.scrollIntoView({ block: 'nearest' }); ($event.currentTarget as HTMLElement).nextElementSibling && (($event.currentTarget as HTMLElement).nextElementSibling as HTMLElement).focus()"><Icon name="Mic" :size="18" />实时转写<span>LIVE</span></button><button id="upload-tab" role="tab" :aria-selected="tab === 'upload'" aria-controls="workspace-panel" :tabindex="tab === 'upload' ? 0 : -1" :class="{ selected: tab === 'upload' }" :disabled="active || busy" @click="tab = 'upload'" @keydown.left.prevent="tab = 'realtime'; (($event.currentTarget as HTMLElement).previousElementSibling as HTMLElement)?.focus()"><Icon name="Upload" :size="18" />上传音频</button></div>
        <div id="workspace-panel" class="control-content" role="tabpanel" :aria-labelledby="`${tab}-tab`">
          <h2>{{ tab === 'realtime' ? '此刻说的话，即刻成为文字' : '把录音，变成有条理的文字' }}</h2><p class="control-description">{{ tab === 'realtime' ? '打开麦克风，边说边记录，专注当下的每一次交流。' : '上传课堂、访谈或会议录音，按发言人整理内容。' }}</p>
          <div v-if="tab === 'upload'" class="upload-area" :class="{ dragging, 'has-file': file }" @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="drop">
            <input ref="fileInput" type="file" accept=".mp3,.wav,.m4a" class="sr-only" :disabled="busy" aria-label="选择音频文件" @change="pickFile(($event.target as HTMLInputElement).files?.[0])" />
            <button v-if="!file" :disabled="busy" @click="fileInput?.click()"><span class="upload-icon"><Icon name="Upload" :size="23" /></span><strong>拖拽音频到这里，或<span>点击选择文件</span></strong><small>MP3、WAV、M4A · 最大 {{ maxMb }} MB · 音频时长 0–{{ maxMinutes }} 分钟</small></button>
            <div v-else class="selected-file"><Icon name="FileAudio" :size="27" /><div><strong>{{ file.name }}</strong><small>{{ (file.size / 1024 / 1024).toFixed(2) }} MB · 已选择</small></div><button class="icon-button" aria-label="移除音频" :disabled="busy" @click="file = null"><Icon name="X" :size="17" /></button></div>
          </div>
          <fieldset :disabled="busy || active" class="settings-fieldset">
            <label :for="`${tab}-language`">{{ tab === 'realtime' ? '源语言' : '音频语言' }}<span>选择音频中的主要语言</span></label><div class="select-wrap"><Icon name="Languages" :size="18" /><select :id="`${tab}-language`" v-model="current.language"><option value="zh">中文</option><option value="en">英文</option><option value="mixed">中英文混合</option></select><Icon name="ChevronDown" :size="15" /></div>
            <template v-if="tab === 'upload'"><label for="speakers">发言人数<span>按发言人整理内容</span></label><div class="select-wrap"><Icon name="Headphones" :size="18" /><select id="speakers" v-model="speakers" :disabled="busy"><option value="auto">自动识别</option><option value="one">单人</option></select><Icon name="ChevronDown" :size="15" /></div><small class="field-note">{{ speakers === 'auto' ? '根据音频自动区分发言人并识别人数，无需预先指定。' : '按单人录音整理，所有段落标记为发言人 1。' }}</small></template>
            <template v-else><label for="realtime-speakers">发言人识别<span>用颜色区分不同发言人</span></label><div class="select-wrap"><Icon name="Headphones" :size="18" /><select id="realtime-speakers" v-model="realtimeSpeakers"><option value="auto" :disabled="!capabilities?.realtime_diarization">自动识别</option><option value="manual">手动切换发言人</option><option value="one">单人记录</option></select><Icon name="ChevronDown" :size="15" /></div><small class="field-note">{{ realtimeSpeakers === 'auto' ? (capabilities?.realtime_diarization ? '根据声音自动区分发言人，说完一句后显示标签与对应颜色。' : capabilities ? '自动识别暂不可用，可重新检查，或选择单人记录、手动切换。' : '正在检查自动发言人识别服务…') : realtimeSpeakers === 'manual' ? '发言人变化时，在转写页切换标签；切换从下一句话生效。' : '所有段落使用同一发言人标签，结束后可修改名称。' }}</small><button v-if="autoSpeakerUnavailable && capabilities" class="text-button speaker-service-check" type="button" :disabled="checkingSpeakers" @click="checkSpeakerService">{{ checkingSpeakers ? '检查中…' : '重新检查服务' }}</button></template>
            <label>{{ tab === 'realtime' ? '显示方式' : '翻译方式' }}<span>按你的习惯阅读</span></label>
            <div class="mode-options" role="group" :aria-label="tab === 'realtime' ? '显示方式' : '翻译方式'"><button v-for="item in ([['original', tab === 'realtime' ? '仅原文' : '不翻译'], ['translation', '仅译文'], ['bilingual', '中英双语']] as const)" :key="item[0]" type="button" :aria-pressed="current.mode === item[0]" :class="{ chosen: current.mode === item[0] }" :disabled="item[0] !== 'original' && !capabilities?.translation" :title="item[0] !== 'original' && !capabilities?.translation ? '翻译服务尚未配置' : undefined" @click="current.mode = item[0]">{{ item[1] }}<Icon v-if="current.mode === item[0]" name="Check" :size="13" /></button></div>
            <p v-if="current.mode !== 'original'" class="field-note">中文转英文，英文转中文。{{ current.language === 'mixed' ? '混合语言推荐中英双语，方便对照。' : '按完整语句生成译文。' }}</p>
            <p v-else-if="capabilities && !capabilities.translation" class="field-note">翻译暂不可用，原文转写可正常使用。</p>
            <label v-if="tab === 'upload'" class="restore-audio-card" :class="{ active: restoreAudio }">
              <input v-model="restoreAudio" type="checkbox" :disabled="busy" />
              <div class="restore-audio-body">
                <div class="restore-audio-title"><Icon name="Sparkles" :size="15" /><strong>恢复音频</strong><span class="restore-badge">AI 降噪增强</span></div>
                <small>使用 AI 去除背景噪音并增强语音。建议仅在音频质量较差的文件中作为最后的手段使用。</small>
              </div>
            </label>
          </fieldset>
          <label v-if="!active" class="consent"><input v-model="consent" type="checkbox" :disabled="busy" /><span>我有权使用此音频，并同意将音频发送至云端识别服务。<small>{{ tab === 'realtime' ? '实时转写仅保存文字，不保存录音。' : '录音保存至私有存储，可在历史记录中删除。' }}</small></span></label>
          <p v-if="error" class="form-error" role="alert"><Icon name="CircleAlert" :size="16" />{{ error }}</p>
          <div v-if="busy && tab === 'upload'" class="upload-progress" role="status"><div><span>{{ phase }}</span><span>{{ progress }}%</span></div><progress :value="progress" max="100"></progress></div>
          <button v-if="active" class="button stop-button full" :disabled="stopping" @click="finish"><Icon :name="stopping ? 'LoaderCircle' : 'Square'" :class="{ spin: stopping }" :size="17" />{{ stopping ? '正在保存最后一句…' : '结束转写' }}<span class="button-time">{{ recorder.clock(seconds) }}</span></button>
          <button v-else class="button primary start-button full" :disabled="busy || !consent || (tab === 'realtime' && autoSpeakerUnavailable)" @click="tab === 'realtime' ? record() : upload()"><Icon :name="busy ? 'LoaderCircle' : tab === 'realtime' ? 'Mic' : 'Upload'" :class="{ spin: busy }" :size="19" />{{ busy ? (tab === 'realtime' ? '正在连接麦克风…' : '正在处理…') : '开始转写' }}<Icon v-if="!busy" class="start-arrow" name="ArrowRight" :size="18" /></button>
          <p class="under-button"><Icon :name="tab === 'realtime' ? 'Headphones' : 'ShieldCheck'" :size="13" />{{ tab === 'realtime' ? '建议在安静环境下使用，佩戴耳机效果更佳' : '音频加密传输，仅你本人可访问' }}</p>
        </div>
      </div>
      <div class="workspace-preview">
        <div class="preview-topline"><span><i :class="{ recording: active }"></i>{{ active ? '正在聆听' : hasRecording ? '已确认文字已保留' : '从声音，到文字' }}</span><span class="preview-label">{{ hasRecording ? '实时转写' : '效果预览 · 示例内容' }}</span></div>
        <div class="sound-visual"><span class="sound-halo"></span><div class="sound-glyph"><Icon name="AudioLines" :size="31" /></div><div class="sound-bars" :class="{ moving: active }"><i v-for="(height, i) in bars" :key="i" :style="{ height: `${active ? 8 + height * Math.max(.15, level) : height}px`, '--delay': `${i * -.07}s` }"></i></div><span class="sound-time">{{ active ? recorder.clock(seconds) : '00:24' }}</span></div>
        <div class="paper-preview">
          <div class="paper-header"><div><span class="paper-icon"><Icon name="FileText" :size="18" /></span><strong>{{ active ? '正在记录你的表达' : hasRecording ? '本次实时记录' : '设计小组 · 灵感讨论' }}</strong></div><span class="paper-badge">{{ active ? '录音中' : hasRecording ? '文字已保留' : '转写示例' }}</span></div>
          <div v-if="hasRecording" class="live-transcript" aria-live="polite">
            <p v-if="!segments.length && !partial" class="muted">{{ active ? '准备好了，请开始说话…' : '本次会话尚未收到已确认的文字。' }}</p>
            <div v-for="(segment, i) in segments" :key="i" class="sample-segment">
              <span class="segment-marker">段落 {{ i + 1 }}</span>
              <p v-if="recordingMode === 'original'">{{ segment.original }}</p>
              <template v-else-if="segment.translation_status === 'succeeded'">
                <template v-if="recordingMode === 'bilingual'"><span class="language-label">中文</span><p>{{ segment.translation_zh }}</p><span class="language-label english">English</span><p class="sample-translation">{{ segment.translation_en }}</p><p v-if="segment.language === 'mixed'" class="field-note">识别原文：{{ segment.original }}</p></template>
                <p v-else>{{ dominantLanguage(segment.original || '') === 'zh' ? segment.translation_en : segment.translation_zh }}</p>
              </template>
              <template v-else><p>{{ segment.original }}</p><p class="field-note">{{ segment.translation_status === 'failed' ? '翻译未完成，原文已保留，可在记录页重试。' : '翻译中，原文已保留…' }}</p></template>
            </div>
            <p v-if="partial && recordingMode !== 'translation'" class="partial-text">{{ partial }}<span class="typing-caret"></span></p>
            <p v-else-if="partial" class="field-note">正在聆听，完整语句确认后生成译文…</p>
          </div>
          <template v-else><div class="sample-segment"><span class="segment-marker">00:00<span class="speaker-dot"></span>发言人 1</span><p>好的，我们开始今天的讨论。关于这次的课程项目，大家有没有新的想法？</p><p class="sample-translation">Let's start today's discussion. Does anyone have any new ideas for our course project?</p></div><div class="sample-segment second"><span class="segment-marker">00:12<span class="speaker-dot second"></span>发言人 2</span><p>我在想，能不能让记录这件事变得更轻松一点，让大家更专注于交流本身。</p><div class="paper-lines"><i></i><i></i></div></div></template>
          <div class="paper-bottom"><span><Icon name="CheckCircle2" :size="13" />{{ hasRecording ? '已确认文字自动保留' : '原文与译文，逐句对照' }}</span><Icon name="PencilLine" :size="15" /></div>
        </div>
        <div class="preview-footnote"><Icon name="ShieldCheck" :size="15" /><span>专注表达，记录交给听序。</span><RouterLink v-if="!active && recorder.taskId.value" :to="`/tasks/${recorder.taskId.value}`">查看本次记录<Icon name="ArrowUpRight" :size="13" /></RouterLink><RouterLink v-else-if="!active" to="/tasks/example">查看示例<Icon name="ArrowUpRight" :size="13" /></RouterLink></div>
      </div>
    </section>
    <section class="use-cases" aria-label="适用场景"><div class="use-cases-heading"><span class="section-kicker">留住每个重要时刻</span><h2>把专注，留给当下。</h2></div><article><span class="case-icon sage"><Icon name="FileText" :size="22" /></span><div><h3>课堂与学习</h3><p>知识点随时回看，跟上思路，不错过重点。</p></div></article><article><span class="case-icon lilac"><Icon name="Headphones" :size="22" /></span><div><h3>访谈与交流</h3><p>留住真实的表达，让每一个观点清晰可寻。</p></div></article><article><span class="case-icon sand"><Icon name="Languages" :size="22" /></span><div><h3>会议与协作</h3><p>中英沟通更顺畅，让共识有据可依。</p></div></article></section>
    <section class="workflow-strip"><span>从一句话，到一份好记录</span><div><span><Icon name="Mic" :size="16" />录音或上传</span><Icon name="ArrowRight" :size="14" /><span><Icon name="AudioLines" :size="16" />等待转写</span><Icon name="ArrowRight" :size="14" /><span><Icon name="PencilLine" :size="16" />回听与校对</span><Icon name="ArrowRight" :size="14" /><span><Icon name="Download" :size="16" />保存并导出</span></div></section>
  </div>
</template>
<style scoped>
.speaker-service-check{font-size:11px;color:var(--green);padding:5px 0;min-height:28px}
.restore-audio-card{display:flex;align-items:flex-start;gap:11px;margin-top:14px;padding:12px 14px;border:1px solid var(--border);border-radius:10px;background:#fafcfb;cursor:pointer;transition:border-color .18s,background .18s}
.restore-audio-card:hover{border-color:#b8cfc4;background:#f3f8f5}
.restore-audio-card.active{border-color:var(--green);background:var(--light)}
.restore-audio-card input[type=checkbox]{margin-top:3px}
.restore-audio-body{display:flex;flex-direction:column;gap:4px;min-width:0}
.restore-audio-title{display:flex;align-items:center;gap:6px;color:var(--ink);font-size:13px;line-height:1.4}
.restore-audio-title svg{color:var(--green);flex-shrink:0}
.restore-badge{font-size:10px;font-weight:600;color:var(--green);background:#e1f0e8;padding:1px 7px;border-radius:999px;margin-left:2px}
.restore-audio-body small{font-size:11.5px;line-height:1.55;color:#62756b;font-weight:400}
</style>
