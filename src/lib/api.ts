import { reactive, ref } from 'vue'

export type Language = 'zh' | 'en' | 'mixed'
export type Mode = 'original' | 'translation' | 'bilingual'
export type RealtimeSpeakers = 'auto' | 'one' | 'manual'
export interface Segment {
  id: number; position: number; start_ms: number | null; end_ms: number | null;
  speaker: string | null; original: string; edited: string | null;
  language: string; translation_zh: string | null; translation_en: string | null;
  translation_status: string; translation_error: string | null;
  speaker_status?: 'none' | 'pending' | 'identified' | 'uncertain' | 'failed';
  speaker_confidence?: number | null; speaker_note?: string | null;
}
export interface Task {
  id: string; title: string; kind: 'file' | 'realtime'; status: string; language: Language;
  display_mode: Mode; speakers: string; duration: number; created_at: number;
  finished_at: number | null; error: string | null; has_audio: boolean; has_timestamps: boolean;
  segments: Segment[]; revision: number;
  speaker_count?: number | null;
  restore_audio?: boolean;
  insights?: TranscriptInsights | null;
}
export interface TranscriptInsights {
  status: 'not_generated' | 'pending' | 'processing' | 'succeeded' | 'empty' | 'failed' | 'unavailable';
  keywords: string[]; summary: string; error: string | null;
  chapters: { segment_id: number; title: string; summary: string; start_ms: number | null; position: number }[];
}
export interface Capabilities {
  upload: boolean; realtime: boolean; translation: boolean; diarization: boolean; audio_restore?: boolean;
  timestamps: boolean; model_name: string; max_file_mb: number; max_duration_minutes: number;
  realtime_max_minutes: number; demo: boolean;
  insights?: boolean; insights_min_seconds?: number;
  realtime_diarization?: boolean; realtime_manual_speakers?: boolean;
  realtime_diarization_source?: string;
}
export const user = ref<{ id: string; username: string } | null>(null)
export const authReady = ref(false)
export const capabilities = ref<Capabilities | null>(null)
export const authDialog = reactive({ open: false, register: false })
export const notice = reactive({ text: '', error: false })
let noticeTimer: ReturnType<typeof setTimeout>
export function toast(text: string, error = false) {
  notice.text = text; notice.error = error
  clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { notice.text = '' }, 5500)
}
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    credentials: 'same-origin', ...options,
    headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers },
  })
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    if (response.status === 401) { user.value = null; authDialog.open = true }
    throw new Error(typeof data.detail === 'string' ? data.detail : `请求未完成（${response.status}），请稍后重试。`)
  }
  if (response.status === 204) return undefined as T
  return response.json()
}
export async function initialize() {
  await Promise.allSettled([
    api<Capabilities>('/capabilities').then(value => { capabilities.value = value }),
    fetch('/api/auth/me', { signal: AbortSignal.timeout(10000) }).then(async response => { const data = await response.json(); if (response.ok) user.value = data }),
  ])
  authReady.value = true
}
export function requireAuth() { if (user.value) return true; authDialog.open = true; return false }
export const languageNames: Record<string, string> = { zh: '中文', en: '英文', mixed: '中英混合' }
export function dominantLanguage(text: string) { return (text.match(/[\u4e00-\u9fff]/g)?.length || 0) >= (text.match(/[a-zA-Z]+/g)?.length || 0) ? 'zh' : 'en' }
export const statusNames: Record<string, string> = { queued: '排队中', submitting: '提交中', processing: '转写中', succeeded: '已完成', failed: '未完成', recording: '录音中', interrupted: '已中断', deleting: '删除中' }
export function clock(seconds: number) { return `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${Math.floor(seconds % 60).toString().padStart(2, '0')}` }
export function date(value: number) { return new Date(value * 1000).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) }
