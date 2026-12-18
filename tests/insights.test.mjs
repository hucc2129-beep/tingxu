import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'

const speakers = {}
vm.runInNewContext(ts.transpileModule(readFileSync(new URL('../src/lib/speakers.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { exports: speakers })

function component(path, imports, storage = new Map()) {
  const { descriptor } = parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
  const script = compileScript(descriptor, { id: 'test-component', inlineTemplate: true,
    templateOptions: { compilerOptions: { hoistStatic: false } } })
  const code = ts.transpileModule(script.content, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  const exports = {}
  vm.runInNewContext(code, {
    exports, require: name => name === 'vue' ? Vue : name === '../lib/speakers' ? speakers : imports[name],
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
    window: { addEventListener() {}, removeEventListener() {}, confirm: () => true },
    setTimeout: () => 1, clearTimeout() {}, structuredClone, URL,
  })
  return exports.default
}

function mount(Component, props) {
  const element = tag => ({ tag, tagName: tag.toUpperCase(), props: {}, children: [], parent: null, value: '',
    addEventListener() {}, removeEventListener() {}, getRootNode: () => ({ activeElement: null }),
    setAttribute() {}, removeAttribute() {},
    get options() { return this.children.filter(child => child.tag === 'option') },
    ...(tag === 'audio' ? { readyState: 1, duration: 180, currentTime: 0, playbackRate: 1,
      play() { this.played = true; this.props.onPlay?.(); return Promise.resolve() }, pause() {} } : {}) })
  const renderer = Vue.createRenderer({
    createElement: element, createText: text => ({ text }), createComment: text => ({ comment: text }),
    insert(node, parent, anchor) {
      if (node.parent) { const i = node.parent.children.indexOf(node); if (i >= 0) node.parent.children.splice(i, 1) }
      node.parent = parent
      const i = anchor ? parent.children.indexOf(anchor) : -1
      parent.children.splice(i < 0 ? parent.children.length : i, 0, node)
    },
    remove(node) { const i = node.parent?.children.indexOf(node); if (i >= 0) node.parent.children.splice(i, 1) },
    setText(node, text) { node.text = text }, setElementText(node, text) { node.text = text; node.children = [] },
    parentNode: node => node.parent, nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1],
    patchProp: (node, key, _previous, value) => { node.props[key] = value },
  })
  const root = element('root'), app = renderer.createApp(Component, props)
  app.component('RouterLink', { render: () => Vue.h('a') })
  app.mount(root)
  function nodes(node = root) { return [node, ...(node.children || []).flatMap(child => nodes(child))] }
  return { root, app, nodes, text: () => nodes().map(n => n.text || '').join(' '),
    button: label => nodes().find(n => n.tag === 'button' && n.props['aria-label'] === label) }
}

const clock = seconds => `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${Math.floor(seconds % 60).toString().padStart(2, '0')}`
const Icon = { render: () => Vue.h('i') }
const overview = {
  status: 'succeeded', keywords: ['交互设计', '语音转写'], summary: '这是一段完整的课程设计讨论。'.repeat(20), error: null,
  chapters: [{ segment_id: 1, start_ms: 0, position: 0, title: '项目目标', summary: '介绍课堂转写需求。' },
    { segment_id: 2, start_ms: 60000, position: 1, title: '内容速览', summary: '讨论关键词、概要和章节。' }],
}
const defaults = { taskId: 'test', pending: false, hasAudio: true, currentTime: 0, canGenerate: true, dirty: false }
const overviewComponent = storage => component('../src/components/TranscriptInsights.vue', {
  './Icon.vue': { default: Icon }, '../lib/api': { clock },
}, storage)

test('keywords, overview expansion, real chapter anchors and playback highlight', async () => {
  const jumps = [], view = mount(overviewComponent(), { ...defaults, insights: overview, currentTime: 75, onSeek: ms => jumps.push(ms) })
  assert.match(view.text(), /交互设计/)
  assert.equal(view.nodes().filter(n => n.tag === 'li' && n.props.class === 'current').length, 1)
  view.button('跳转至 01:00').props.onClick()
  assert.deepEqual(jumps, [60000])
  const expand = view.nodes().find(n => n.tag === 'button' && n.props.class?.includes('summary-toggle'))
  expand.props.onClick()
  await Vue.nextTick()
  assert.equal(expand.props['aria-expanded'], true)
  assert.equal(view.nodes().find(n => n.tag === 'p' && n.props.class?.includes('summary-text')).props.class.includes('clamped'), false)
  view.app.unmount()
})

test('hide/show removes the body and remembers the choice after remount', async () => {
  const storage = new Map(), Component = overviewComponent(storage)
  const view = mount(Component, { ...defaults, insights: overview })
  const toggle = view.nodes().find(n => n.tag === 'button' && n.props.class === 'insights-toggle')
  toggle.props.onClick()
  await Vue.nextTick()
  assert.equal(view.nodes().some(n => n.tag === 'h3'), false)
  assert.equal(storage.get('tingxu:insights-visible'), 'false')
  view.app.unmount()
  const reopened = mount(Component, { ...defaults, insights: overview })
  assert.equal(reopened.nodes().some(n => n.tag === 'h3'), false)
  reopened.nodes().find(n => n.tag === 'button' && n.props.class === 'insights-toggle').props.onClick()
  await Vue.nextTick()
  assert.equal(reopened.nodes().filter(n => n.tag === 'h3').length, 3)
  reopened.app.unmount()
})

test('short conversations show all three empty sections without example content', () => {
  const view = mount(overviewComponent(), { ...defaults, insights: { status: 'empty', keywords: [], summary: '', chapters: [], error: null } })
  assert.equal(view.nodes().filter(n => n.props?.class === 'insight-empty').length, 3)
  assert.equal(view.nodes().some(n => n.tag === 'li'), false)
  assert.match(view.text(), /对话较短/)
  view.app.unmount()
})

test('a chapter without a timestamp cannot emit an audio jump', () => {
  const jumps = [], data = structuredClone(overview)
  data.chapters[1].start_ms = null
  const view = mount(overviewComponent(), { ...defaults, insights: data, onSeek: ms => jumps.push(ms) })
  const button = view.button('该章节没有时间戳')
  assert.equal(button.props.disabled, true)
  button.props.onClick()
  assert.deepEqual(jumps, [])
  view.app.unmount()
})

test('a chapter warning leaves keywords and overview visible', () => {
  const view = mount(overviewComponent(), { ...defaults, insights: {
    ...overview, chapters: [], error: '章节未能匹配转写段落，关键词和全文概要已保留。可更新速览重试。',
  } })
  assert.match(view.text(), /交互设计/)
  assert.match(view.text(), /这是一段完整的课程设计讨论/)
  assert.match(view.text(), /章节未能匹配/)
  assert.equal(view.nodes().filter(n => n.props?.class === 'insight-empty').length, 1)
  view.app.unmount()
})

for (const readyState of [0, 1]) test(`result chapter seeks and plays audio with initial readyState ${readyState}`, async () => {
  const task = { id: 'result-test', kind: 'file', status: 'succeeded', title: '课程讨论', language: 'zh', speakers: 'none',
    display_mode: 'original', duration: 180, created_at: 0, revision: 0, has_audio: true, has_timestamps: true,
    insights: overview, segments: [{ id: 1, position: 0, start_ms: 0, end_ms: 180000,
      original: '课程讨论原文', edited: null, translation_status: 'none', speaker: null }] }
  const api = { api: async path => path.endsWith('/audio-url') ? { url: '/test-audio.wav', expires_in: 3600 } : task,
    user: Vue.ref({ id: 'user' }), authReady: Vue.ref(true), capabilities: Vue.ref({ insights: true }),
    clock, date: () => '测试日期', toast() {}, dominantLanguage: () => 'zh', languageNames: { zh: '中文' }, statusNames: { succeeded: '已完成' } }
  const Component = component('../src/pages/Result.vue', {
    'vue-router': { useRoute: () => ({ params: { id: 'result-test' } }), onBeforeRouteLeave() {} },
    '../components/Icon.vue': { default: Icon }, '../components/TranscriptInsights.vue': { default: overviewComponent() },
    '../lib/autoGrow': { vAutoGrow: {} },
    '../lib/api': api,
  })
  const view = mount(Component, {})
  await new Promise(resolve => setImmediate(resolve)); await Vue.nextTick()
  const audio = view.nodes().find(n => n.tag === 'audio')
  assert.ok(audio)
  audio.readyState = readyState
  view.button('跳转至 01:00').props.onClick()
  await Vue.nextTick()
  if (!readyState) {
    assert.equal(audio.currentTime, 0)
    audio.readyState = 1
    audio.props.onLoadedmetadata()
  }
  assert.equal(audio.currentTime, 60)
  assert.equal(audio.played, true)
  view.app.unmount()
})

for (const [kind, status] of [['file', 'succeeded'], ['realtime', 'succeeded'], ['realtime', 'recording'], ['realtime', 'interrupted']]) {
  test(`${kind} ${status} overview follows the correct placement and visibility rules`, async () => {
    const task = { id: 'placement-test', kind, status, title: '课堂记录', language: 'zh', speakers: 'none',
      display_mode: 'original', duration: 180, created_at: 0, revision: 0, has_audio: false, has_timestamps: false,
      insights: overview, segments: [0, 1].map(position => ({ id: position + 1, position, start_ms: null, end_ms: null,
        original: position ? '最后确认的句子' : '讨论项目安排', edited: null, translation_status: 'none', speaker: null })) }
    const Component = component('../src/pages/Result.vue', {
      'vue-router': { useRoute: () => ({ params: { id: task.id } }), onBeforeRouteLeave() {} },
      '../components/Icon.vue': { default: Icon }, '../components/TranscriptInsights.vue': { default: overviewComponent() },
      '../lib/autoGrow': { vAutoGrow: {} },
      '../lib/api': { api: async () => task, user: Vue.ref({ id: 'user' }), authReady: Vue.ref(true),
        capabilities: Vue.ref({ insights: true }), clock, date: () => '测试日期', toast() {},
        dominantLanguage: () => 'zh', languageNames: { zh: '中文' }, statusNames: { [status]: status } },
    })
    const view = mount(Component, {})
    await new Promise(resolve => setImmediate(resolve)); await Vue.nextTick()
    const nodes = view.nodes(), panels = nodes.filter(node => node.props?.class?.includes('insights-panel'))
    assert.equal(panels.length, status === 'succeeded' ? 1 : 0)
    if (status === 'succeeded') {
      const last = nodes.filter(node => node.tag === 'article').at(-1)
      assert.ok(last)
      assert.equal(nodes.indexOf(panels[0]) > nodes.indexOf(last), kind === 'realtime')
      if (kind === 'realtime') {
        assert.ok(panels[0].parent.props.class.includes('transcript-panel'))
        assert.ok(nodes.indexOf(panels[0]) < nodes.findIndex(node => node.props?.class === 'transcript-bottom'))
        assert.equal(view.nodes().find(node => node.props?.class === 'chapter-card').props.disabled, undefined)
        assert.equal(view.nodes().find(node => node.tag === 'audio'), undefined)
        const toggle = nodes.find(node => node.props?.class === 'insights-toggle')
        toggle.props.onClick(); await Vue.nextTick()
        assert.equal(view.nodes().some(node => node.props?.class?.includes('summary-text')), false)
        toggle.props.onClick(); await Vue.nextTick()
        assert.equal(view.nodes().some(node => node.props?.class?.includes('summary-text')), true)
      }
    }
    view.app.unmount()
  })
}
