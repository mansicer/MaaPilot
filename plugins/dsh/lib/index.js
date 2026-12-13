// dsh-maapilot（Node 端）：在 DSH 自己的网页服务上挂 /maapilot/*，网页版要登录（owner），桌面版走本机后台。
// /maapilot/api/* 反向代理到本机 MaaPilot 的数据服务（maapilot monitor，默认 http://127.0.0.1:8790，只出数据、没有网页）；
// 面板由插件的网页端自己画。/maapilot/_dsh/schedules、/maapilot/_dsh/backend 由插件自己回。
// 配了 launch 时，数据服务没在跑就由插件按需启动（并发请求只启动一次；插件卸载时只关掉自己启动的那个）。
// 不转发 DSH 的 Cookie / Authorization；响应边收边发（视频流、推送 /api/events 都不缓冲，浏览器断开就断开上游）。
import http from 'node:http'
import https from 'node:https'
import { spawn } from 'node:child_process'

export const name = 'dsh-maapilot'
export const inject = ['webServer']

const PREFIX = '/maapilot'
const DEFAULT_TARGET = 'http://127.0.0.1:8790'
const START_TIMEOUT = 30000      // 启动后最多等这么久
const RETRY_AFTER = 10000        // 启动失败后这么久内不再启动
const DOWN_CODES = ['ECONNREFUSED', 'ECONNRESET', 'EHOSTUNREACH', 'ETIMEDOUT', 'ENOTFOUND']

// 不往上游转发的请求头：逐跳头、DSH 的凭据、浏览器来源信息（MaaPilot 用 Host 判断本机访问，Host 另设）
const DROP_REQUEST = new Set([
  'host', 'cookie', 'authorization', 'proxy-authorization', 'connection', 'keep-alive',
  'upgrade', 'te', 'trailer', 'transfer-encoding', 'origin', 'referer', 'x-dsh-proxy-secret',
])
// 不往浏览器转发的响应头：逐跳头和上游的 Set-Cookie（别让它写进 DSH 的域）
const DROP_RESPONSE = new Set([
  'connection', 'keep-alive', 'transfer-encoding', 'trailer', 'upgrade', 'set-cookie', 'cache-control',
])

function sendJson(res, status, obj) {
  if (res.writableEnded || res.destroyed) return
  if (res.headersSent) { res.destroy(); return }
  const buf = Buffer.from(JSON.stringify(obj), 'utf8')
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(buf.length),
    'Cache-Control': 'no-store, no-transform',
  })
  res.end(buf)
}

// 看板读 DSH 里的定时日常：只列提示里写着 maapilot-daily 的，只给时间和状态（不给提示全文、会话号）
const SCHEDULES_PATH = '/_dsh/schedules'
const BACKEND_PATH = '/_dsh/backend'
const DAILY_MARK = 'maapilot-daily'

function scheduleItem(t) {
  return {
    title: t.title,
    kind: t.kind,
    time: typeof t.time === 'string' ? t.time.slice(0, 5) : undefined,   // daily / weekly：本地 HH:mm
    weekdays: t.weekdays,
    expression: t.expression,
    timeZone: t.timeZone,
    status: t.status,
    next: t.status === 'active' ? t.scheduledAt : undefined,
    last: t.lastDelivery?.deliveredAt,
  }
}

async function sendSchedules(ctx, res) {
  const schedule = ctx.get('schedule')                // DSH 没有定时服务（如 headless）：空列表
  if (!schedule || typeof schedule.catalog !== 'function') return sendJson(res, 200, { available: false, items: [] })
  try {
    const all = await schedule.catalog()
    const items = all.filter(t => typeof t?.prompt === 'string' && t.prompt.includes(DAILY_MARK)).map(scheduleItem)
    sendJson(res, 200, { available: true, items })
  } catch {
    sendJson(res, 200, { available: false, items: [] })
  }
}

