<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { explain, get, post } from './api'
import type { Actor, Shop, Version } from './api'

const props = defineProps<{ actor: Actor; shops: Shop[] }>()
const shopAdmin = props.actor.role === 'shop_admin'
const scope = computed(() => shopAdmin ? (props.shops[0]?.name ?? '') + '店资料' : '平台资料')
const versions = ref<Version[]>([])
const uploadForm = ref<HTMLFormElement>()
const fileInput = ref<HTMLInputElement>()
const title = ref('')
const visibility = ref(shopAdmin ? 'shop_public' : 'platform_public')
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const info = ref('')
let timer: number | undefined
let disposed = false
const status = { queued: '等待索引', running: '索引中', ready: '索引就绪', failed: '索引失败' }
const permissions: Record<string, string> = {
  shop_public: '店铺公开', shop_internal: '店铺内部', platform_public: '平台公开', platform_merchant: '平台商家手册'
}

async function refresh() {
  window.clearTimeout(timer)
  try {
    versions.value = await get<Version[]>('/admin/documents')
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    loading.value = false
    if (!disposed && versions.value.some(version => ['queued', 'running'].includes(version.index_status))) {
      timer = window.setTimeout(refresh, 900)
    }
  }
}

onMounted(refresh)
onUnmounted(() => {
  disposed = true
  window.clearTimeout(timer)
})

async function upload() {
  if (!uploadForm.value || !fileInput.value?.files?.length) return
  busy.value = true
  error.value = ''
  info.value = ''
  try {
    const data = new FormData(uploadForm.value)
    if (props.actor.shop_id) data.append('shop_id', props.actor.shop_id)
    await post('/admin/documents', data)
    info.value = '资料已上传。'
    title.value = ''
    fileInput.value.value = ''
    await refresh()
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    busy.value = false
  }
}

async function publish(version: Version) {
  if (!window.confirm('发布《' + version.title + '》v' + version.version + '？')) return
  busy.value = true
  error.value = ''
  info.value = ''
  try {
    await post('/admin/versions/' + version.version_id + '/publish')
    info.value = 'v' + version.version + ' 已发布。'
    await refresh()
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="page-heading">
    <div>
      <h1>资料库</h1>
      <p class="muted">{{ scope }}</p>
    </div>
    <button type="button" class="secondary" @click="refresh">刷新状态</button>
  </div>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>
  <p v-if="info" class="notice" role="status">{{ info }}</p>
  <div class="admin-grid">
    <section class="panel">
      <h2>文档版本</h2>
      <p v-if="loading" class="empty">正在加载文档…</p>
      <p v-else-if="versions.length === 0" class="empty">当前范围暂无文档。上传资料后，这里会显示索引进度。</p>
      <article v-for="version in versions" v-else :key="version.version_id" class="doc-row">
        <div>
          <h3>{{ version.title }}</h3>
          <p class="muted">{{ permissions[version.visibility] }} · v{{ version.version }} · {{ version.chunk_count }} 个分段</p>
          <span class="doc-status" :class="version.index_status">{{ status[version.index_status] }}</span>
          <p v-if="version.index_error" class="muted">{{ version.index_error }}</p>
        </div>
        <span v-if="version.active_version_id === version.version_id" class="published">已生效</span>
        <button v-else type="button" class="secondary" :disabled="busy || version.index_status !== 'ready'" @click="publish(version)">
          发布 v{{ version.version }}
        </button>
      </article>
    </section>
    <form ref="uploadForm" class="panel upload" @submit.prevent="upload">
      <h2>上传资料</h2>
      <label for="doc-title">文档标题</label>
      <input id="doc-title" name="title" v-model.trim="title" maxlength="100" required>
      <label for="visibility">可见范围</label>
      <select id="visibility" name="visibility" v-model="visibility">
        <template v-if="shopAdmin">
          <option value="shop_public">店铺公开</option>
          <option value="shop_internal">店铺内部</option>
        </template>
        <template v-else>
          <option value="platform_public">平台公开</option>
          <option value="platform_merchant">平台商家手册</option>
        </template>
      </select>
      <label for="doc-file">源文件</label>
      <input id="doc-file" ref="fileInput" name="file" type="file" accept=".txt,.md" required>
      <p class="muted hint">UTF-8 的 TXT 或 Markdown，最大 1 MB。</p>
      <button class="primary" :disabled="busy">{{ busy ? '处理中…' : '上传并索引' }}</button>
    </form>
  </div>
</template>
