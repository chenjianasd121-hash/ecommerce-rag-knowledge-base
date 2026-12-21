<script setup lang="ts">
import { computed, ref } from 'vue'
import { ask, citationDownload, citationUrl, explain, get, post } from './api'
import type { Actor, Citation, Mode, Preview, Shop } from './api'

const props = defineProps<{ actor: Actor; shops: Shop[] }>()
const shop = ref(props.actor.shop_id ?? props.shops[0]?.id ?? '')
const conversation = ref('')
const question = ref('')
const busy = ref(false)
const phase = ref('')
const heading = computed(() => props.actor.role === 'merchant' ? '商家知识问答' : '售后知识问答')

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
}
const turns = ref<Turn[]>([])

function newConversation() {
  conversation.value = ''
  turns.value = []
  question.value = ''
}

async function submit(query = question.value) {
  const text = query.trim()
  if (!text || !shop.value || busy.value) return
  turns.value.push({ question: text, body: '', answerId: '', status: '', mode: props.actor.mode,
                     citations: [], error: '', previews: {}, previewErrors: {}, open: {} })
  const turn = turns.value[turns.value.length - 1]!
  question.value = ''
  busy.value = true
  phase.value = '正在连接知识库…'
  try {
    if (!conversation.value) {
      const result = await post<{ id: string }>('/conversations', { role: props.actor.role, shop_id: shop.value })
      conversation.value = result.id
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
</script>

<template>
  <div class="page-heading">
    <div><h1>{{ heading }}</h1><p class="muted">查询退换货规则与办理步骤</p></div>
    <button type="button" class="secondary" :disabled="busy" @click="newConversation">新会话</button>
  </div>
  <section class="panel chat">
    <div class="shop-picker">
      <label for="shop">查询店铺</label>
      <select id="shop" v-model="shop" :disabled="busy || shops.length < 2" @change="newConversation">
        <option v-for="item in shops" :key="item.id" :value="item.id">{{ item.name }}店</option>
      </select>
    </div>
    <div v-if="!turns.length" class="chat-empty">
      <h2>需要查询哪条售后规则？</h2>
      <button type="button" class="secondary" @click="submit('从哪里申请退货？')">从哪里申请退货？</button>
    </div>
    <article v-for="(turn, index) in turns" :key="index" class="turn">
      <p class="question">{{ turn.question }}</p>
      <p v-if="turn.error" class="notice error" role="alert">{{ turn.error }}</p>
      <button v-if="turn.error" type="button" class="secondary" :disabled="busy" @click="submit(turn.question)">重试</button>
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
              <p class="muted">{{ turn.previews[citation.id]!.section }} · 第 {{ turn.previews[citation.id]!.line_start }}–{{ turn.previews[citation.id]!.line_end }} 行</p>
              <blockquote>{{ turn.previews[citation.id]!.original }}</blockquote>
              <a :href="citationDownload(turn.answerId, citation.id)">下载引用源文件</a>
            </template>
            <p v-else-if="turn.previewErrors[citation.id]" role="alert">{{ turn.previewErrors[citation.id] }}</p>
            <p v-else role="status">正在加载引用原文…</p>
          </div>
        </div>
      </div>
    </article>
    <p v-if="busy" class="muted work-status" role="status">{{ phase }}</p>
    <form class="composer" @submit.prevent="submit()">
      <label for="question">售后问题</label>
      <div class="compose-row">
        <input id="question" v-model="question" maxlength="1000" placeholder="输入想核对的问题" :disabled="busy" required>
        <button class="primary" :disabled="busy || !question.trim() || !shop">发送</button>
      </div>
    </form>
  </section>
</template>