// 数据服务的启动与看护。探活 = GET <target>/api/state（2 秒超时）；并发请求共用一次启动
function supervisor(target, launch) {
  const client = target.protocol === 'https:' ? https : http
  const basePath = target.pathname.replace(/\/+$/, '')
  const launchable = Array.isArray(launch?.command) && launch.command.length > 0
  let child = null           // 插件自己启动、还活着的进程
  let starting = null        // 正在等它答话的 promise<boolean>
  let failedAt = 0
  let failDetail = null
  let stderrTail = []        // 最后几行 stderr（失败时的说明）

  const probe = () => new Promise((resolve) => {
    const req = client.request({
      protocol: target.protocol, hostname: target.hostname, port: target.port || undefined,
      method: 'GET', path: `${basePath}/api/state`, headers: { host: target.host },
    }, (res) => { res.resume(); resolve(res.statusCode === 200) })
    req.on('error', () => resolve(false))
    req.setTimeout(2000, () => req.destroy())
    req.end()
  })

  const fail = (detail) => { failedAt = Date.now(); failDetail = detail }
  const pushLine = (l) => { if (l.trim()) stderrTail = [...stderrTail, l.trim().slice(0, 300)].slice(-5) }

  // 启动进程；返回它退出时 resolve 的 promise（值是失败说明）
  function spawnChild() {
    const [cmd, ...args] = launch.command.map(String)
    stderrTail = []
    const proc = spawn(cmd, args, {
      cwd: launch.cwd || undefined,
      env: { ...process.env, ...(launch.env || {}) },
      stdio: ['ignore', 'ignore', 'pipe'],
      shell: false, windowsHide: true, detached: false,
    })
    child = proc
    let buf = ''
    proc.stderr?.setEncoding('utf8')
    proc.stderr?.on('data', (s) => {
      const lines = (buf + s).split(/\r?\n/)
      buf = lines.pop().slice(-4000)
      lines.forEach(pushLine)
    })
    return new Promise((resolve) => {
      proc.once('error', (err) => { if (child === proc) child = null; resolve(err?.message || 'spawn failed') })
      proc.once('exit', (code, signal) => {
        pushLine(buf)
        if (child === proc) child = null
        resolve(stderrTail[stderrTail.length - 1] || `exited (${signal || `code ${code}`})`)
      })
    })
  }

  // 等数据服务答话：起来了 → true；进程退出 / 30 秒没答话 → 记下失败
  async function waitUp(exited) {
    let gone = null
    exited?.then((d) => { gone = d })
    const deadline = Date.now() + START_TIMEOUT
    while (Date.now() < deadline) {
      if (await probe()) return true
      if (gone !== null) { fail(gone); return false }
      await new Promise(r => setTimeout(r, 300))
    }
    fail('did not answer within 30 s')
    return false
  }

  // 没在跑时启动（自己启动的还活着就接着等它）；起来了 → true
  function start() {
    if (starting) return starting
    if (!launchable) return Promise.resolve(false)
    if (failedAt && Date.now() - failedAt < RETRY_AFTER) return Promise.resolve(false)
    failedAt = 0; failDetail = null
    let exited = null
    if (!child) {
      try { exited = spawnChild() } catch (err) { fail(err?.message || String(err)); return Promise.resolve(false) }
    }
    starting = waitUp(exited).finally(() => { starting = null })
    return starting
  }

  function status(up) {
    if (up) return { state: 'up', launchable, detail: null }
    if (starting) return { state: 'starting', launchable, detail: null }
    if (failDetail) return { state: 'failed', launchable, detail: failDetail }
    return { state: 'down', launchable, detail: null }
  }

  // /_dsh/backend：探一次；没在跑且能启动就开始启动（不等它），回当前状态
  async function report() {
    if (await probe()) { failDetail = null; return status(true) }
    if (launchable) start()
    return status(false)
  }

  function dispose() {
    const proc = child
    child = null
    if (!proc || proc.exitCode !== null) return
    // Windows：venv 的 python.exe / maapilot.exe 只是启动器，真正的后端是它的子进程，要连子进程一起结束
    if (process.platform === 'win32' && proc.pid) {
      try { spawn('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' }).on('error', () => {}) } catch { /* 下面再试 */ }
    }
    try { proc.kill() } catch { /* 已经退出 */ }
  }

  return { client, basePath, launchable, start, status, report, dispose }
}

