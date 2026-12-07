import { randomBytes, timingSafeEqual } from 'node:crypto'
import { createServer } from 'node:http'
import { session } from 'electron'

export interface SystemProxyResolver {
  environment: { UIKANA_PROXY_RESOLVER_URL: string; UIKANA_PROXY_RESOLVER_TOKEN: string }
  close: () => void
}

export function firstSystemProxy(rules: string): string | null {
  for (const rule of rules.split(';')) {
    const [kind, address] = rule.trim().split(/\s+/)
    if (kind === 'DIRECT') return null
    if (!address || (kind !== 'PROXY' && kind !== 'HTTPS')) continue
    try {
      const url = new URL(`${kind === 'HTTPS' ? 'https' : 'http'}://${address}`)
      if (
        url.hostname &&
        !url.username &&
        !url.password &&
        url.pathname === '/' &&
        !url.search &&
        !url.hash
      )
        return url.origin
    } catch {
      // Chromium 可返回多条规则，继续使用下一条有效规则。
    }
  }
  throw new Error('系统代理没有可用的 HTTP 规则')
}

export async function startSystemProxyResolver(): Promise<SystemProxyResolver> {
  const proxySession = session.fromPartition('uikana-system-network')
  await proxySession.setProxy({ mode: 'system' })
  const token = randomBytes(32).toString('hex')
  const authorization = Buffer.from(`Bearer ${token}`)
  const server = createServer((request, response) => {
    const header = Buffer.from(request.headers.authorization ?? '')
    if (
      request.method !== 'POST' ||
      request.headers.origin !== undefined ||
      header.length !== authorization.length ||
      !timingSafeEqual(header, authorization)
    ) {
      response.writeHead(404).end()
      return
    }
    void (async () => {
      try {
        if (request.url !== '/resolve') {
          response.writeHead(404).end()
          return
        }
        request.setEncoding('utf8')
        let body = ''
        for await (const chunk of request) {
          body += String(chunk)
          if (Buffer.byteLength(body) > 8192) {
            response.writeHead(413).end()
            return
          }
        }
        const target: unknown = JSON.parse(body).url
        if (typeof target !== 'string' || !target || target.length > 4096) {
          response.writeHead(400).end()
          return
        }
        const url = new URL(target)
        if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password)
          throw new Error('地址无效')
        const proxy = firstSystemProxy(await proxySession.resolveProxy(url.href))
        response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
        response.end(JSON.stringify({ proxy }))
      } catch {
        if (!response.headersSent) response.writeHead(502).end()
      }
    })()
  })
  server.requestTimeout = 4000
  server.headersTimeout = 4000
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      server.off('error', reject)
      resolve()
    })
  })
  const address = server.address()
  if (!address || typeof address === 'string') {
    server.close()
    throw new Error('系统代理解析端口不可用')
  }
  server.unref()
  return {
    environment: {
      UIKANA_PROXY_RESOLVER_URL: `http://127.0.0.1:${address.port}/resolve`,
      UIKANA_PROXY_RESOLVER_TOKEN: token
    },
    close: () => {
      server.close()
      server.closeAllConnections()
    }
  }
}
