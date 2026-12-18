<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { clock, type TranscriptInsights } from '../lib/api'

const props = defineProps<{
  taskId: string; insights?: TranscriptInsights | null; pending: boolean;
  hasAudio: boolean; currentTime: number; canGenerate: boolean; dirty: boolean;
}>()
const emit = defineEmits<{ seek: [milliseconds: number]; locate: [segmentId: number]; regenerate: [] }>()
const preferenceKey = 'tingxu:insights-visible'
const visible = ref(true), expanded = ref(false)
try { visible.value = localStorage.getItem(preferenceKey) !== 'false' } catch {}
watch(visible, value => { try { localStorage.setItem(preferenceKey, String(value)) } catch {} })
watch(() => props.taskId, () => { expanded.value = false })
const busy = computed(() => props.pending || ['pending', 'processing'].includes(props.insights?.status || ''))
const keywords = computed(() => props.insights?.keywords || [])
const chapters = computed(() => props.insights?.chapters || [])
const summary = computed(() => props.insights?.summary || '')
const activeChapter = computed(() => {
  let index = -1
  chapters.value.forEach((chapter, i) => { if (chapter.start_ms !== null && props.currentTime * 1000 >= chapter.start_ms) index = i })
  return index
})
const notice = computed(() => {
  if (props.pending) return '转写完成后，这里会自动整理关键词、概要和章节。'
  if (busy.value) return '正在整理关键词、全文概要与章节…'
  if (props.insights?.status === 'empty') return '对话较短，暂无速览内容。'
  if (props.insights?.status === 'failed') return props.insights.error || '内容整理未完成，可重新生成。'
  if (props.insights?.status === 'unavailable') return '内容整理服务暂不可用，转写文字已保留。'
  if (props.insights?.status === 'succeeded') return props.insights.error || ''
  return ''
})
</script>

