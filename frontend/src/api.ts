export type Mode = 'mock' | 'real'
export type Role = 'buyer' | 'merchant' | 'shop_admin' | 'platform_admin'

export interface Actor {
  user_id: string
  role: Role
  shop_id: string | null
  csrf_token: string
  mode: Mode
}
export interface Shop { id: string; name: string }
export interface Version {
  document_id: string
  title: string
  visibility: string
  shop_id: string | null
  active_version_id: string | null
  version_id: string
  version: number
  index_status: 'queued' | 'running' | 'ready' | 'failed'
  index_error: string | null
  index_attempts: number
  was_published: boolean
  chunk_count: number
}
export interface Citation { id: string; title: string; version: number; section: string; source_page: number | null }
export interface Preview {
  title: string
  section: string
  version: number
  line_start: number
  line_end: number
  source_page: number | null
  original: string
}

export type Rating = 'helpful' | 'unhelpful'
export type FeedbackReason = 'incomplete' | 'irrelevant' | 'citation_unclear' | 'other'
export interface Feedback { rating: Rating; reason: FeedbackReason | null }
export interface HistoryItem { id: string; shop_id: string; title: string; updated_at: string }
export interface HistoryMessage {
  answer_id: string
  question: string
  body: string | null
  status: 'answered' | 'insufficient_evidence' | 'rule_conflict' | 'stale'
  mode: Mode
  citations: Citation[]
  rating: Rating | null
  reason: FeedbackReason | null
}
export interface HistoryResponse { shop_id: string; messages: HistoryMessage[] }
export interface AuditEvent {
  id: number; actor: string; title: string; action: string; created_at: string
  from_version: number | null; to_version: number | null
}
export interface FeedbackGroup extends Feedback { mode: Mode; count: number }
export const feedbackReasons: Record<FeedbackReason, string> = {
  incomplete: '回答不完整', irrelevant: '与问题无关', citation_unclear: '引用不清楚', other: '其他'
}
export const modeLabel = (mode: Mode) => mode === 'mock' ? '模拟模式' : '真实模型'
export const adminDownload = (versionId: string) => prefix + '/admin/versions/' + versionId + '/download'

const prefix = '/api/v1'
let csrf = ''
export const setCsrf = (token: string) => { csrf = token }

export class ApiError extends Error {
  constructor(readonly code: string, readonly requestId = '', readonly status = 0) {
    super(code)
  }
}

async function send(path: string, options: RequestInit = {}): Promise<Response> {
  const headers = new Headers(options.headers)
  if (options.method && options.method !== 'GET' && csrf) {
    headers.set('X-CSRF-Token', csrf)
  }
  let response: Response
  try {
    response = await fetch(prefix + path, { ...options, headers })
  } catch {
    throw new ApiError('connection_failed')
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}))
    throw new ApiError(payload.code ?? 'server_error', payload.request_id, response.status)
  }
  return response
}

export async function get<T>(path: string): Promise<T> {
  return (await send(path)).json()
}

export async function post<T>(path: string, data?: object): Promise<T> {
  const form = data instanceof FormData
  const body = form ? data : data ? JSON.stringify(data) : undefined
  const headers = form || !body ? undefined : { 'Content-Type': 'application/json' }
  return (await send(path, { method: 'POST', body, headers })).json()
}

export function citationUrl(answerId: string, citationId: string): string {
  return '/answers/' + answerId + '/citations/' + citationId
}

export const citationDownload = (answerId: string, citationId: string) =>
  prefix + citationUrl(answerId, citationId) + '/download'

type StreamEvent =
  | { kind: 'stage'; phase: 'retrieval' | 'evidence' }
  | { kind: 'answer_delta'; text: string }
  | { kind: 'citations'; items: Citation[] }
  | { kind: 'done'; status: 'answered' | 'insufficient_evidence' | 'rule_conflict'; answer_id: string; mode: Mode }
  | { kind: 'error'; code: string; request_id: string }

export async function ask(conversationId: string, question: string, receive: (event: StreamEvent) => void) {
  const response = await send('/conversations/' + conversationId + '/messages', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ question })
  })
  if (!response.body) throw new ApiError('connection_failed')
  const reader = response.body.getReader()
  const requestId = response.headers.get('X-Request-ID') ?? ''
  const decoder = new TextDecoder()
  let buffer = ''
  let finished = false
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      const records = buffer.split('\n\n')
      buffer = records.pop() ?? ''
      for (const record of records) {
        const lines = record.split('\n')
        const kind = lines.find(line => line.startsWith('event: '))?.slice(7)
        const body = lines.find(line => line.startsWith('data: '))?.slice(6)
        if (!kind || !body) continue
        const event: StreamEvent = { kind, ...JSON.parse(body) }
        if (event.kind === 'error') throw new ApiError(event.code, event.request_id)
        if (event.kind === 'done') finished = true
        receive(event)
      }
      if (done) break
    }
  } catch (error) {
    await reader.cancel().catch(() => undefined)
    throw error instanceof ApiError ? error : new ApiError('connection_failed', requestId)
  } finally {
    reader.releaseLock()
  }
  if (!finished) throw new ApiError('connection_failed', requestId)
}

const errors: Record<string, string> = {
  invalid_credentials: '账号或密码不正确。',
  connection_failed: '无法连接本地服务，请重试。',
  csrf_invalid: '会话已变化，请重新登录。',
  invalid_request: '请检查输入后重试。',
  not_found: '当前资料无法访问。',
  scope_forbidden: '当前账号无权管理此范围。',
  invalid_document: '请选择内容非空的 TXT、Markdown 或文本 PDF 文件。',
  invalid_text_encoding: '请将文件保存为 UTF-8 后重新上传。',
  file_too_large: '文件大小超过 1 MB。',
  version_not_ready: '版本索引尚未就绪。',
  version_not_failed: '只有索引失败的版本可以重试。',
  version_not_active: '该版本当前未生效。',
  answer_stale: '该回答的依据已更新，请重新提问。',
  invalid_feedback: '请选择反馈原因。',
  invalid_pdf: '文件不是有效的 PDF。',
  pdf_no_text: 'PDF 中没有可提取的文字，请上传文本 PDF。',
  pdf_encrypted: '请上传可直接打开的 PDF。',
  pdf_page_limit: 'PDF 超过 80 页，请分成多个文件上传。',
  pdf_parse_failed: 'PDF 解析失败。',
  simulated_index_failure: '模拟索引故障，可重试。',
  index_failed: '索引失败。',
  invalid_segment_count: '文档无法分段或分段数量超出限制。',
  embedding_unavailable: '嵌入服务暂不可用，请重试。',
  retrieval_unavailable: '检索服务暂不可用，请重试。',
  generation_unavailable: '生成服务暂不可用，请重试。',
  context_changed: '资料版本或会话已变化，请重新提问。'
}

export function explain(error: unknown): string {
  if (!(error instanceof ApiError)) return '操作未完成，请重试。'
  const message = errors[error.code] ?? '操作未完成，请重试。'
  return error.requestId ? message + ' 请求 ID ' + error.requestId : message
}
