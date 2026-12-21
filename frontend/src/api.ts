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
  chunk_count: number
}
export interface Citation { id: string; title: string; version: number; section: string }
export interface Preview {
  title: string
  section: string
  version: number
  line_start: number
  line_end: number
  original: string
}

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
  invalid_document: '请选择内容非空的 TXT 或 Markdown 文件。',
  invalid_text_encoding: '请将文件保存为 UTF-8 后重新上传。',
  file_too_large: '文件大小超过 1 MB。',
  version_not_ready: '版本索引尚未就绪。',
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
