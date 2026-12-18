<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { api, authDialog, toast, user } from '../lib/api'
import Icon from './Icon.vue'
const username = ref(''), password = ref(''), busy = ref(false), error = ref('')
const dialog = ref<HTMLDialogElement>()
watch(() => authDialog.open, async value => {
  await nextTick()
  error.value = ''; password.value = ''
  if (value) dialog.value?.showModal(); else dialog.value?.close()
})
async function submit() {
  busy.value = true; error.value = ''
  try {
    user.value = await api(`/auth/${authDialog.register ? 'register' : 'login'}`, { method: 'POST', body: JSON.stringify({ username: username.value, password: password.value }) })
    authDialog.open = false; toast(authDialog.register ? '注册成功，欢迎使用听序。' : '登录成功。')
  } catch (e) { error.value = (e as Error).message } finally { busy.value = false }
}
</script>
<template>
  <dialog ref="dialog" class="auth-modal" aria-labelledby="auth-title" @cancel="authDialog.open = false" @click="e => { if (e.target === dialog) authDialog.open = false }">
    <button class="icon-button modal-close" aria-label="关闭" @click="authDialog.open = false"><Icon name="X" /></button>
    <div class="brand-mark"><Icon name="AudioLines" :size="26" /></div>
    <h2 id="auth-title">{{ authDialog.register ? '从这一刻，开始记录' : '欢迎回到听序' }}</h2>
    <p class="muted">登录后，保存每一次值得留住的表达。</p>
    <form @submit.prevent="submit">
      <label for="username">用户名</label><input id="username" v-model="username" autocomplete="username" required minlength="3" maxlength="32" pattern="[A-Za-z0-9_\-\u4e00-\u9fff]+" placeholder="3–32 位中文、字母、数字或下划线" />
      <label for="password">密码</label><input id="password" v-model="password" :autocomplete="authDialog.register ? 'new-password' : 'current-password'" type="password" required minlength="8" maxlength="128" placeholder="至少 8 位密码" />
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <button class="button primary full" :disabled="busy"><Icon v-if="busy" name="LoaderCircle" class="spin" />{{ busy ? '请稍候…' : authDialog.register ? '创建账号' : '登录' }}</button>
    </form>
    <p class="auth-switch">{{ authDialog.register ? '已有账号？' : '第一次使用？' }}<button class="text-button" @click="authDialog.register = !authDialog.register; error = ''">{{ authDialog.register ? '去登录' : '创建账号' }}</button></p>
  </dialog>
</template>
