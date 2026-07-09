import { ipcMain } from 'electron'

export type LlmMessageRole = 'system' | 'user' | 'assistant'

export interface LlmMessage {
  role: LlmMessageRole
  content: string
}

export interface SendChatRequest {
  apiKey: string
  baseUrl: string
  model: string
  temperature: number
  messages: LlmMessage[]
}

export interface SendChatResponse {
  content: string
}

export interface StreamChatPayload {
  streamId: string
  request: SendChatRequest
}

const streamControllers = new Map<string, AbortController>()

// 拼出 OpenAI-compatible chat completions 地址。
function createChatCompletionsUrl(baseUrl: string): string {
  return `${baseUrl.replace(/\/$/, '')}/chat/completions`
}

// 调用 OpenAI-compatible API，第一版先使用非流式响应。
async function sendChat(request: SendChatRequest): Promise<SendChatResponse> {
  const response = await fetch(createChatCompletionsUrl(request.baseUrl), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${request.apiKey}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      model: request.model,
      messages: request.messages,
      temperature: request.temperature,
      stream: false
    })
  })

  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`模型请求失败：${response.status} ${errorText}`)
  }

  const data = await response.json()
  const content = data?.choices?.[0]?.message?.content

  if (typeof content !== 'string') {
    throw new Error('模型响应格式不正确')
  }

  return {
    content
  }
}

// 调用 OpenAI-compatible API，并把 SSE 流式片段逐段交给回调处理。
async function streamChat(
  request: SendChatRequest,
  onDelta: (delta: string) => void,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(createChatCompletionsUrl(request.baseUrl), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${request.apiKey}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      model: request.model,
      messages: request.messages,
      temperature: request.temperature,
      stream: true
    }),
    signal
  })

  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`模型请求失败：${response.status} ${errorText}`)
  }

  if (!response.body) {
    throw new Error('模型响应没有可读取的流')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()

    if (done) {
      break
    }

    buffer += decoder.decode(value, { stream: true })

    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''

    for (const line of lines) {
      const trimmedLine = line.trim()

      if (!trimmedLine.startsWith('data:')) {
        continue
      }

      const payload = trimmedLine.slice(5).trim()

      if (payload === '[DONE]') {
        return
      }

      try {
        const data = JSON.parse(payload)
        const delta = data?.choices?.[0]?.delta?.content

        if (typeof delta === 'string' && delta.length > 0) {
          onDelta(delta)
        }
      } catch {
        // 个别供应商可能会发送空行或非 JSON 心跳，Demo 阶段直接忽略。
      }
    }
  }
}

// 判断错误是否来自用户主动停止生成。
function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

// 注册 LLM 相关 IPC，让 renderer 可以请求主进程调用模型。
export function registerLlmIpc(): void {
  ipcMain.handle('llm:chat', async (_, request: SendChatRequest) => {
    return sendChat(request)
  })

  ipcMain.handle('llm:chat-stream', async (event, payload: StreamChatPayload) => {
    const controller = new AbortController()
    streamControllers.set(payload.streamId, controller)

    try {
      await streamChat(
        payload.request,
        (delta) => {
          event.sender.send('llm:chat-stream:delta', {
            streamId: payload.streamId,
            delta
          })
        },
        controller.signal
      )

      event.sender.send('llm:chat-stream:done', {
        streamId: payload.streamId
      })
    } catch (error) {
      if (isAbortError(error)) {
        event.sender.send('llm:chat-stream:done', {
          streamId: payload.streamId
        })
        return
      }

      event.sender.send('llm:chat-stream:error', {
        streamId: payload.streamId,
        message: error instanceof Error ? error.message : '模型流式调用失败'
      })
    } finally {
      streamControllers.delete(payload.streamId)
    }
  })

  ipcMain.handle('llm:chat-stream:abort', async (_, streamId: string) => {
    const controller = streamControllers.get(streamId)

    if (!controller) {
      return
    }

    controller.abort()
    streamControllers.delete(streamId)
  })
}
