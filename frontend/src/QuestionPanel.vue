<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ask, citationDownload, citationUrl, explain, feedbackReasons, get, modeLabel, post } from './api'
import type { Actor, Citation, Feedback, FeedbackReason, HistoryItem, HistoryResponse, Mode, Preview, Rating, Shop } from './api'

const props = defineProps<{ actor: Actor; shops: Shop[] }>()
const shop = ref(props.actor.shop_id ?? props.shops[0]?.id ?? '')
const conversation = ref('')
const question = ref('')
const busy = ref(false)
const phase = ref('')
const opening = ref(false)
const history = ref<HistoryItem[]>([])
const historyLoading = ref(true)
const historyError = ref('')
const openError = ref('')
const heading = computed(() => props.actor.role === 'merchant' ? '商家知识问答' : '售后知识问答')
const prompt = computed(() => props.actor.role === 'merchant' ? '退回验收要登记哪些凭证？' : '从哪里申请退货？')

interface Turn {
  question: string
  body: string
  answerId: string
  status: string
  mode: Mode
  citations: Citation[]
  error: string
  previews: Record<string, Preview>
  previewErrors: Record<string, string>
  open: Record<string, boolean>
  feedback: Feedback | null
  feedbackOpen: boolean
  feedbackPending: boolean
  feedbackReason: FeedbackReason
  feedbackError: string
}
const turns = ref<Turn[]>([])

function blankTurn(text: string): Turn {
  return { question: text, body: '', answerId: '', status: '', mode: props.actor.mode,
           citations: [], error: '', previews: {}, previewErrors: {}, open: {}, feedback: null,
           feedbackOpen: false, feedbackPending: false, feedbackReason: 'incomplete', feedbackError: '' }
}

function conversationHref(id: string) {
  return '/?conversation=' + encodeURIComponent(id)
}

function setConversation(id: string) {
  conversation.value = id
  window.history.replaceState(null, '', id ? conversationHref(id) : '/')
}

async function refreshHistory() {
  const selectedShop = shop.value
  if (!selectedShop) return
  historyLoading.value = true
  historyError.value = ''
  try {
    const rows = await get<HistoryItem[]>('/conversations?shop_id=' + encodeURIComponent(selectedShop))
    if (shop.value === selectedShop) history.value = rows
  } catch (problem) {
    if (shop.value === selectedShop) historyError.value = explain(problem)
  } finally {
    if (shop.value === selectedShop) historyLoading.value = false
  }
}

function newConversation() {
  setConversation('')
  turns.value = []
  question.value = ''
  openError.value = ''
}

async function changeShop() {
  newConversation()
  history.value = []
  await refreshHistory()
}

async function openHistory(id: string) {
  opening.value = true
  openError.value = ''
  try {
    const result = await get<HistoryResponse>('/conversations/' + id + '/messages')
    const changedShop = result.shop_id !== shop.value
    shop.value = result.shop_id
    turns.value = result.messages.map(message => ({
      ...blankTurn(message.question), body: message.body ?? '', answerId: message.answer_id,
      status: message.status, mode: message.mode, citations: message.citations,
      feedback: message.rating ? { rating: message.rating, reason: message.reason } : null
    }))
    setConversation(id)
    if (changedShop) await refreshHistory()
  } catch (problem) {
    newConversation()
    openError.value = explain(problem)
  } finally {
    opening.value = false
  }
}

onMounted(async () => {
  const existing = new URLSearchParams(window.location.search).get('conversation')
  if (existing) await openHistory(existing)
  await refreshHistory()
})

async function submit(query = question.value) {
  const text = query.trim()
  if (!text || !shop.value || busy.value || opening.value) return
  openError.value = ''
  turns.value.push(blankTurn(text))
  const turn = turns.value[turns.value.length - 1]!
  question.value = ''
  busy.value = true
  phase.value = '正在连接知识库…'
  try {
    if (!conversation.value) {
      const result = await post<{ id: string }>('/conversations', { role: props.actor.role, shop_id: shop.value })
      setConversation(result.id)
    }
    await ask(conversation.value, text, event => {
      if (event.kind === 'stage') {
        phase.value = event.phase === 'retrieval' ? '正在检索已授权的资料…' : '正在核对答案依据…'
      } else if (event.kind === 'answer_delta') {
        turn.body += event.text
      } else if (event.kind === 'citations') {
        turn.citations = event.items
      } else if (event.kind === 'done') {
        turn.status = event.status
        turn.answerId = event.answer_id
        turn.mode = event.mode
      }
    })
    await refreshHistory()
  } catch (problem) {
    turn.body = ''
    turn.citations = []
    turn.error = explain(problem)
  } finally {
    busy.value = false
    phase.value = ''
  }
}

async function toggle(turn: Turn, citation: Citation) {
  turn.open[citation.id] = !turn.open[citation.id]
  if (!turn.open[citation.id]) return
  delete turn.previews[citation.id]
  delete turn.previewErrors[citation.id]
  try {
    turn.previews[citation.id] = await get<Preview>(citationUrl(turn.answerId, citation.id))
  } catch (problem) {
    turn.previewErrors[citation.id] = explain(problem)
  }
}

async function sendFeedback(turn: Turn, rating: Rating) {
  if (turn.feedbackPending) return
  turn.feedbackPending = true
  turn.feedbackError = ''
  try {
    turn.feedback = await post<Feedback>('/answers/' + turn.answerId + '/feedback', {
      rating, reason: rating === 'unhelpful' ? turn.feedbackReason : null
    })
    turn.feedbackOpen = false
  } catch (problem) {
    turn.feedbackError = explain(problem)
  } finally {
    turn.feedbackPending = false
  }
}
</script>