export function apply(ctx, config) {
  const target = new URL(config?.target || DEFAULT_TARGET)
  const sup = supervisor(target, config?.launch)
  const { client, basePath } = sup

  ctx.effect(() => () => sup.dispose())               // 插件卸载：只关自己启动的进程

  function proxy(req, res, path, retried) {
    const headers = {}
    for (const [k, v] of Object.entries(req.headers)) {
      if (!DROP_REQUEST.has(k.toLowerCase())) headers[k] = v
    }
    headers.host = target.host                       // 127.0.0.1:8790：MaaPilot 只认本机 Host

    const upstream = client.request({
      protocol: target.protocol,
      hostname: target.hostname,
      port: target.port || undefined,
      method: req.method,
      path: basePath + path,
      headers,
    })
    let finished = false
    const abort = () => { if (!finished) upstream.destroy() }
    req.on('aborted', abort)
    res.on('close', abort)                          // 浏览器关了页面：断开上游（视频流就此结束）

    upstream.on('response', (up) => {
      const out = {}
      for (const [k, v] of Object.entries(up.headers)) {
        if (!DROP_RESPONSE.has(k.toLowerCase()) && v !== undefined) out[k] = v
      }
      out['cache-control'] = 'no-store, no-transform' // DSH 的 gzip 见到 no-transform 就不包装（不缓冲视频流）
      out['x-accel-buffering'] = 'no'
      res.writeHead(up.statusCode || 502, out)
      if (typeof res.flushHeaders === 'function') res.flushHeaders()
      // 推送（text/event-stream）：一条消息很小，别攒着等凑够一包再发。连接一直开着：下面的超时只管收到响应头之前，
      // 之后靠上游每 15 秒一行的保活
      if (String(up.headers['content-type'] || '').startsWith('text/event-stream')) {
        try { res.socket?.setNoDelay?.(true) } catch { /* 套接字已经没了 */ }
      }
      up.on('data', (chunk) => {
        if (!res.write(chunk)) { up.pause(); res.once('drain', () => up.resume()) }
      })
      up.on('end', () => { finished = true; res.end() })
      up.on('error', () => { res.destroy() })
      up.on('aborted', () => { res.destroy() })
    })
    upstream.on('error', async (err) => {
      finished = true
      req.removeListener('aborted', abort)
      res.removeListener('close', abort)
      if (res.writableEnded || res.destroyed) return
      if (res.headersSent) { res.destroy(); return }
      if (!DOWN_CODES.includes(err?.code)) { sendJson(res, 502, { error: 'unreachable', detail: err?.code || 'error' }); return }
      if (!sup.launchable) { sendJson(res, 503, { error: 'down', detail: null }); return }
      const ok = !retried && await sup.start()       // 没在跑：启动（或等正在启动的那个），起来了再转发一次
      if (res.writableEnded || res.destroyed) return
      if (ok) { proxy(req, res, path, true); return }
      const s = sup.status(false)
      sendJson(res, 503, { error: s.state === 'failed' ? 'failed' : 'starting', detail: s.detail })
    })
    upstream.setTimeout(15000, () => {              // 只管连上之前 / 空闲太久；视频流一直有数据
      if (!res.headersSent) upstream.destroy(Object.assign(new Error('timeout'), { code: 'ETIMEDOUT' }))
    })
    upstream.end()
  }

  ctx.effect(() => ctx.webServer.register({
    kind: 'prefix',
    auth: 'required',
    path: PREFIX,
    handler: (req, res, peer) => {
      // Web: a logged-in peer is the owner; shared viewers (non-owner principals) may not watch.
      // Desktop: the local host admits loopback peers without a principal (only this machine
      // reaches it), so a peer with no principal is let through.
      const kind = peer?.principal?.kind
      if (kind !== undefined && kind !== 'owner') {
        sendJson(res, 403, { error: 'forbidden', detail: null })
        return
      }
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        res.setHeader('Allow', 'GET, HEAD')
        sendJson(res, 405, { error: 'method_not_allowed', detail: null })
        return
      }
      const url = String(req.url || '/')
      const q = url.indexOf('?')
      const pathname = q < 0 ? url : url.slice(0, q)
      const search = q < 0 ? '' : url.slice(q)
      const rest = pathname.slice(PREFIX.length) || '/'
      if (rest === SCHEDULES_PATH) {                   // DSH 自己的定时（只读），不转发给 MaaPilot
        sendSchedules(ctx, res)
        return
      }
      if (rest === BACKEND_PATH) {                     // 数据服务在不在、是否正在启动
        sup.report().then(s => sendJson(res, 200, s), () => sendJson(res, 200, sup.status(false)))
        return
      }
      if (!rest.startsWith('/api/')) { sendJson(res, 404, { error: 'not_found', detail: null }); return }
      proxy(req, res, rest + search, false)
    },
  }))
}
