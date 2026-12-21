<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ApiError, adminDownload, explain, feedbackReasons, get, modeLabel, post } from './api'
import type { Actor, AuditEvent, FeedbackGroup, Shop, Version } from './api'

const props = defineProps<{ actor: Actor; shops: Shop[] }>()
const shopAdmin = props.actor.role === 'shop_admin'
const scope = computed(() => shopAdmin ? (props.shops[0]?.name ?? '') + '店资料' : '平台资料')
const tabs = ['资料库', '审计', '反馈'] as const
type Tab = typeof tabs[number]
const tab = ref<Tab>('资料库')
const versions = ref<Version[]>([])
const audit = ref<AuditEvent[]>([])
const feedback = ref<FeedbackGroup[]>([])
const uploadForm = ref<HTMLFormElement>()
const fileInput = ref<HTMLInputElement>()
const uploadTarget = ref<Version | null>(null)
const title = ref('')
const visibility = ref(shopAdmin ? 'shop_public' : 'platform_public')
const busy = ref(false)
const loading = ref(true)
const error = ref('')
const info = ref('')
const preview = ref<{
  id: string; title: string; version: number;
  chunks: { section: string; body: string; source_page: number | null; line_start: number }[];
  source_text: string | null;
} | null>(null)
let timer: number | undefined
let disposed = false

const status = { queued: '等待索引', running: '索引中', ready: '索引就绪', failed: '索引失败' }
const permissions: Record<string, string> = {
  shop_public: '店铺公开', shop_internal: '店铺内部', platform_public: '平台公开', platform_merchant: '平台商家手册'
}
const actions: Record<string, string> = {
  upload: '上传', index_ready: '索引就绪', index_failed: '索引失败',
  retry: '重新索引', publish: '发布', rollback: '回滚', unpublish: '下架'
}

const documents = computed(() => {
  const groups = new Map<string, Version[]>()
  for (const version of versions.value) {
    const group = groups.get(version.document_id) ?? []
    group.push(version)
    groups.set(version.document_id, group)
  }
  return [...groups.values()].map(rows => ({
    document: rows[0]!,
    active: rows.find(row => row.active_version_id === row.version_id)?.version,
    rows
  }))
})
const feedbackTotal = computed(() => feedback.value.reduce((sum, group) => sum + group.count, 0))

function formatDate(date: string) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(date))
}

async function refresh() {
  const requestedTab = tab.value
  window.clearTimeout(timer)
  try {
    if (requestedTab === '资料库') versions.value = await get<Version[]>('/admin/documents')
    else if (requestedTab === '审计') audit.value = await get<AuditEvent[]>('/admin/audit')
    else feedback.value = await get<FeedbackGroup[]>('/admin/feedback-summary')
  } catch (problem) {
    if (requestedTab === tab.value) error.value = explain(problem)
  } finally {
    if (requestedTab === tab.value) loading.value = false
    if (!disposed && requestedTab === tab.value && requestedTab === '资料库' &&
        versions.value.some(version => ['queued', 'running'].includes(version.index_status))) {
      timer = window.setTimeout(refresh, 900)
    }
  }
}

async function selectTab(next: Tab) {
  tab.value = next
  loading.value = true
  error.value = ''
  info.value = ''
  await refresh()
}

onMounted(refresh)
onUnmounted(() => {
  disposed = true
  window.clearTimeout(timer)
})

function selectUpload(version: Version | null) {
  uploadTarget.value = version
  info.value = ''
  error.value = ''
  if (fileInput.value) {
    fileInput.value.value = ''
    fileInput.value.focus()
  }
}

async function upload() {
  if (!uploadForm.value || !fileInput.value?.files?.length) return
  busy.value = true
  error.value = ''
  info.value = ''
  try {
    const data = new FormData(uploadForm.value)
    const target = uploadTarget.value
    if (!target && props.actor.shop_id) data.append('shop_id', props.actor.shop_id)
    await post(target ? '/admin/documents/' + target.document_id + '/versions' : '/admin/documents', data)
    info.value = target ? '新版本已加入索引队列。' : '资料已上传。'
    title.value = ''
    fileInput.value.value = ''
    await refresh()
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    busy.value = false
  }
}

