// Unit tests for the pure helpers in lib/client.js (no browser, no React rendering): `node --test plugins/dsh/test`.
// client.js is the runtime module DSH serves as is; we load it the same way, with a stub module loader and React.
import {readFileSync} from 'node:fs'
import test from 'node:test'
import assert from 'node:assert/strict'

const src = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
let factory = null
globalThis.window = {__ModuleLoader__: {load: ({factory: f}) => { factory = f }}}
new Function(src)()
const React = {createElement: (type, props, ...children) => ({type, props, children}), Fragment: 'Fragment',
  useState() {}, useEffect() {}, useRef() {}, useCallback() {}}
const T = factory(name => { if (name === 'react') return React; throw new Error(`unexpected require ${name}`) }).__test

const L = (order, extra = {}) => ({order, collapsed: {}, removed: [], ...extra})

test('parseLayout: bad input falls back to the defaults', () => {
  assert.deepEqual(T.parseLayout(null).order, ['daily', 'goals', 'commands'])
  assert.deepEqual(T.parseLayout('{bad').order, ['daily', 'goals', 'commands'])
  const l = T.parseLayout(JSON.stringify({order: ['goals', 7, 'daily'], collapsed: {goals: true, x: 1}, removed: ['custom:a', 'daily']}))
  assert.deepEqual(l, {order: ['goals', 'daily'], collapsed: {goals: true}, removed: ['custom:a']})
})

test('custom panels new to this device are appended; removed ones stay out', () => {
  const l = L(['daily'], {removed: ['custom:b']})
  assert.deepEqual(T.fullOrder(l, ['custom:a', 'custom:b']), ['daily', 'custom:a'])
  assert.deepEqual(T.shownIds(L(['daily', 'nope']), []), ['daily'])
})

test('move, place, remove, add, fold', () => {
  const l = L(['daily', 'goals', 'commands', 'sanity'])
  assert.deepEqual(T.movePanel(l, [], 'goals', -1).order, ['goals', 'daily', 'commands', 'sanity'])
  assert.equal(T.movePanel(l, [], 'daily', -1), l)
  assert.deepEqual(T.placePanel(l, [], 'sanity', 'daily').order, ['sanity', 'daily', 'goals', 'commands'])
  assert.deepEqual(T.placePanel(l, [], 'daily', null).order, ['goals', 'commands', 'sanity', 'daily'])
  assert.equal(T.placePanel(l, [], 'goals', 'commands'), l)                // already there: same object, nothing saved
  const r = T.removePanel(L(['daily', 'custom:a'], {collapsed: {'custom:a': true}}), ['custom:a'], 'custom:a')
  assert.deepEqual(r, {order: ['daily'], collapsed: {}, removed: ['custom:a']})
  assert.deepEqual(T.addPanel(r, ['custom:a'], 'custom:a'), {order: ['daily', 'custom:a'], collapsed: {}, removed: []})
  assert.deepEqual(T.toggleFolded(T.toggleFolded(l, 'goals'), 'goals').collapsed, {})
})

test('pruneLayout forgets deleted custom panels only', () => {
  const l = L(['daily', 'custom:a', 'custom:gone', 'future-builtin'], {collapsed: {'custom:gone': true, daily: true}, removed: ['custom:old', 'custom:a2']})
  const p = T.pruneLayout(l, ['custom:a', 'custom:a2'])
  assert.deepEqual(p, {order: ['daily', 'custom:a', 'future-builtin'], collapsed: {daily: true}, removed: ['custom:a2']})
  assert.equal(T.pruneLayout(p, ['custom:a', 'custom:a2']), p)              // nothing to drop: same object
})

test('layoutMode picks where the panels go', () => {
  assert.equal(T.layoutMode(400, 1000), 'stack')                            // tall sidebar
  assert.equal(T.layoutMode(1200, 500), 'side')                             // wide and short
  assert.equal(T.layoutMode(600, 420), 'shrink')                            // neither: shrink the screen
  assert.equal(T.layoutMode(300, 200), 'screen')                            // too small for panels
  assert.equal(T.layoutMode(0, 0), 'screen')
})