<template>
  <div class="page-heading">
    <div><h1>{{ heading }}</h1><p class="muted">{{ actor.role === 'merchant' ? '查询平台商家手册与本店售后流程' : '查询退换货规则与办理步骤' }}</p></div>
    <button type="button" class="secondary" :disabled="busy || opening" @click="newConversation">新会话</button>
  </div>
  <div class="question-grid">
    <aside class="panel history-panel" aria-label="问答历史">
      <h2>问答历史</h2>
      <p v-if="historyLoading" class="muted" role="status">正在加载历史…</p>
      <p v-else-if="historyError" class="notice error" role="alert">{{ historyError }}</p>
      <p v-else-if="!history.length" class="muted">本店暂无历史问答。</p>
      <ul v-else class="history-list">
        <li v-for="item in history" :key="item.id">
          <a :href="conversationHref(item.id)" :aria-current="conversation === item.id ? 'page' : undefined"
             @click.prevent="!busy && !opening && openHistory(item.id)">
            {{ item.title }}
          </a>
        </li>
      </ul>
    </aside>
    <section class="panel chat">
      <div class="shop-picker">
        <label for="shop">查询店铺</label>
        <select id="shop" v-model="shop" :disabled="busy || opening || shops.length < 2" @change="changeShop">
          <option v-for="item in shops" :key="item.id" :value="item.id">{{ item.name }}店</option>
        </select>
      </div>
      <p v-if="openError" class="notice error history-error" role="alert">{{ openError }}</p>
      <p v-if="opening" class="muted work-status" role="status">正在打开会话…</p>
      <div v-else-if="!turns.length" class="chat-empty">
        <h2>需要查询哪条售后规则？</h2>
        <button type="button" class="secondary" @click="submit(prompt)">{{ prompt }}</button>
      </div>
      <article v-for="(turn, index) in turns" :key="turn.answerId || index" class="turn">
        <p class="question">{{ turn.question }}</p>
        <p v-if="turn.error" class="notice error" role="alert">{{ turn.error }}</p>
        <button v-if="turn.error" type="button" class="secondary" :disabled="busy" @click="submit(turn.question)">重试</button>
        <p v-if="turn.status === 'stale'" class="notice" role="status">这条回答的依据已失效，请重新提问。</p>
        <template v-if="turn.body">
          <p v-if="turn.status === 'insufficient_evidence'" class="result-label">证据不足</p>
          <p v-else-if="turn.status === 'rule_conflict'" class="result-label">规则待核实</p>
          <p class="answer">{{ turn.body }}</p>
        </template>
        <div v-if="turn.answerId && turn.citations.length" class="citations">
          <h3>答案引用</h3>
          <div v-for="citation in turn.citations" :key="citation.id" class="citation">
            <button type="button" :aria-expanded="!!turn.open[citation.id]" @click="toggle(turn, citation)">
              {{ turn.open[citation.id] ? '收起引用' : '展开引用' }} · {{ citation.title }} · v{{ citation.version }}
            </button>
            <div v-if="turn.open[citation.id]" class="preview">
              <template v-if="turn.previews[citation.id]">
                <p class="muted">
                  {{ turn.previews[citation.id]!.section }} ·
                  {{ turn.previews[citation.id]!.source_page
                    ? '第 ' + turn.previews[citation.id]!.source_page + ' 页'
                    : turn.previews[citation.id]!.line_start === turn.previews[citation.id]!.line_end
                      ? '第 ' + turn.previews[citation.id]!.line_start + ' 行'
                      : '第 ' + turn.previews[citation.id]!.line_start + '–' + turn.previews[citation.id]!.line_end + ' 行' }}
                </p>
                <blockquote>{{ turn.previews[citation.id]!.original }}</blockquote>
                <a :href="citationDownload(turn.answerId, citation.id)">下载引用源文件</a>
              </template>
              <p v-else-if="turn.previewErrors[citation.id]" role="alert">{{ turn.previewErrors[citation.id] }}</p>
              <p v-else role="status">正在加载引用原文…</p>
            </div>
          </div>
        </div>
        <div v-if="turn.answerId && turn.status !== 'stale'" class="feedback-controls">
          <span class="muted">{{ modeLabel(turn.mode) }}</span>
          <button type="button" class="quiet" :disabled="turn.feedbackPending" :aria-pressed="turn.feedback?.rating === 'helpful'" @click="sendFeedback(turn, 'helpful')">有帮助</button>
          <button type="button" class="quiet" :disabled="turn.feedbackPending" :aria-expanded="turn.feedbackOpen" @click="turn.feedbackOpen = !turn.feedbackOpen">需改进</button>
          <span v-if="turn.feedback" class="published" role="status">已反馈</span>
        </div>
        <form v-if="turn.feedbackOpen" class="feedback-form" @submit.prevent="sendFeedback(turn, 'unhelpful')">
          <label :for="'reason-' + index">反馈原因</label>
          <select :id="'reason-' + index" v-model="turn.feedbackReason">
            <option v-for="(label, reason) in feedbackReasons" :key="reason" :value="reason">{{ label }}</option>
          </select>
          <button class="secondary" :disabled="turn.feedbackPending">提交反馈</button>
        </form>
        <p v-if="turn.feedbackError" class="notice error" role="alert">{{ turn.feedbackError }}</p>
      </article>
      <p v-if="busy" class="muted work-status" role="status">{{ phase }}</p>
      <form class="composer" @submit.prevent="submit()">
        <label for="question">售后问题</label>
        <div class="compose-row">
          <input id="question" v-model="question" maxlength="1000" placeholder="输入想核对的问题" :disabled="busy || opening" required>
          <button class="primary" :disabled="busy || opening || !question.trim() || !shop">发送</button>
        </div>
      </form>
    </section>
  </div>
</template>
