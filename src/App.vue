<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from './components/Icon.vue'
import AuthModal from './components/AuthModal.vue'
import { api, authDialog, initialize, notice, toast, user } from './lib/api'
const route = useRoute(), router = useRouter(), menu = ref(false), userMenuRef = ref<HTMLElement>()
function closeMenuOnOutside(event: MouseEvent) {
  if (menu.value && userMenuRef.value && !userMenuRef.value.contains(event.target as Node)) menu.value = false
}
function closeMenuOnEscape(event: KeyboardEvent) {
  if (menu.value && event.key === 'Escape') menu.value = false
}
watch(() => route.fullPath, () => { menu.value = false })
onMounted(() => {
  initialize()
  document.addEventListener('click', closeMenuOnOutside)
  document.addEventListener('keydown', closeMenuOnEscape)
})
onUnmounted(() => {
  document.removeEventListener('click', closeMenuOnOutside)
  document.removeEventListener('keydown', closeMenuOnEscape)
})
async function logout() { try { await api('/auth/logout', { method: 'POST' }); user.value = null; menu.value = false; router.push('/'); toast('已退出登录。') } catch (e) { toast((e as Error).message, true) } }
</script>
<template>
  <a class="skip-link" href="#main">跳到主要内容</a>
  <header class="site-header">
    <div class="header-inner">
      <RouterLink to="/" class="brand" aria-label="听序首页"><span class="brand-mark"><Icon name="AudioLines" :size="25" /></span><span>听序<span class="brand-en">TINGXU</span></span></RouterLink>
      <nav aria-label="主导航"><RouterLink to="/" :class="{ active: $route.path === '/' }">工作台</RouterLink><RouterLink to="/history" :class="{ active: $route.path === '/history' }">历史记录</RouterLink></nav>
      <div class="header-right"><span class="header-caption">每一句，都值得被记录</span>
        <div v-if="user" ref="userMenuRef" class="user-menu"><button class="user-button" :aria-expanded="menu" @click="menu = !menu"><span class="avatar">{{ user.username.slice(0, 1).toUpperCase() }}</span><span>{{ user.username }}</span><Icon name="ChevronDown" :size="14" /></button><div v-if="menu" class="user-dropdown"><button @click="logout"><Icon name="LogOut" :size="16" />退出登录</button></div></div>
        <button v-else class="button login-button" @click="authDialog.register = false; authDialog.open = true">登录 / 注册<Icon name="ArrowUpRight" :size="16" /></button>
      </div>
    </div>
  </header>
  <main id="main"><RouterView /></main>
  <footer class="site-footer"><RouterLink to="/" class="footer-brand"><Icon name="AudioLines" :size="18" />听序<span>让每一句话，都有迹可循。</span></RouterLink><span>为学习、交流与灵感而记录<span class="footer-dot">·</span>© {{ new Date().getFullYear() }} 听序</span></footer>
  <AuthModal />
  <Transition name="toast"><div v-if="notice.text" class="toast-message" :class="{ error: notice.error }" role="status"><Icon :name="notice.error ? 'CircleAlert' : 'CheckCircle2'" :size="19" />{{ notice.text }}<button class="icon-button" aria-label="关闭提示" @click="notice.text = ''"><Icon name="X" :size="16" /></button></div></Transition>
</template>
