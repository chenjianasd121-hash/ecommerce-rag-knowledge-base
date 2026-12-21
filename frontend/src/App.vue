<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ApiError, explain, get, post, setCsrf } from './api'
import type { Actor, Role, Shop } from './api'
import DocumentPanel from './DocumentPanel.vue'
import QuestionPanel from './QuestionPanel.vue'

const actor = ref<Actor | null>(null)
const shops = ref<Shop[]>([])
const booting = ref(true)
const signingIn = ref(false)
const username = ref('')
const password = ref('')
const error = ref('')
const roles: Record<Role, string> = {
  buyer: '买家', merchant: '商家', shop_admin: '店铺管理员', platform_admin: '平台管理员'
}
const isAdmin = computed(() => actor.value?.role === 'shop_admin' || actor.value?.role === 'platform_admin')

async function applyActor(active: Actor) {
  setCsrf(active.csrf_token)
  shops.value = await get<Shop[]>('/shops')
  actor.value = active
}

onMounted(async () => {
  try {
    await applyActor(await get<Actor>('/me'))
  } catch (problem) {
    if (!(problem instanceof ApiError && problem.status === 401)) error.value = explain(problem)
  } finally {
    booting.value = false
  }
})

async function login() {
  signingIn.value = true
  error.value = ''
  try {
    await applyActor(await post<Actor>('/auth/login', { username: username.value, password: password.value }))
    password.value = ''
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    signingIn.value = false
  }
}

async function logout() {
  error.value = ''
  try {
    await post('/auth/logout')
    window.history.replaceState(null, '', '/')
    actor.value = null
    username.value = ''
    setCsrf('')
  } catch (problem) {
    error.value = explain(problem)
  }
}
</script>

<template>
  <header class="top">
    <div class="top-inner">
      <div class="brand"><span class="brand-icon" aria-hidden="true"></span>电商退换货知识库</div>
      <div v-if="actor" class="top-actions">
        <span class="mode" :class="{ real: actor.mode === 'real' }">
          {{ actor.mode === 'mock' ? '模拟模式' : '真实模型' }}
        </span>
        <span class="role">{{ roles[actor.role] }}</span>
        <button class="quiet" type="button" @click="logout">退出登录</button>
      </div>
    </div>
  </header>
  <main class="shell">
    <p v-if="booting" class="muted" role="status">正在检查登录状态…</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <template v-if="!booting">
      <form v-if="!actor" class="panel login" @submit.prevent="login">
        <h1>登录知识库</h1>
        <p class="muted">使用项目的本地演示账号登录。</p>
        <label for="username">账号</label>
        <input id="username" v-model="username" autocomplete="username" required>
        <label for="password">密码</label>
        <input id="password" v-model="password" type="password" autocomplete="current-password" required>
        <button class="primary" :disabled="signingIn">{{ signingIn ? '正在登录…' : '登录' }}</button>
        <div class="demo-accounts">
          <button type="button" class="quiet" @click="username = 'shop-admin.songxi'">填入松溪管理员</button>
          <button type="button" class="quiet" @click="username = 'buyer.demo'">填入买家账号</button>
          <button type="button" class="quiet" @click="username = 'merchant.songxi'">填入松溪商家</button>
          <button type="button" class="quiet" @click="username = 'merchant.wugang'">填入雾港商家</button>
          <button type="button" class="quiet" @click="username = 'platform-admin.demo'">填入平台管理员</button>
          <button type="button" class="quiet" @click="username = 'shop-admin.wugang'">填入雾港管理员</button>
        </div>
      </form>
      <DocumentPanel v-else-if="isAdmin" :actor="actor" :shops="shops" />
      <QuestionPanel v-else :actor="actor" :shops="shops" />
    </template>
  </main>
</template>