<template>
  <section class="panel insights-panel" aria-label="转写内容速览">
    <div class="insights-heading">
      <div class="insights-title"><span class="insights-mark"><Icon name="FileText" :size="19" /></span><div><h2>内容速览</h2><p>关键词 · 全文概要 · 章节速览</p></div></div>
      <div class="insights-actions">
        <button v-if="visible && canGenerate && !busy && ['succeeded', 'failed', 'unavailable'].includes(insights?.status || '')" class="text-button regenerate-insights" :disabled="dirty" :title="dirty ? '先保存校对内容' : undefined" @click="emit('regenerate')"><Icon name="RotateCcw" :size="13" />{{ insights?.status === 'failed' ? '重新生成' : '更新速览' }}</button>
        <button class="insights-toggle" :aria-expanded="visible" :aria-controls="`insights-${taskId}`" @click="visible = !visible"><Icon :name="visible ? 'EyeOff' : 'Eye'" :size="15" />{{ visible ? '隐藏速览' : '显示速览' }}</button>
      </div>
    </div>
    <div v-if="visible" :id="`insights-${taskId}`" class="insights-content">
      <p v-if="notice" class="insights-notice" role="status"><Icon v-if="busy" name="LoaderCircle" class="spin" :size="14" />{{ notice }}</p>
      <section class="insight-section" aria-labelledby="keywords-label"><h3 id="keywords-label">关键词</h3><div v-if="keywords.length" class="keyword-list"><span v-for="word in keywords" :key="word" class="keyword-chip">{{ word }}</span></div><p v-else class="insight-empty" aria-label="暂无关键词">—</p></section>
      <section class="insight-section" aria-labelledby="summary-label"><h3 id="summary-label">全文概要</h3><template v-if="summary"><p class="summary-text" :class="{ clamped: !expanded }">{{ summary }}</p><button class="text-button summary-toggle" :aria-expanded="expanded" @click="expanded = !expanded">{{ expanded ? '收起概要' : '展开全部' }}<Icon name="ChevronDown" :size="13" :class="{ flipped: expanded }" /></button></template><p v-else class="insight-empty" aria-label="暂无全文概要">—</p></section>
      <section class="insight-section chapter-section" aria-labelledby="chapters-label"><div class="chapter-heading"><h3 id="chapters-label">章节速览</h3><span v-if="chapters.length">{{ chapters.length }} 个章节</span></div>
        <p v-if="chapters.some(chapter => chapter.start_ms === null)" class="chapter-hint">部分章节没有音频时间，暂时无法跳转。</p>
        <ol v-if="chapters.length" class="chapter-timeline">
          <li v-for="(chapter, index) in chapters" :key="chapter.segment_id" :class="{ current: hasAudio && activeChapter === index }">
            <div class="chapter-time"><button :disabled="!hasAudio || chapter.start_ms === null" :aria-label="chapter.start_ms === null ? '该章节没有时间戳' : `跳转至 ${clock(chapter.start_ms / 1000)}`" @click="hasAudio && chapter.start_ms !== null && emit('seek', chapter.start_ms); emit('locate', chapter.segment_id)">{{ chapter.start_ms === null ? '—' : clock(chapter.start_ms / 1000) }}</button><span class="timeline-dot"></span></div>
            <button class="chapter-card" :aria-label="hasAudio && chapter.start_ms !== null ? `播放章节：${chapter.title}` : `定位章节：${chapter.title}`" @click="hasAudio && chapter.start_ms !== null && emit('seek', chapter.start_ms); emit('locate', chapter.segment_id)"><strong>{{ chapter.title }}</strong><p>{{ chapter.summary }}</p><Icon :name="hasAudio && chapter.start_ms !== null ? 'Play' : 'ArrowRight'" :size="14" class="chapter-play" /></button>
          </li>
        </ol>
        <p v-else class="insight-empty" aria-label="暂无章节速览">—</p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.insights-panel{overflow:hidden;margin-bottom:22px}.insights-heading{padding:19px 23px;display:flex;align-items:center;justify-content:space-between;gap:16px}.insights-title{display:flex;align-items:center;gap:12px;min-width:0}.insights-mark{display:flex;align-items:center;justify-content:center;width:35px;height:38px;border-radius:9px;background:#eff4ea;color:var(--green);flex-shrink:0}.insights-title h2{font-size:15px;font-weight:600;margin:0 0 5px}.insights-title p{font-size:10px;color:#96a28c;margin:0}.insights-actions{display:flex;align-items:center;gap:18px;flex-shrink:0}.insights-toggle{display:flex;gap:6px;align-items:center;color:#82936e;font-size:11px;white-space:nowrap;padding:6px 0}.regenerate-insights{display:flex;align-items:center;gap:5px;font-size:10px}.insights-content{border-top:1px solid var(--border);padding:22px 24px 25px}.insights-notice{display:flex;align-items:center;gap:8px;color:#94a181;font-size:11px;line-height:1.8;margin:0 0 19px}.insight-section+.insight-section{margin-top:25px}.insight-section h3{font-size:12px;font-weight:600;margin:0 0 13px;color:#62754d}.keyword-list{display:flex;gap:8px;flex-wrap:wrap}.keyword-chip{font-size:12px;color:#827997;background:#f0eef8;padding:6px 10px;border-radius:5px;line-height:1.4;overflow-wrap:anywhere;max-width:100%}.summary-text{font-size:12px;line-height:1.95;white-space:pre-line;overflow-wrap:anywhere;color:#788668;margin:0}.summary-text.clamped{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden}.summary-toggle{display:flex;align-items:center;gap:4px;font-size:10px;margin-top:8px}.flipped{transform:rotate(180deg)}.insight-empty{font-size:13px;color:#bdc6b3;margin:0;line-height:1.8;min-height:22px}.chapter-section{padding-top:21px;border-top:1px solid #edf0e8}.chapter-heading{display:flex;align-items:center;justify-content:space-between;margin-bottom:13px}.chapter-heading h3{margin:0}.chapter-heading>span{font-size:10px;color:#a1ad96}.chapter-hint{font-size:10px;color:#a1ad96;margin:0 0 14px;line-height:1.8}.chapter-timeline{list-style:none;padding:0;margin:0}.chapter-timeline li{display:grid;grid-template-columns:70px minmax(0,1fr);gap:12px;position:relative;padding-bottom:9px}.chapter-timeline li:last-child{padding-bottom:0}.chapter-timeline li:before{content:'';position:absolute;border-left:1px dashed #d9e1cc;top:22px;bottom:-22px;left:66px;pointer-events:none}.chapter-timeline li:last-child:before{display:none}.chapter-time{display:flex;justify-content:space-between;gap:4px;align-items:center;height:42px;position:relative;color:#93a47e}.chapter-time button{font-size:10px;font-variant-numeric:tabular-nums;color:#809467;white-space:nowrap;min-width:41px;text-align:left}.timeline-dot{width:7px;height:7px;border-radius:50%;background:#a0b389;flex-shrink:0;z-index:1}.chapter-card{position:relative;text-align:left;border-radius:7px;background:#f5f7f0;padding:12px 28px 12px 15px;transition:background .15s;min-width:0;width:100%}.chapter-card strong{display:block;font-size:12px;font-weight:500;line-height:1.8;color:#6c7d56;overflow-wrap:anywhere}.chapter-card p{font-size:11px;line-height:1.85;color:#99a48b;margin:5px 0 0;overflow-wrap:anywhere}.chapter-play{position:absolute;right:11px;top:17px;color:#a3b38d}.chapter-card:disabled{opacity:1;cursor:default}.chapter-card:disabled .chapter-play{display:none}.chapter-card:hover:not(:disabled),.current .chapter-card{background:#edf3e4}.current .timeline-dot{background:#829e63;box-shadow:0 0 0 4px #eef4e5}.chapter-time button:disabled{opacity:.65;cursor:default}.chapter-time button:hover:not(:disabled){text-decoration:underline}
@media(max-width:760px){.insights-panel{margin-bottom:18px}.insights-heading{padding:16px}.insights-title h2{font-size:13px}.insights-title p{font-size:9px}.insights-mark{width:30px;height:34px}.insights-actions{gap:10px}.insights-toggle{font-size:10px}.regenerate-insights{font-size:9px}.insights-content{padding:18px 17px 20px}.summary-text{font-size:12px}.keyword-chip{font-size:11px}.chapter-timeline li{grid-template-columns:54px minmax(0,1fr);gap:8px}.chapter-timeline li:before{left:50px}.chapter-time button{min-width:37px;font-size:9px}.chapter-card{padding:10px 23px 10px 12px}.chapter-card strong{font-size:11px}.chapter-card p{font-size:10px}.chapter-play{right:8px;top:16px;width:11px}}
@media(max-width:420px){.insights-title p{display:none}.insights-heading{gap:9px}.insights-title{gap:8px}.regenerate-insights{max-width:58px}}
</style>