test('goal progress and its line', () => {
  assert.equal(T.goalPct({done: 1, total: 3}), 33)
  assert.equal(T.goalPct({done: null, total: null}), null)
  assert.equal(T.goalPct(null), null)
  assert.equal(T.goalLine({status: '进行中', days_left: 3.7, progress: {gap: '技能3专精 专1→专3', materials_short: 2}}),
    '进行中 · 还剩 3.7 天 · 技能3专精 专1→专3 · 材料还差 2 种')
  assert.equal(T.goalLine({progress: {materials_short: 0}}), '材料已备齐')
  assert.equal(T.goalLine({status: '进行中', progress: {unknown: '技能3专精', materials_short: 3}}), '进行中 · 技能3专精还没读到 · 材料还差 3 种')
  assert.equal(T.goalLine({}), '')
})

test('scheduleSummary reads daily / weekly / iCalendar schedules', () => {
  assert.equal(T.scheduleSummary({available: false}), null)
  assert.deepEqual(T.scheduleSummary({available: true, items: []}), {text: '未设置定时', muted: true})
  const s = T.scheduleSummary({available: true, items: [
    {status: 'active', expression: 'DTSTART;TZID=Asia/Shanghai:20261212T164000\nRRULE:FREQ=DAILY', next: '2026-12-12T16:40:00+08:00'},
    {status: 'active', kind: 'daily', time: '04:40'},
    {status: 'active', expression: 'DTSTART:20261212T044000\nRRULE:FREQ=DAILY'},
    {status: 'paused', kind: 'daily', time: '09:00'},
  ]})
  assert.equal(s.text, '每天 04:40、16:40 自动运行')
  assert.match(s.next, /^下次：12 月 12 日 \d\d:\d\d$/)
  assert.equal(T.scheduleSummary({available: true, items: [{status: 'active', kind: 'weekly', time: '05:00', weekdays: [1, 3]}]}).text,
    '每周一、三 05:00 自动运行')
})

test('panel summaries, command names, sanity', () => {
  const now = Date.parse('2026-12-12T12:00:00+08:00')
  const st = {daily: {running: null, open: {run_id: 'x'}}, goals: [{}, {}], commands: [], running: null}
  assert.equal(T.panelSummary('daily', st, undefined, now), '等待收尾')
  assert.equal(T.panelSummary('goals', st, undefined, now), '2 个进行中')
  assert.equal(T.panelSummary('sanity', st, undefined, now), '加载中…')
  assert.equal(T.panelSummary('custom:z', st, {builtin: {}, custom: [{id: 'z', rows: [{label: '理智', value: null}]}]}, now), '理智：暂无数据')
  assert.equal(T.label('maa fight'), '作战')
  assert.equal(T.label('stronghold auto'), '其他操作')                       // not a feature on main: no name of its own
  assert.equal(T.keyArg({command: 'maa fight', args: '1-7 --times 3'}), '1-7')
  const s = {at: '2026-12-12T11:00:00+08:00', current: 100, max: 130}
  assert.equal(T.sanityEst(s, now), 110)
  assert.equal(T.sanityNow(s, now), '约 110 / 130')
  // Days are the viewer's own calendar days: build the times in local time so the test holds in any time zone.
  const noon = new Date(2026, 11, 12, 12).getTime()
  assert.equal(T.dayWord(new Date(2026, 11, 13, 1).toISOString(), noon), '明天')
  assert.equal(T.dayWord(new Date(2026, 11, 12, 23).toISOString(), noon), '今天')
  assert.equal(T.dayWord(new Date(2026, 11, 11, 23).toISOString(), noon), '昨天')
})

test('cleanPanels drops malformed custom panels', () => {
  assert.equal(T.cleanPanels({custom: []}), null)
  const p = T.cleanPanels({builtin: {}, custom: [{id: ''}, {id: 'a', rows: [{label: 'x', value: 3}, null]}]})
  assert.deepEqual(p.custom, [{id: 'a', title: '自定义面板', rows: [{label: 'x', value: '3'}], ask: null}])
})