async function versionAction(version: Version, action: 'publish' | 'unpublish' | 'retry') {
  const label = action === 'publish' ? '生效' : actions[action]
  if (action !== 'retry' && !window.confirm('将《' + version.title + '》v' + version.version + '设为' + label + '？')) return
  busy.value = true
  error.value = ''
  info.value = ''
  try {
    await post('/admin/versions/' + version.version_id + '/' + action)
    info.value = action === 'retry' ? '已加入重试队列。' : 'v' + version.version + ' 已' + (action === 'publish' ? '生效。' : '下架。')
    await refresh()
  } catch (problem) {
    error.value = explain(problem)
  } finally {
    busy.value = false
  }
}

async function openPreview(version: Version) {
  error.value = ''
  try {
    const data = await get<Omit<NonNullable<typeof preview.value>, 'id'>>('/admin/versions/' + version.version_id + '/preview')
    preview.value = { ...data, id: version.version_id }
  } catch (problem) {
    error.value = explain(problem)
  }
}
</script>

<template>
  <div class="page-heading">
    <div><h1>知识库管理</h1><p class="muted">{{ scope }}</p></div>
    <button type="button" class="secondary" :disabled="busy" @click="refresh">刷新状态</button>
  </div>
  <nav class="workspace-nav" aria-label="管理功能">
    <button v-for="item in tabs" :key="item" type="button" :aria-pressed="tab === item" :disabled="busy" @click="selectTab(item)">{{ item }}</button>
  </nav>
  <p v-if="error" class="notice error" role="alert">{{ error }}</p>
  <p v-if="info" class="notice" role="status">{{ info }}</p>

  <template v-if="tab === '资料库'">
    <div class="admin-grid">
      <section class="panel">
        <h2>文档版本</h2>
        <p v-if="loading" class="empty">正在加载文档…</p>
        <p v-else-if="documents.length === 0" class="empty">当前范围暂无文档。上传资料后，这里会显示索引进度。</p>
        <article v-for="group in documents" v-else :key="group.document.document_id" class="document">
          <div class="document-heading">
            <div>
              <h3>{{ group.document.title }}</h3>
              <p class="muted">{{ permissions[group.document.visibility] }} · {{ group.active ? '生效版本 v' + group.active : '当前无生效版本' }}</p>
            </div>
            <button type="button" class="secondary" :disabled="busy" @click="selectUpload(group.document)">上传新版本</button>
          </div>
          <div v-for="version in group.rows" :key="version.version_id" class="version-row" :aria-label="'版本 v' + version.version">
            <div>
              <strong>v{{ version.version }}</strong>
              <span class="doc-status" :class="version.index_status">
                {{ status[version.index_status] }} · {{ version.chunk_count }} 个分段
              </span>
              <span v-if="version.active_version_id === version.version_id" class="published">已生效</span>
              <span v-else class="muted version-label">{{ version.was_published ? '已退出生效' : '草稿' }}</span>
              <p v-if="version.index_error" class="version-error">{{ explain(new ApiError(version.index_error)) }}</p>
            </div>
            <div class="version-actions">
              <button type="button" class="quiet" @click="openPreview(version)">预览 v{{ version.version }}</button>
              <button v-if="version.index_status === 'failed'" type="button" class="secondary" :disabled="busy" @click="versionAction(version, 'retry')">重试 v{{ version.version }}</button>
              <button v-if="version.active_version_id === version.version_id" type="button" class="secondary" :disabled="busy" @click="versionAction(version, 'unpublish')">下架 v{{ version.version }}</button>
              <button v-else type="button" class="secondary" :disabled="busy || version.index_status !== 'ready'" @click="versionAction(version, 'publish')">{{ version.was_published ? '切换至 v' : '发布 v' }}{{ version.version }}</button>
            </div>
          </div>
        </article>
      </section>
      <form ref="uploadForm" class="panel upload" @submit.prevent="upload">
        <h2>{{ uploadTarget ? '上传新版本' : '上传资料' }}</h2>
        <template v-if="uploadTarget">
          <p class="muted hint">{{ uploadTarget.title }}</p>
          <button type="button" class="quiet" :disabled="busy" @click="selectUpload(null)">改为上传新文档</button>
        </template>
        <template v-else>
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
        </template>
        <label for="doc-file">源文件</label>
        <input id="doc-file" ref="fileInput" name="file" type="file" accept=".txt,.md,.pdf" required>
        <p class="muted hint">UTF-8 TXT、Markdown 或可提取文字的 PDF，最大 1 MB。</p>
        <button class="primary" :disabled="busy">{{ busy ? '处理中…' : '上传并索引' }}</button>
      </form>
    </div>
    <section v-if="preview" class="panel admin-preview" aria-label="版本原文预览">
      <div class="document-heading">
        <h2>{{ preview.title }} · v{{ preview.version }}</h2>
        <button type="button" class="quiet" @click="preview = null">关闭预览</button>
      </div>
      <a :href="adminDownload(preview.id)">下载版本源文件</a>
      <div v-for="(chunk, index) in preview.chunks" :key="index" class="preview">
        <p class="muted">{{ chunk.section }} · {{ chunk.source_page ? '第 ' + chunk.source_page + ' 页' : '第 ' + chunk.line_start + ' 行起' }}</p>
        <blockquote>{{ chunk.body }}</blockquote>
      </div>
      <blockquote v-if="preview.source_text">{{ preview.source_text }}</blockquote>
      <p v-if="!preview.chunks.length && !preview.source_text" class="muted">当前版本还没有可预览的分段。</p>
    </section>
  </template>

  <section v-else-if="tab === '审计'" class="panel">
    <h2>最近 100 条操作</h2>
    <p v-if="loading" class="empty">正在加载审计记录…</p>
    <p v-else-if="!audit.length" class="empty">当前范围暂无审计记录。</p>
    <div v-else class="table-scroll">
      <table aria-label="审计记录">
        <thead><tr><th>时间</th><th>操作者</th><th>文档</th><th>动作</th><th>版本</th></tr></thead>
        <tbody><tr v-for="entry in audit" :key="entry.id">
          <td>{{ formatDate(entry.created_at) }}</td><td>{{ entry.actor }}</td><td>{{ entry.title }}</td>
          <td>{{ actions[entry.action] ?? entry.action }}</td>
          <td>{{ entry.from_version ? 'v' + entry.from_version + ' → ' : '' }}{{ entry.to_version ? 'v' + entry.to_version : '—' }}</td>
        </tr></tbody>
      </table>
    </div>
  </section>

  <section v-else class="panel">
    <h2>问答反馈</h2>
    <p v-if="loading" class="empty">正在加载反馈汇总…</p>
    <p v-else-if="!feedback.length" class="empty">当前范围暂无问答反馈。</p>
    <template v-else>
      <p class="muted hint">当前范围共 {{ feedbackTotal }} 条评价</p>
      <div class="table-scroll">
        <table aria-label="反馈汇总">
          <thead><tr><th>运行模式</th><th>评价</th><th>原因</th><th>数量</th></tr></thead>
          <tbody><tr v-for="group in feedback" :key="group.mode + group.rating + group.reason">
            <td>{{ modeLabel(group.mode) }}</td><td>{{ group.rating === 'helpful' ? '有帮助' : '需改进' }}</td>
            <td>{{ group.reason ? feedbackReasons[group.reason] : '—' }}</td><td>{{ group.count }}</td>
          </tr></tbody>
        </table>
      </div>
    </template>
  </section>
</template>
