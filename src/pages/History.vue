<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import Icon from '../components/Icon.vue'
import { api, authDialog, authReady, clock, date, languageNames, statusNames, toast, user, type Task } from '../lib/api'
const items = ref<Task[]>([]), total = ref(0), page = ref(1), search = ref(''), status = ref(''), loading = ref(false), error = ref('')
const stats = ref({ total: 0, seconds: 0, completed: 0 })
const confirmTarget = ref<Task | null>(null), confirmDialog = ref<HTMLDialogElement>()
let timer: ReturnType<typeof setTimeout>, debounce: ReturnType<typeof setTimeout>, stopped = false, requestVersion = 0
const pages = computed(() => Math.ceil(total.value / 12))
function hasActiveTasks() {
  return items.value.some(item => ['queued', 'submitting', 'processing', 'recording', 'deleting'].includes(item.status))
}
function schedulePoll() {
  clearTimeout(timer)
  if (stopped || !user.value || !hasActiveTasks()) return
  if (typeof document !== 'undefined' && document.hidden) return
  timer = setTimeout(() => load(true), 4000)
}
async function load(quiet = false) {
  clearTimeout(timer)
  if (!user.value) return
  const version = ++requestVersion
  if (!quiet) loading.value = true
  try {
    const data = await api<{ items: Task[]; total: number; stats: typeof stats.value }>(`/tasks?page=${page.value}&search=${encodeURIComponent(search.value)}&status=${status.value}`)
    if (stopped || version !== requestVersion) return
    items.value = data.items; total.value = data.total; stats.value = data.stats; error.value = ''
    schedulePoll()
  } catch (e) { error.value = (e as Error).message } finally { if (version === requestVersion) loading.value = false }
}
function onVisibilityChange() {
  if (typeof document === 'undefined') return
  if (document.hidden) clearTimeout(timer)
  else if (hasActiveTasks()) void load(true)
}
watch([page, status, user], () => load())
watch(search, () => { clearTimeout(debounce); debounce = setTimeout(() => { page.value = 1; load() }, 300) })
onMounted(() => {
  load()
  document.addEventListener('visibilitychange', onVisibilityChange)
})
onUnmounted(() => {
  stopped = true; clearTimeout(timer); clearTimeout(debounce)
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
async function askRemove(task: Task) {
  confirmTarget.value = task
  await nextTick()
  confirmDialog.value?.showModal()
}
function closeConfirm() {
  confirmDialog.value?.close()
  confirmTarget.value = null
}
async function confirmRemove() {
  const task = confirmTarget.value
  closeConfirm()
  if (!task) return
  try { await api(`/tasks/${task.id}`, { method: 'DELETE' }); toast('已提交删除，正在清理音频。'); await load() } catch (e) { toast((e as Error).message, true) }
}
</script>
<template>
  <div class="page-width history-page">
    <div class="page-heading"><div><div class="eyebrow">你的声音档案</div><h1>每次表达，都有迹可循。</h1><p class="muted">在这里回顾、整理和继续你的记录。</p></div><RouterLink to="/" class="button primary"><Icon name="Plus" :size="18" />新建转写</RouterLink></div>
    <div v-if="!user && authReady" class="empty-state panel"><span class="empty-icon"><Icon name="FolderOpen" :size="36" /></span><h2>登录，找回你的声音记录</h2><p>转写文字、校对内容与录音，都在这里妥善保存。</p><button class="button primary" @click="authDialog.open = true">登录 / 注册<Icon name="ArrowRight" :size="16" /></button></div>
    <template v-else>
      <div class="stats-grid"><div><Icon name="FileText" :size="23" /><span>全部记录<strong>{{ stats.total }}<small>份</small></strong></span></div><div><Icon name="Clock3" :size="23" /><span>累计音频<strong>{{ Math.round(stats.seconds / 60) }}<small>分钟</small></strong></span></div><div><Icon name="CheckCircle2" :size="23" /><span>已完成转写<strong>{{ stats.completed || 0 }}<small>份</small></strong></span></div></div>
      <section class="history-list panel"><div class="list-toolbar"><div class="filter-tabs"><button v-for="filter in [['', '全部记录'], ['active', '进行中'], ['succeeded', '已完成'], ['failed', '未完成']]" :key="filter[0]" :class="{ selected: status === filter[0] }" @click="status = filter[0]; page = 1">{{ filter[1] }}</button></div><div class="search-box"><Icon name="Search" :size="17" /><input v-model="search" aria-label="搜索记录" placeholder="搜索记录名称…" /></div></div>
        <p v-if="error" class="form-error" role="alert">{{ error }}<button class="text-button" @click="load()">重新加载</button></p>
        <div v-if="loading && !items.length" class="empty-state"><Icon name="LoaderCircle" class="spin" />正在查找你的记录…</div>
        <div v-else-if="!items.length" class="empty-state"><span class="empty-icon"><Icon :name="search || status ? 'Search' : 'FolderOpen'" :size="34" /></span><h2>{{ search || status ? '没有找到匹配的记录' : '第一份记录，从这里开始' }}</h2><p>{{ search || status ? '试试其他关键词，或查看全部记录。' : '上传一段录音，或打开麦克风，留住重要的表达。' }}</p><RouterLink v-if="!search && !status" to="/" class="button primary">开始转写<Icon name="ArrowRight" :size="16" /></RouterLink></div>
        <div v-else class="record-table"><div class="table-head"><span>记录名称</span><span>时长</span><span>创建时间</span><span>状态</span><span></span></div><div v-for="task in items" :key="task.id" class="record-row"><RouterLink :to="`/tasks/${task.id}`" class="record-name"><span class="record-icon" :class="{ lilac: task.kind === 'file' }"><Icon :name="task.kind === 'file' ? 'FileAudio' : 'Mic'" :size="22" /></span><span><strong>{{ task.title }}</strong><small>{{ task.kind === 'file' ? '上传音频' : '实时转写' }}<i>·</i>{{ languageNames[task.language] }}<i>·</i>{{ task.display_mode === 'original' ? '原文' : task.display_mode === 'bilingual' ? '中英双语' : '译文' }}</small></span></RouterLink><span class="record-duration">{{ clock(task.duration) }}</span><span class="record-date">{{ date(task.created_at) }}</span><span class="status-badge" :class="task.status"><i></i>{{ statusNames[task.status] }}</span><button class="icon-button delete-button" :disabled="['submitting', 'processing', 'recording', 'deleting'].includes(task.status)" :aria-label="`删除${task.title}`" @click="askRemove(task)"><Icon name="Trash2" :size="17" /></button></div></div>
        <div v-if="total" class="pagination"><span>共 {{ total }} 份记录</span><div><button class="button small" :disabled="page <= 1" @click="page--">上一页</button><span>{{ page }} / {{ pages }}</span><button class="button small" :disabled="page >= pages" @click="page++">下一页</button></div></div>
      </section>
    </template>
    <dialog ref="confirmDialog" class="confirm-modal" aria-labelledby="delete-confirm-title" @cancel="confirmTarget = null" @click="e => { if (e.target === confirmDialog) closeConfirm() }">
      <h2 id="delete-confirm-title">确定删除这份记录吗？</h2>
      <p class="muted">“{{ confirmTarget?.title }}”的转写文字和原始音频将一并删除，无法恢复。</p>
      <div class="confirm-actions"><button class="button" type="button" @click="closeConfirm">取消</button><button class="button danger" type="button" @click="confirmRemove">确认删除</button></div>
    </dialog>
  </div>
</template>
<style scoped>
.confirm-modal{width:min(400px,calc(100vw - 32px));border:1px solid var(--border);border-radius:14px;padding:24px;background:#fff;box-shadow:0 18px 46px #182b1e22;color:var(--ink)}
.confirm-modal::backdrop{background:#182b1e44;backdrop-filter:blur(3px)}
.confirm-modal h2{font-size:17px;margin:0 0 10px}
.confirm-modal p{font-size:13px;line-height:1.8;margin:0 0 20px;overflow-wrap:anywhere}
.confirm-actions{display:flex;justify-content:flex-end;gap:10px}
.confirm-actions .danger{color:#b04c3c;border-color:#eacbbf;background:#fff5f2}
.confirm-actions .danger:hover{background:#fceae5}
</style>
