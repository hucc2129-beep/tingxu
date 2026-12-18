<script setup lang="ts">
import { Eye, EyeOff, Sparkles } from 'lucide-vue-next'
import { AudioLines, Mic, Upload, ArrowRight, ArrowUpRight, Headphones, Clock3, Languages, FileAudio, FileText, ChevronDown, ChevronLeft, Check, X, Search, Download, Trash2, Play, Pause, Square, Plus, LogOut, Menu, ShieldCheck, Radio, MoreHorizontal, PencilLine, RotateCcw, LoaderCircle, CheckCircle2, CircleAlert, FolderOpen, Volume2, Waves, CircleHelp } from 'lucide-vue-next'
defineProps<{ name: string; size?: number }>()
const icons: Record<string, any> = { AudioLines, Mic, Upload, ArrowRight, ArrowUpRight, Headphones, Clock3, Languages, FileAudio, FileText, ChevronDown, ChevronLeft, Check, X, Search, Download, Trash2, Play, Pause, Square, Plus, LogOut, Menu, ShieldCheck, Radio, MoreHorizontal, PencilLine, RotateCcw, LoaderCircle, CheckCircle2, CircleAlert, FolderOpen, Volume2, Waves, CircleHelp }
Object.assign(icons, { Eye, EyeOff, Sparkles })
</script>
<template><component :is="icons[name] || icons.FileText" :size="size || 20" :stroke-width="1.7" aria-hidden="true" /></template>