test('frozenText says when the picture stopped', () => {
  const now = new Date(2026, 11, 14, 9, 30).getTime()                       // local time, like the panel
  assert.equal(T.frozenText(new Date(2026, 11, 14, 9, 5).getTime(), now), '画面停在 09:05')
  assert.equal(T.frozenText(new Date(2026, 11, 13, 23, 58).getTime(), now), '画面停在 昨天 23:58')
  assert.equal(T.frozenText(new Date(2026, 11, 11, 23, 58).getTime(), now), '画面停在 12 月 11 日 23:58')
  assert.equal(T.frozenText(NaN, now), '')
})

test('feedPlan: push when visible, polls only while the push is not delivering', () => {
  assert.deepEqual(T.feedPlan(true, false, true), {events: true, state: true, panels: true})
  assert.deepEqual(T.feedPlan(true, false, false), {events: true, state: true, panels: false})   // no panels drawn: not fetched
  assert.deepEqual(T.feedPlan(true, true, true), {events: true, state: false, panels: false})
  assert.deepEqual(T.feedPlan(false, true, true), {events: false, state: false, panels: false})  // hidden: nothing
})

test('sseJson takes objects only', () => {
  assert.deepEqual(T.sseJson('{"now":"x"}'), {now: 'x'})
  assert.equal(T.sseJson('[1]'), null)
  assert.equal(T.sseJson('nope'), null)
  assert.equal(T.sseJson(undefined), null)
})

test('clockSkew and since count on the backend clock', () => {
  const local = Date.parse('2026-12-14T10:00:00+08:00')
  assert.equal(T.clockSkew('2026-12-14T10:00:01+08:00', local), 0)          // within 2 s: the same clock
  assert.equal(T.clockSkew('2026-12-14T10:05:00+08:00', local), 300000)
  assert.equal(T.clockSkew(undefined, local), 0)
  assert.equal(T.since('2026-12-14T09:59:03+08:00', local), '0:57')
  assert.equal(T.since('2026-12-14T08:59:03+08:00', local + 300000), '1:05:57')
  assert.equal(T.since('2026-12-14T10:00:09+08:00', local), '0:00')         // never negative
})

test('shotWanted keeps the last real picture when the emulator goes away', () => {
  const t = 1e12
  assert.equal(T.shotWanted('none', {at: 0, from: ''}, NaN), true)          // nothing yet: take whatever there is
  assert.equal(T.shotWanted('file', {at: 0, from: 'shot'}, t), true)
  assert.equal(T.shotWanted('live', {at: t, from: 'shot'}, t), true)
  assert.equal(T.shotWanted('file', {at: t, from: 'shot'}, t + 5000), false) // an old screenshot file must not replace it
  assert.equal(T.shotWanted('none', {at: t, from: 'video'}, t), false)
  assert.equal(T.shotWanted('live', {at: t, from: 'video'}, t - 60000), false) // backend's screenshot predates the video
  assert.equal(T.shotWanted('live', {at: t, from: 'video'}, NaN), false)
  assert.equal(T.shotWanted('live', {at: t, from: 'video'}, t + 1000), true)
  assert.equal(T.liveSource('demo'), true)
  assert.equal(T.liveSource('file'), false)
})

test('packet reader handles split headers, split payloads, empty frames and oversized lengths', () => {
  const packets = T.videoPackets
  const data = Uint8Array.of(0,0,0,3,0, 9,8,7, 0,0,0,0,1, 0,0,0,2,2, 6,5)
  for (let step=1; step<=data.length; step++) {
    const feed = packets(), result = []
    for (let i=0; i<data.length; i+=step) {
      for (const [kind,bytes] of feed(data.subarray(i,i+step))) result.push([kind,...bytes])
    }
    assert.deepEqual(result, [[0,9,8,7],[1],[2,6,5]])
  }
  assert.deepEqual([...packets()(Uint8Array.of(0,128,0,1,2))], [null])
})
