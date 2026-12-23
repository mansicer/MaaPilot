// MaaPilot for DSH, browser half: a "游戏画面" tab type in the right Sidebar.
// Hand-written in the runtime module format DSH serves under /plugins (no build step):
// window.__ModuleLoader__.load({ id: <package name>, factory: require => module.exports }).
// The tab body is drawn here with React from the MaaPilot backend's data, fetched through this package's Node half
// (/maapilot/api/* proxied to `maapilot monitor`, /maapilot/_dsh/* answered by the Node half itself).
// Buttons put a sentence into this Session's composer as a draft (never sent).
window.__ModuleLoader__.load({id:`dsh-maapilot`,factory:require=>{
var module={exports:{}};var exports=module.exports;
Object.defineProperty(exports,Symbol.toStringTag,{value:`Module`});
const React=require(`react`);
const h=React.createElement;
const {useState,useEffect,useRef,useCallback}=React;

// Network chunks can split both the five-byte header and the payload. Copy each
// fragmented payload into one bounded allocation; complete frames use a view.
function videoPackets(){
  const header=new Uint8Array(5), view=new DataView(header.buffer);
  let used=0,frame=null,written=0;
  return function* feed(chunk){
    let i=0;
    while(i<chunk.length){
      if(used<5){
        const take=Math.min(5-used,chunk.length-i);
        header.set(chunk.subarray(i,i+take),used);used+=take;i+=take;
        if(used<5)return;
        const n=view.getUint32(0);
        if(n>8*1024*1024){yield null;return}
        if(n<=chunk.length-i){
          yield [header[4],chunk.subarray(i,i+n)];
          i+=n;used=0;continue;
        }
        frame=new Uint8Array(n);written=0;
      }
      const take=Math.min(frame.length-written,chunk.length-i);
      frame.set(chunk.subarray(i,i+take),written);written+=take;i+=take;
      if(written===frame.length){
        yield [header[4],frame];
        frame=null;used=0;
      }
    }
  };
}

/** Implementation identity and keyed Slot key (the package name). */
const MAAPILOT_ID=`dsh-maapilot`;
/** Tab kind: what `ctx.sidebarRight.openTab('maapilot')` names. */
const MAAPILOT_KIND=`maapilot`;
const TITLE=`游戏画面`;
/** Backend data (proxied) and the Node half's own answers, both under DSH's own origin. */
const API=`/maapilot/api/`;
const DSH=`/maapilot/_dsh/`;
const POLL_MS=2000;
const SCHED_MS=30000;
const PANELS_MS=15000;
/** /api/events (push) gone or refused: poll instead, and try the push again this much later. */
const PUSH_RETRY_MS=30000;
/** The backend sends something (data or a `ping` event) at least every 15 s: silent for this long → reconnect. */
const PUSH_SILENT_MS=45000;
/** Re-render this often while visible, so texts worked out from the clock stay right when no data arrives. */
const CLOCK_MS=30000;
/** Below the 16:9 screen at full width, at least this much height left → panels under it (`stack`). */
const INFO_MIN=160;
/** Beside a screen as tall as the tab, at least this much width left → panels to its right (`side`). */
const SIDE_MIN=240;
/** Otherwise shrink the screen to leave INFO_MIN for the panels, as long as it stays at least this tall (`shrink`). */
const SCREEN_MIN_H=110;
const FETCH={cache:`no-store`,credentials:`same-origin`};

const P=`dsh-maapilot-`;
const cx=(...names)=>names.filter(Boolean).map(n=>P+n).join(` `);

const STYLE_ID=`dsh-maapilot-style`;
const CSS=`.dsh-maapilot-root{position:relative;display:flex;flex-direction:column;flex:auto;width:100%;height:100%;min-width:0;min-height:0;overflow:hidden;background:#000;color:var(--dsw-alias-label-primary);font:var(--dsw-font-xs-13)}
.dsh-maapilot-root.dsh-maapilot-with{background:var(--dsw-alias-bg-base)}
.dsh-maapilot-root.dsh-maapilot-side{flex-direction:row}
.dsh-maapilot-side .dsh-maapilot-info{flex:none;width:clamp(240px,38%,420px)}
.dsh-maapilot-shrink .dsh-maapilot-wrap{flex:none;height:calc(100% - ${INFO_MIN}px)}
.dsh-maapilot-wrap{flex:auto;width:100%;min-height:0;container-type:size;display:flex;justify-content:center;align-items:center}
.dsh-maapilot-tall .dsh-maapilot-wrap{flex:none;container-type:normal}
.dsh-maapilot-screen{position:relative;overflow:hidden;background:#000;aspect-ratio:16/9;width:min(100cqw,100cqh*16/9)}
.dsh-maapilot-tall .dsh-maapilot-screen{width:100%}
.dsh-maapilot-screen img,.dsh-maapilot-screen canvas{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:block}
.dsh-maapilot-msg{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:12px;text-align:center;color:#9aa3b2;font-size:13px}
.dsh-maapilot-msg.dsh-maapilot-warn{background:rgba(0,0,0,.7);color:#e6ebf5}
.dsh-maapilot-msg.dsh-maapilot-over{background:rgba(0,0,0,.55);text-shadow:0 1px 3px rgba(0,0,0,.8)}
.dsh-maapilot-src,.dsh-maapilot-estat{position:absolute;font-size:11px;line-height:1.5;padding:1px 6px;border-radius:6px;background:rgba(11,15,23,.7);color:#e6ebf5;max-width:calc(100% - 12px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-src{right:6px;bottom:6px;color:#9aa3b2}
.dsh-maapilot-estat{left:6px;top:6px}
.dsh-maapilot-info{display:flex;flex-direction:column;gap:8px;flex:1;min-height:0;padding:8px;overflow-y:auto;scrollbar-width:thin}
.dsh-maapilot-panel{flex:none;min-width:0;overflow-wrap:anywhere;background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:var(--dsw-radius-sm);padding:8px 12px;font-size:12px;line-height:1.5}
.dsh-maapilot-panel h3{margin:0 0 4px;font-size:12px;font-weight:500;color:var(--dsw-alias-label-tertiary);display:flex;align-items:center;gap:8px}
.dsh-maapilot-panel.dsh-maapilot-folded h3{margin:0}
.dsh-maapilot-head{flex:auto;min-width:0;display:flex;align-items:center;gap:4px;cursor:pointer;user-select:none;border-radius:4px;outline:none}
.dsh-maapilot-head:hover,.dsh-maapilot-head:focus-visible{color:var(--dsw-alias-label-primary)}
.dsh-maapilot-head span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-chev{flex:none;transition:transform .15s}
.dsh-maapilot-grip{flex:none;display:flex;align-items:center;margin-left:-6px;padding:2px;border-radius:4px;cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;color:var(--dsw-alias-label-tertiary);opacity:.55}
.dsh-maapilot-grip:hover{opacity:1;color:var(--dsw-alias-label-primary)}
.dsh-maapilot-dragging,.dsh-maapilot-dragging *{cursor:grabbing!important;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
.dsh-maapilot-panel.dsh-maapilot-lifted{box-shadow:0 10px 28px rgba(0,0,0,.45);border-color:var(--dsw-alias-border-l1,var(--dsw-alias-border-l2))}
.dsh-maapilot-folded .dsh-maapilot-chev{transform:rotate(-90deg)}
.dsh-maapilot-sum{color:var(--dsw-alias-label-tertiary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-left:16px}
.dsh-maapilot-menuwrap{position:relative;flex:none;display:flex}
.dsh-maapilot-more{cursor:pointer;font:inherit;font-size:13px;line-height:1;padding:2px 6px;border:0;border-radius:4px;background:none;color:var(--dsw-alias-label-tertiary)}
.dsh-maapilot-more:hover,.dsh-maapilot-more[aria-expanded=true]{background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary)}
.dsh-maapilot-menu{position:absolute;right:0;top:calc(100% + 4px);z-index:10;min-width:96px;max-width:min(220px,calc(100vw - 32px));display:flex;flex-direction:column;padding:4px;background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:var(--dsw-radius-sm);box-shadow:0 6px 20px rgba(0,0,0,.35)}
.dsh-maapilot-menu.dsh-maapilot-left{left:0;right:auto}
.dsh-maapilot-menu button{text-align:left;cursor:pointer;font:inherit;font-size:12px;font-weight:400;line-height:1.5;padding:3px 8px;border:0;border-radius:4px;background:none;color:var(--dsw-alias-label-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-menu button:hover:not(:disabled){background:var(--dsw-alias-bg-base)}
.dsh-maapilot-menu button:disabled{color:var(--dsw-alias-label-tertiary);cursor:default}
.dsh-maapilot-menu hr{border:0;border-top:.5px solid var(--dsw-alias-border-l2);margin:4px 2px}
.dsh-maapilot-addwrap{flex:none;align-self:flex-start}
.dsh-maapilot-kv{display:grid;grid-template-columns:minmax(0,1fr) fit-content(65%);gap:8px;align-items:baseline;padding:2px 0}
.dsh-maapilot-kv>span:first-child{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dsh-maapilot-kv>span:last-child{text-align:right}
.dsh-maapilot-panel h3 .dsh-maapilot-ask{flex:none;white-space:nowrap}
.dsh-maapilot-muted{color:var(--dsw-alias-label-tertiary)}
.dsh-maapilot-goal{padding:6px 0;border-top:.5px solid var(--dsw-alias-border-l2)}
h3+.dsh-maapilot-goal{border-top:0}
.dsh-maapilot-goal-t{font-weight:600}
.dsh-maapilot-item{display:grid;grid-template-columns:14px 1fr auto;gap:8px;align-items:baseline;padding:5px 0}
.dsh-maapilot-dot{width:8px;height:8px;border-radius:50%;display:inline-block;background:#22c55e}
.dsh-maapilot-dot.dsh-maapilot-err{background:#ef4444}
.dsh-maapilot-dot.dsh-maapilot-run{background:#eab308;animation:dsh-maapilot-pulse 1.2s infinite}
@keyframes dsh-maapilot-pulse{50%{opacity:.35}}
.dsh-maapilot-cmd{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-cmd .dsh-maapilot-a{color:var(--dsw-alias-label-tertiary)}
.dsh-maapilot-code{color:#ef4444;margin-left:6px}
.dsh-maapilot-when{color:var(--dsw-alias-label-tertiary);white-space:nowrap}
.dsh-maapilot-day{color:var(--dsw-alias-label-tertiary);padding:10px 0 2px}
.dsh-maapilot-ask,.dsh-maapilot-msg button{cursor:pointer;font:inherit;font-size:12px;line-height:1.4;padding:1px 8px;border-radius:var(--dsw-radius-sm);border:.5px solid var(--dsw-alias-border-l2);background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary)}
.dsh-maapilot-msg button{padding:4px 12px;background:var(--dsw-alias-bg-layer-1)}
.dsh-maapilot-ask:hover{border-color:var(--dsw-alias-label-tertiary)}
.dsh-maapilot-asks{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.dsh-maapilot-alerts{flex:none;display:flex;flex-direction:column;gap:6px}
.dsh-maapilot-alert{display:flex;align-items:center;gap:8px;padding:6px 10px;border-radius:var(--dsw-radius-sm);border:.5px solid rgba(239,68,68,.55);background:rgba(239,68,68,.12);font-size:12px;line-height:1.5;text-align:left;font-family:inherit;color:var(--dsw-alias-label-primary)}
.dsh-maapilot-alert.dsh-maapilot-click:hover{background:rgba(239,68,68,.2)}
.dsh-maapilot-alert::before{content:"";flex:none;width:8px;height:8px;border-radius:50%;background:#ef4444}
.dsh-maapilot-alert.dsh-maapilot-alert-info{border-color:var(--dsw-alias-border-l2);background:var(--dsw-alias-bg-l1,transparent)}
.dsh-maapilot-alert.dsh-maapilot-alert-info.dsh-maapilot-click:hover{background:var(--dsw-alias-border-l2)}
.dsh-maapilot-alert.dsh-maapilot-alert-info::before{background:var(--dsw-alias-label-tertiary)}
.dsh-maapilot-achip{position:absolute;right:6px;top:6px;font-size:11px;line-height:1.5;padding:1px 8px;border-radius:6px;border:0;background:rgba(220,38,38,.85);color:#fff;font-family:inherit;max-width:calc(100% - 12px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-achip.dsh-maapilot-click:hover{background:rgba(220,38,38,1)}
.dsh-maapilot-goal-h{display:flex;align-items:baseline;gap:8px}
.dsh-maapilot-goal-h .dsh-maapilot-goal-t{flex:auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dsh-maapilot-pct{flex:none;color:var(--dsw-alias-label-tertiary);font-variant-numeric:tabular-nums}
.dsh-maapilot-bar{height:4px;border-radius:2px;background:var(--dsw-alias-border-l2);margin:4px 0 3px;overflow:hidden}
.dsh-maapilot-bar>i{display:block;height:100%;border-radius:2px;background:var(--dsw-alias-brand,#4d6bfe)}
.dsh-maapilot-click{cursor:pointer;border-radius:4px}
.dsh-maapilot-click:hover{background:var(--dsw-alias-bg-base)}
.dsh-maapilot-root{-webkit-tap-highlight-color:transparent}
.dsh-maapilot-info{overscroll-behavior:contain}
@media (pointer:coarse){
.dsh-maapilot-panel h3{min-height:36px}
.dsh-maapilot-grip{min-width:36px;min-height:36px;justify-content:center;margin-left:-10px;margin-right:-6px;opacity:.8}
.dsh-maapilot-head{min-height:36px}
.dsh-maapilot-more{min-width:36px;min-height:36px;font-size:16px;margin-right:-6px}
.dsh-maapilot-menu{min-width:128px}
.dsh-maapilot-menu button{font-size:14px;padding:8px 12px;min-height:38px}
.dsh-maapilot-ask,.dsh-maapilot-msg button{min-height:36px;padding:6px 12px;font-size:13px}
.dsh-maapilot-asks{gap:8px}
.dsh-maapilot-alert{min-height:40px}
.dsh-maapilot-achip{padding:7px 12px;font-size:12px}
.dsh-maapilot-goal.dsh-maapilot-click,.dsh-maapilot-item.dsh-maapilot-click,.dsh-maapilot-muted.dsh-maapilot-click{padding-top:9px;padding-bottom:9px}
}`;

function ensureStyle(){
  if(typeof document===`undefined`||document.getElementById(STYLE_ID)!==null)return()=>{};
  const el=document.createElement(`style`);el.id=STYLE_ID;el.textContent=CSS;document.head.appendChild(el);
  return()=>{el.remove()};
}

const DRAFT_MAX=500;

/**
 * Put text into this Session's composer through the tab's standard `inputActions` (never sends it). An empty draft is
 * replaced; a plain-text draft gets the text on a new line; a draft with reference chips or a busy composer is left alone.
 * Focus goes to the composer through the conversation's per-Session input when DSH exposes it.
 * @returns whether the draft took the text.
 */
function fillDraft(ctx,sessionId,inputActions,input,text){
  if(!inputActions||typeof inputActions.setDraft!==`function`)return false;
  if(input&&input.phase!==`plain`)return false;
  const draft=input?String(input.draft||``):``;
  if(draft.trim()===``)inputActions.setDraft(text);
  else if(input.occurrences&&input.occurrences.length>0)return false;
  else inputActions.setDraft(draft.replace(/\s+$/,``)+`\n`+text);
  try{
    const sessions=ctx.get(`sessions`);
    const binding=sessions&&typeof sessions.binding===`function`?sessions.binding(sessionId):void 0;
    const conversation=binding?binding.ctx.get(`conversation`):void 0;
    if(conversation&&conversation.input)conversation.input.for(binding.ctx).focus();
  }catch{}
  return true;
}

// ---- Texts. Player-facing only: no command lines, flags, error codes or internal names on the panel.
const NAMES={
  "daily run":`日常`,"maa fight":`作战`,"maa copilot":`按作业作战`,"maa award":`领取奖励`,"maa infrast":`基建换班`,
  "maa recruit":`公开招募`,"maa mall":`信用商店`,"maa startup":`启动游戏`,"maa closedown":`关闭游戏`,"maa annihilation":`剿灭作战`,
  "screen shot":`截图`,"screen ocr":`识别文字`,"input tap":`点击`,"input seq":`连续操作`,"input swipe":`滑动`,"input drag":`拖动`,
  "input home":`回到首页`,"input back":`返回`,"input text":`输入文字`,
  "state box":`同步干员`,"state depot":`同步仓库`,"state sanity":`查看理智`,"state op":`同步干员练度`,"state skland":`同步森空岛数据`,
  "op upgrade":`升级干员`,"op progress":`干员培养`,"op mastery":`技能专精`,"craft":`加工站合成`,
  "guard check":`资源核对`,"guard snapshot":`资源记录`,"doctor":`环境检查`,"calc need":`计算材料`,"calc stages":`计算关卡`,
  "data stage":`查询关卡`,"goals add":`新增目标`,"goals update":`更新目标`,"goals remove":`移除目标`,"goals move":`调整目标`,
  "copilot find":`查找作业`,"copilot show":`查看作业`,
};
// Commands not listed above: a name for their group, else a generic one (never the raw command).
const GROUPS={input:`界面操作`,screen:`查看画面`,goals:`目标`,feedback:`提交反馈`,news:`官方公告`,
  update:`版本更新`,game:`游戏更新`,maa:`游戏任务`,state:`同步数据`,op:`干员培养`,copilot:`作业`,calc:`计算`,data:`查询数据`};
const label=c=>c?NAMES[c]||GROUPS[String(c).split(` `)[0]]||`其他操作`:``;
// The one parameter worth showing (stage, operator, item…): the positional text before any --flag, for these commands only.
const KEY_ARG=new Set([`maa fight`,`op upgrade`,`op progress`,`op mastery`,`state op`,`craft`,`data stage`,`calc need`,`goals add`,`goals update`,`goals remove`]);
const keyArg=c=>{
  if(!KEY_ARG.has(c.command))return ``;
  const a=String(c.args||``).split(/(?:^|\s)--/)[0].trim();
  return a.length>20?a.slice(0,20)+`…`:a;
};
const STEPS={
  preflight:`准备`,startup:`启动游戏`,recruit:`公开招募`,infrast:`基建换班`,mall:`信用商店`,annihilation:`剿灭作战`,
  award:`领取奖励`,"box:skland":`同步干员练度`,"farm:sanity":`消耗理智`,guard:`资源核对`,goals:`推进目标`,
};
/** One tooltip for everything that can be clicked to put a question into the composer. */
const ASK_HINT=`点击在输入框中生成提问`;
const stepName=s=>STEPS[s]||``;
const pad=n=>String(n).padStart(2,`0`);
const hm=iso=>{const d=new Date(iso);return isNaN(d)?``:`${pad(d.getHours())}:${pad(d.getMinutes())}`};
const dayOf=iso=>{const d=new Date(iso);return isNaN(d)?``:`${d.getMonth()+1} 月 ${d.getDate()} 日`};
const since=(iso,now)=>{
  const s=Math.max(0,Math.round(((now==null?Date.now():now)-new Date(iso))/1000));
  return s>=3600?`${Math.floor(s/3600)}:${pad(Math.floor(s/60)%60)}:${pad(s%60)}`:`${Math.floor(s/60)}:${pad(s%60)}`;
};
const dur=s=>s==null?``:s>=60?`${Math.floor(s/60)} 分 ${Math.round(s%60)} 秒`:`${s} 秒`;
const WEEK=[``,`一`,`二`,`三`,`四`,`五`,`六`,`日`];

/** DSH's scheduled dailies (the Node half's /_dsh/schedules) → {text, next}; null when DSH can't list them. */
function scheduleSummary(sched){
  if(!sched||!sched.available)return null;
  const items=Array.isArray(sched.items)?sched.items:[];
  if(!items.length)return{text:`未设置定时`,muted:true};
  const on=items.filter(t=>t.status===`active`);
  if(!on.length)return{text:`定时已暂停`,muted:true};
  // DSH stores a schedule as daily / weekly, or as an iCalendar rule (DTSTART…T044000 + RRULE:FREQ=DAILY|WEEKLY;BYDAY=…).
  const BYDAY={MO:1,TU:2,WE:3,TH:4,FR:5,SA:6,SU:7};
  const shape=t=>{
    if(t.kind===`daily`||t.kind===`weekly`)return{freq:t.kind,time:t.time,days:t.weekdays||[]};
    const e=String(t.expression||``),m=e.match(/DTSTART[^:]*:\d{8}T(\d\d)(\d\d)/),f=e.match(/FREQ=(DAILY|WEEKLY)/);
    const days=((e.match(/BYDAY=([A-Z,]+)/)||[])[1]||``).split(`,`).map(d=>BYDAY[d]).filter(Boolean);
    return m&&f?{freq:f[1].toLowerCase(),time:`${m[1]}:${m[2]}`,days}:{freq:`other`};
  };
  const shapes=on.map(shape);
  const daily=[...new Set(shapes.filter(x=>x.freq===`daily`).map(x=>x.time))].sort();
  const weekly=[...new Set(shapes.filter(x=>x.freq===`weekly`).map(x=>`每周${x.days.map(w=>WEEK[w]||w).join(`、`)} ${x.time}`))];
  const when=[daily.length?`每天 ${daily.join(`、`)}`:``,...weekly,shapes.some(x=>x.freq===`other`)?`其他定时`:``]
    .filter(Boolean).join(`；`);
  const next=on.map(t=>t.next).filter(Boolean).sort()[0];
  return{text:`${when} 自动运行`,next:next?`下次：${dayOf(next)} ${hm(next)}`:null};
}
function scheduleLines(sched){
  const s=scheduleSummary(sched);
  if(!s)return null;
  return h(React.Fragment,null,h(`div`,{className:s.muted?cx(`muted`):void 0},s.text),
    s.next?h(`div`,{className:cx(`muted`)},s.next):null);
}

// ---- Panel layout (per device, in localStorage; nothing is written to the backend) and the newer panels' contents.
// Ids: the built-in ones below and `custom:<id>` for panels from /api/panels' `custom`.
const LAYOUT_KEY=`dsh-maapilot.layout.v1`;
const BUILTIN_IDS=[`daily`,`goals`,`commands`,`sanity`,`events`];
const DEFAULT_ORDER=[`daily`,`goals`,`commands`];
const PANEL_NAMES={daily:`日常`,goals:`进行中的目标`,commands:`最近操作`,sanity:`理智与剿灭`,events:`官方活动`};
const NO_DATA=`暂无数据`;
const LOADING=`加载中…`;
const strList=a=>Array.isArray(a)?[...new Set(a.filter(x=>typeof x===`string`&&x!==``))]:null;
/** Stored layout `{order, collapsed, removed}` from localStorage's text; anything unreadable falls back to the defaults. */
function parseLayout(raw){
  let o=null;
  try{o=raw?JSON.parse(raw):null}catch{}
  if(!o||typeof o!==`object`||Array.isArray(o))o={};
  const collapsed={};
  if(o.collapsed&&typeof o.collapsed===`object`&&!Array.isArray(o.collapsed))
    for(const k of Object.keys(o.collapsed))if(o.collapsed[k]===true)collapsed[k]=true;
  return{order:strList(o.order)||DEFAULT_ORDER.slice(),collapsed,removed:(strList(o.removed)||[]).filter(x=>x.startsWith(`custom:`))};
}
function readLayout(){try{return parseLayout(window.localStorage.getItem(LAYOUT_KEY))}catch{return parseLayout(null)}}
function writeLayout(l){try{window.localStorage.setItem(LAYOUT_KEY,JSON.stringify(l))}catch{}}
/** Stored order plus custom panels new to this device (neither stored nor removed here), appended. Unknown ids are kept. */
function fullOrder(layout,customIds){
  const o=layout.order.slice();
  for(const id of customIds)if(!o.includes(id)&&!layout.removed.includes(id))o.push(id);
  return o;
}
/** The panels to draw, in order: unknown / missing ids skipped. */
function shownIds(layout,customIds){
  const known=new Set([...BUILTIN_IDS,...customIds]);
  return fullOrder(layout,customIds).filter(id=>known.has(id));
}
/** Swap a shown panel with its shown neighbour (dir -1 up, +1 down); ids not shown keep their place. */
function movePanel(layout,customIds,id,dir){
  const full=fullOrder(layout,customIds),shown=shownIds(layout,customIds);
  const i=shown.indexOf(id),j=i+dir;
  if(i<0||j<0||j>=shown.length)return layout;
  const a=full.indexOf(id),b=full.indexOf(shown[j]);
  full[a]=shown[j];full[b]=id;
  return Object.assign({},layout,{order:full});
}
/** Put a shown panel right before another shown panel (beforeId), or after the last shown one (beforeId null). */
function placePanel(layout,customIds,id,beforeId){
  const shown=shownIds(layout,customIds);
  if(!shown.includes(id)||id===beforeId)return layout;
  const full=fullOrder(layout,customIds).filter(x=>x!==id);
  const rest=shown.filter(x=>x!==id);
  const at=beforeId&&rest.includes(beforeId)?full.indexOf(beforeId):rest.length?full.indexOf(rest[rest.length-1])+1:full.length;
  full.splice(at,0,id);
  const same=full.length===layout.order.length&&full.every((x,k)=>x===layout.order[k]);
  return same?layout:Object.assign({},layout,{order:full});
}
function removePanel(layout,customIds,id){
  const collapsed=Object.assign({},layout.collapsed);delete collapsed[id];
  const removed=id.startsWith(`custom:`)&&!layout.removed.includes(id)?layout.removed.concat([id]):layout.removed;
  return{order:fullOrder(layout,customIds).filter(x=>x!==id),collapsed,removed};
}
function addPanel(layout,customIds,id){
  const order=fullOrder(layout,customIds).filter(x=>x!==id);order.push(id);
  return Object.assign({},layout,{order,removed:layout.removed.filter(x=>x!==id)});
}
/** Forget custom panels the backend no longer has (deleted with `panel remove`): out of `removed` and `order`. */
function pruneLayout(layout,customIds){
  const has=new Set(customIds),keep=id=>!id.startsWith(`custom:`)||has.has(id);
  const order=layout.order.filter(keep),removed=layout.removed.filter(keep);
  if(order.length===layout.order.length&&removed.length===layout.removed.length)return layout;
  const collapsed={};for(const k of Object.keys(layout.collapsed))if(keep(k))collapsed[k]=true;
  return{order,collapsed,removed};
}
/** Where the panels go for a tab of w × h: under a full-width screen, beside a full-height one, under a shrunk one, or nowhere. */
function layoutMode(w,h){
  if(!(w>0&&h>0))return`screen`;
  if(h-w*9/16>=INFO_MIN)return`stack`;
  if(w-h*16/9>=SIDE_MIN)return`side`;
  if(h-INFO_MIN>=SCREEN_MIN_H)return`shrink`;
  return`screen`;
}
/** Goal progress in percent (null when the snapshot can't tell). */
const goalPct=p=>p&&typeof p.done===`number`&&typeof p.total===`number`&&p.total>0?Math.max(0,Math.min(100,Math.round(p.done/p.total*100))):null;
/** The muted line under a goal: status, time left, what is still missing, whether the depot covers the materials. */
function goalLine(g){
  const p=g.progress||{};
  return[g.status||``,g.days_left!=null?`还剩 ${g.days_left} 天`:``,p.gap||``,p.unknown?`${p.unknown}还没读到`:``,
    p.materials_short==null?``:p.materials_short?`材料还差 ${p.materials_short} 种`:`材料已备齐`].filter(Boolean).join(` · `);
}
function toggleFolded(layout,id){
  const collapsed=Object.assign({},layout.collapsed);
  if(collapsed[id])delete collapsed[id];else collapsed[id]=true;
  return Object.assign({},layout,{collapsed});
}
/** /api/panels answer, or null when it does not look like one. Custom panels without a usable id are dropped. */
function cleanPanels(d){
  if(!d||typeof d!==`object`||!d.builtin||typeof d.builtin!==`object`||!Array.isArray(d.custom))return null;
  const custom=d.custom.filter(c=>c&&typeof c.id===`string`&&c.id!==``).map(c=>({
    id:c.id,title:typeof c.title===`string`&&c.title?c.title:`自定义面板`,
    rows:Array.isArray(c.rows)?c.rows.filter(r=>r&&typeof r===`object`).map(r=>({label:String(r.label??``),value:r.value==null?null:String(r.value)})):[],
    ask:typeof c.ask===`string`&&c.ask.trim()?c.ask:null,
  }));
  return{builtin:d.builtin,custom};
}
/** 今天 / 明天 / 昨天 / 12 月 14 日 (the backend's custom rows say days the same way). */
const dayWord=(iso,now)=>{const a=new Date(iso),b=new Date(now);if(isNaN(a))return``;
  const n=Math.round((new Date(a.getFullYear(),a.getMonth(),a.getDate())-new Date(b.getFullYear(),b.getMonth(),b.getDate()))/864e5);
  return n===0?`今天`:n===1?`明天`:n===-1?`昨天`:dayOf(iso)};
/** The caption on a picture that stopped updating: "画面停在 14:32", "画面停在 昨天 23:58", "画面停在 12 月 11 日 23:58". */
const frozenText=(at,now)=>{const t=hm(at),d=dayWord(at,now);return t?`画面停在 ${d&&d!==`今天`?d+` `:``}${t}`:``};
/** The backend's clock minus this device's, in ms; 0 when the answer has no usable time or they agree within 2 s. */
const clockSkew=(serverNow,localNow)=>{const t=new Date(serverNow).getTime(),d=t-localNow;return isNaN(t)||Math.abs(d)<2000?0:d};
/** What to keep open: the push (/api/events) whenever visible; the polls only while the push is not delivering,
 *  and /api/panels only when panels are drawn. */
const feedPlan=(visible,push,withPanels)=>({events:!!visible,state:!!visible&&!push,panels:!!visible&&!push&&!!withPanels});
/** The JSON object in a pushed event's data, or null. */
const sseJson=text=>{try{const d=JSON.parse(text);return d&&typeof d===`object`&&!Array.isArray(d)?d:null}catch{return null}};
/** The backend is showing the emulator itself (or the demo pictures), not an old screenshot file or nothing. */
const liveSource=source=>source===`live`||source===`demo`;
/**
 * Fetch the next screenshot? `frame` is what the screen holds: {at: when the last real picture arrived (0: never), from: `shot`|`video`}.
 * Before any real picture: yes (show whatever the backend has). After one: only while the backend sees the emulator, and
 * after video only once the backend's own screenshot (`shotAt`, ms on this device's clock) is as new as the last video frame,
 * so the last picture stays when the emulator goes away.
 */
const shotWanted=(source,frame,shotAt)=>!frame.at||liveSource(source)&&(frame.from!==`video`||shotAt>frame.at-3000);
const isToday=iso=>dayOf(iso)!==``&&dayOf(iso)===dayOf(Date.now());
/** "14:32" today, else "12 月 11 日 14:32". */
const whenShort=iso=>isToday(iso)?hm(iso):[dayOf(iso),hm(iso)].filter(Boolean).join(` `);
const past=(iso,now)=>{const t=new Date(iso).getTime();return !isNaN(t)&&t<=now};
/** Events still going or upcoming, soonest first (the list may be a little stale). */
const liveEvents=(ev,now)=>(ev&&Array.isArray(ev.items)?ev.items:[]).filter(it=>it&&!(it.end&&past(it.end,now))).slice(0,6);
const eventWhen=(it,now)=>{
  const s=!it.start||past(it.start,now)?(it.end?`进行中 · 到 ${dayOf(it.end)} ${hm(it.end)}`:`进行中`):`${dayOf(it.start)} ${hm(it.start)} 开始`;
  return(it.kind===`maintenance`?`维护 · `:``)+s;
};
/** Sanity now, projected from the snapshot (+1 per 6 min up to max). */
const sanityEst=(s,now)=>{
  const t=new Date(s.at).getTime(),cur=Number(s.current)||0,max=Number(s.max)||0;
  return isNaN(t)||cur>=max?cur:Math.min(max,cur+Math.max(0,Math.floor((now-t)/360000)));
};
/** "约 95 / 210" (projected), or "210 / 210". */
const sanityNow=(s,now)=>{const e=sanityEst(s,now);return(e>s.current&&e<s.max?`约 `:``)+`${e} / ${s.max}`};
const annText=a=>`本周 ${a.orundum} / ${a.cap} 合成玉`+(a.capped?`（已满）`:``);
const rowText=r=>`${r.label}：${r.value==null?NO_DATA:r.value}`;

/** One line for a collapsed panel. `st` is /api/state (null before the first answer), `pn` is /api/panels (undefined while loading). */
function panelSummary(id,st,pn,now){
  if(BUILTIN_IDS.slice(0,3).includes(id)&&!st)return LOADING;
  if(id===`daily`){
    const d=st.daily||{};
    if(d.running)return`运行中`+(stepName(d.running.step)?` · ${stepName(d.running.step)}`:``);
    if(d.open)return`等待收尾`;
    const ld=d.last;
    if(ld&&ld.at)return`上次 ${whenShort(ld.at)} · ${ld.ok?`全部完成`:ld.failed?`${ld.failed} 项未完成`:`未完成`}`;
    return`还没有运行记录`;
  }
  if(id===`goals`){
    const n=Array.isArray(st.goals)?st.goals.length:0;
    return n?`${n} 个进行中`:`没有进行中的目标`;
  }
  if(id===`commands`){
    const r=st.running;
    if(r&&label(r.job||r.owner))return`${label(r.job||r.owner)} · 进行中`;
    const c=Array.isArray(st.commands)?st.commands[0]:null;
    if(!c)return`暂无记录`;
    const key=keyArg(c);
    return`${label(c.command)}${key?` `+key:``}${c.ok===false?` · 失败`:``} · ${whenShort(c.at)}`;
  }
  if(pn===void 0)return LOADING;
  const b=pn&&pn.builtin||{};
  if(id===`sanity`){
    const s=b.sanity;
    if(!s)return NO_DATA;
    return`理智 ${sanityNow(s,now)}`+(s.annihilation?` · 剿灭 ${s.annihilation.orundum} / ${s.annihilation.cap}`:``);
  }
  if(id===`events`){
    const items=liveEvents(b.events,now);
    if(!items.length)return NO_DATA;
    return(items[0].kind===`maintenance`?`维护 · `:``)+items[0].title+(items.length>1?` 等 ${items.length} 项`:``);
  }
  const c=(pn&&pn.custom||[]).find(x=>`custom:${x.id}`===id);
  return c&&c.rows.length?rowText(c.rows[0]):NO_DATA;
}

const noData=()=>h(`div`,{className:cx(`muted`)},NO_DATA);
function sanityBody(s,now){
  if(!s)return noData();
  const rows=[h(`div`,{key:`s`},`理智 ${sanityNow(s,now)}`)];
  if(sanityEst(s,now)>=s.max||s.full_at&&past(s.full_at,now))rows.push(h(`div`,{key:`f`,className:cx(`muted`)},`已回满`));
  else if(s.full_at)rows.push(h(`div`,{key:`f`,className:cx(`muted`)},`预计${dayWord(s.full_at,now)} ${hm(s.full_at)} 回满`));
  const a=s.annihilation;
  rows.push(h(`div`,{key:`a`},`剿灭：`,a?annText(a):h(`span`,{className:cx(`muted`)},NO_DATA)));
  if(s.at)rows.push(h(`div`,{key:`t`,className:cx(`muted`)},`记录于 ${whenShort(s.at)}`));
  return rows;
}
function eventsBody(ev,now){
  const items=liveEvents(ev,now);
  if(!items.length)return noData();
  return items.map((it,i)=>h(`div`,{key:i,className:cx(`goal`)},
    h(`div`,{className:cx(`goal-t`)},String(it.title||``)),h(`div`,{className:cx(`muted`)},eventWhen(it,now))));
}
function customRows(c){
  if(!c.rows.length)return noData();
  return c.rows.map((r,i)=>h(`div`,{key:i,className:cx(`kv`)},h(`span`,{className:cx(`muted`)},r.label),
    h(`span`,{className:r.value==null?cx(`muted`):void 0},r.value==null?NO_DATA:r.value)));
}
const Grip=()=>h(`svg`,{width:10,height:12,viewBox:`0 0 10 12`,"aria-hidden":true},
  [2,6,10].flatMap(y=>[3,7].map(x=>h(`circle`,{key:`${x}-${y}`,cx:x,cy:y,r:1,fill:`currentColor`}))));
const Chevron=()=>h(`svg`,{width:12,height:12,viewBox:`0 0 12 12`,fill:`none`,"aria-hidden":true,className:cx(`chev`)},
  h(`path`,{d:`M3 4.5l3 3 3-3`,stroke:`currentColor`,strokeWidth:1.3,strokeLinecap:`round`,strokeLinejoin:`round`}));
// ---- end of panel helpers

// ---- H.264 from /api/stream: [4-byte length][1-byte kind: 0 config, 1 key frame, 2 delta][Annex B], decoded by WebCodecs.
const hex2=b=>b.toString(16).padStart(2,`0`);
const join=arr=>{const o=new Uint8Array(arr.reduce((a,x)=>a+x.length,0));let i=0;for(const x of arr){o.set(x,i);i+=x.length}return o};
/** The SPS NAL inside a config frame (Annex B): the codec string and resolution come from it. */
function findSps(d){
  for(let i=0;i+4<d.length;i++){
    if(d[i]===0&&d[i+1]===0&&d[i+2]===1&&(d[i+3]&0x1f)===7)return d.subarray(i+3,i+3+20);
  }
  return null;
}

/** Tab body: the 16:9 screen and, room permitting, the panels (under it, beside it, or under a shrunk screen: layoutMode). */
function MaaPilotBody({ctx,sessionId,inputActions,useInput}){
  const input=typeof useInput===`function`?useInput(s=>s):void 0;   // latest draft and phase, read when a button is clicked
  const live=useRef({});
  live.current={inputActions,input};
  const canDraft=!!(inputActions&&typeof inputActions.setDraft===`function`);
  const ask=useCallback(text=>{
    if(text)fillDraft(ctx,sessionId,live.current.inputActions,live.current.input,String(text).slice(0,DRAFT_MAX));
  },[ctx,sessionId]);

  const rootRef=useRef(null);
  const canvasRef=useRef(null);
  const [st,setSt]=useState(null);              // last /api/state answer (kept while the backend is away)
  const [backend,setBackend]=useState(null);    // null while /api/state answers; else the Node half's /_dsh/backend
  const [mode,setMode]=useState(`screen`);      // where the panels go: stack / side / shrink / screen (none)
  const withPanels=mode!==`screen`;
  const [visible,setVisible]=useState(()=>typeof document===`undefined`||document.visibilityState!==`hidden`);
  const [sched,setSched]=useState({available:false,items:[]});
  const [shotUrl,setShotUrl]=useState(null);
  const [videoOn,setVideoOn]=useState(false);
  const [attempt,setAttempt]=useState(0);
  const [tick,setTick]=useState(0);
  const [push,setPush]=useState(false);         // true while /api/events delivers: then nothing is polled
  const [pushTry,setPushTry]=useState(0);
  const feed0=feedPlan(visible,push,withPanels);
  const clock=useRef(0);                        // the backend's clock minus this device's (ms): timers count on the backend's
  const scr=useRef({});                         // latest st.screen, for the screenshot loop
  const pic=useRef(null);                       // the picture on the screen: {at, from} (see shotWanted)
  if(pic.current===null)pic.current={at:0,from:``};
  const gotState=useCallback(d=>{clock.current=clockSkew(d.now,Date.now());setSt(d);setBackend(null)},[]);
  const rerender=useCallback(()=>setTick(n=>n+1),[]);
  const alive=useRef({mounted:true,visible});
  alive.current.visible=visible;
  const vid=useRef(null);
  if(vid.current===null)vid.current={can:typeof VideoDecoder===`function`,on:false,trying:false,retryAt:0,why:``,fps:0,frames:0,stop:null};
  if(!vid.current.can&&!vid.current.why)vid.current.why=`这个浏览器不能解码视频，用截图`;

  useEffect(()=>()=>{alive.current.mounted=false},[]);

  // Tall enough for the panels? Measured after layout settles (the sidebar is dragged wider / narrower).
  useEffect(()=>{
    const el=rootRef.current;
    if(!el)return;
    const fit=()=>{const r=el.getBoundingClientRect();setMode(layoutMode(r.width,r.height))};
    fit();
    if(typeof ResizeObserver!==`function`)return;
    const ro=new ResizeObserver(fit);ro.observe(el);
    return()=>ro.disconnect();
  },[]);

  // Hidden document: stop polling and the stream; visible again: resume.
  useEffect(()=>{
    if(typeof document===`undefined`)return;
    const on=()=>setVisible(document.visibilityState!==`hidden`);
    document.addEventListener(`visibilitychange`,on);
    return()=>document.removeEventListener(`visibilitychange`,on);
  },[]);

  // /api/state every 2 s while the push is not delivering; when it fails, ask the Node half why (starting / failed / not configured).
  useEffect(()=>{
    if(!feed0.state)return;
    let stop=false,timer=0,slow=0;
    const ctl=new AbortController();
    const opts=Object.assign({signal:ctl.signal},FETCH);
    const checkBackend=async quiet=>{
      let d=null;
      try{const r=await fetch(DSH+`backend`,opts);d=r.ok?await r.json():null}catch{}
      if(stop)return;
      if(!d||typeof d.state!==`string`)d={state:`plugin`};
      if(!quiet||d.state!==`up`)setBackend(d);
    };
    const step=async()=>{
      let ok=false;
      slow=setTimeout(()=>checkBackend(true),1500);   // a cold start holds this request up to 30 s: say why meanwhile
      try{
        const r=await fetch(API+`state`,opts);
        if(r.ok){const d=await r.json();if(!stop&&d&&typeof d===`object`)gotState(d);ok=true}
      }catch{}
      clearTimeout(slow);
      if(stop)return;
      if(!ok)await checkBackend(false);
      if(!stop)timer=setTimeout(step,POLL_MS);
    };
    step();
    return()=>{stop=true;ctl.abort();clearTimeout(timer);clearTimeout(slow)};
  },[feed0.state,attempt,gotState]);

  // DSH's scheduled dailies, every 30 s (only used next to the draft buttons).
  useEffect(()=>{
    if(!visible||!canDraft)return;
    let stop=false,timer=0;
    const ctl=new AbortController();
    const load=async()=>{
      let d=null;
      try{const r=await fetch(DSH+`schedules`,Object.assign({signal:ctl.signal},FETCH));d=r.ok?await r.json():null}catch{}
      if(stop)return;
      setSched({available:!!(d&&d.available),items:d&&Array.isArray(d.items)?d.items:[]});
      timer=setTimeout(load,SCHED_MS);
    };
    load();
    return()=>{stop=true;ctl.abort();clearTimeout(timer)};
  },[visible,canDraft]);

  // /api/panels (sanity, events, custom panels): when shown and every 15 s, while the push is not delivering;
  // a failed fetch keeps the last answer.
  const [pn,setPn]=useState(void 0);            // undefined while loading, null when there is none
  useEffect(()=>{
    if(!feed0.panels)return;
    let stop=false,timer=0;
    const ctl=new AbortController();
    const load=async()=>{
      let d=null;
      try{const r=await fetch(API+`panels`,Object.assign({signal:ctl.signal},FETCH));d=r.ok?cleanPanels(await r.json()):null}catch{}
      if(stop)return;
      setPn(p=>d||(p===void 0?null:p));
      timer=setTimeout(load,PANELS_MS);
    };
    load();
    return()=>{stop=true;ctl.abort();clearTimeout(timer)};
  },[feed0.panels,attempt]);

  // The push: /api/events sends `state` and `panels` when they change (same JSON as the two polls above). While it
  // delivers, nothing is polled. Refused or broken (an older backend has no such address): back to polling, and
  // try the push again 30 s later. Closed while the page is hidden.
  useEffect(()=>{
    if(!feed0.events||typeof EventSource!==`function`)return;
    let es=null,timer=0,dog=0,done=false;
    try{es=new EventSource(API+`events`)}catch{return}
    const fail=()=>{
      if(done)return;
      done=true;clearTimeout(dog);es.close();setPush(false);
      timer=setTimeout(()=>setPushTry(n=>n+1),PUSH_RETRY_MS);
    };
    const heard=()=>{clearTimeout(dog);dog=setTimeout(fail,PUSH_SILENT_MS)};
    heard();
    es.addEventListener(`state`,e=>{heard();const d=sseJson(e.data);if(d&&!done){gotState(d);setPush(true)}});
    es.addEventListener(`panels`,e=>{heard();const d=cleanPanels(sseJson(e.data));if(!done)setPn(p=>d||(p===void 0?null:p))});
    es.addEventListener(`ping`,heard);
    es.onerror=fail;
    return()=>{done=true;clearTimeout(timer);clearTimeout(dog);es.close();if(alive.current.mounted)setPush(false)};
  },[feed0.events,pushTry,attempt,gotState]);

  // Which panels, in what order, folded or not: this device only.
  const [layout,setLayout]=useState(readLayout);
  const changeLayout=useCallback(fn=>setLayout(l=>{const n=fn(l);if(n!==l)writeLayout(n);return n}),[]);
  useEffect(()=>{
    if(typeof window===`undefined`)return;
    const on=e=>{if(e.key===LAYOUT_KEY)setLayout(parseLayout(e.newValue))};   // changed in another window
    window.addEventListener(`storage`,on);
    return()=>window.removeEventListener(`storage`,on);
  },[]);
  // A fresh /api/panels answer: forget custom panels that were deleted (so the per-device lists don't grow forever).
  useEffect(()=>{
    if(pn&&Array.isArray(pn.custom))changeLayout(l=>pruneLayout(l,pn.custom.map(c=>`custom:${c.id}`)));
  },[pn,changeLayout]);
  // The open ⋯ / add menu (a panel id or `add`): closed by a click outside it or Escape.
  const [menu,setMenu]=useState(null);
  useEffect(()=>{
    if(!menu||typeof document===`undefined`)return;
    const down=e=>{
      const w=e.target&&e.target.closest?e.target.closest(`[data-dsh-maapilot-menu]`):null;
      if(!w||w.getAttribute(`data-dsh-maapilot-menu`)!==menu)setMenu(null);
    };
    const key=e=>{if(e.key===`Escape`)setMenu(null)};
    document.addEventListener(`pointerdown`,down,true);
    document.addEventListener(`keydown`,key);
    return()=>{document.removeEventListener(`pointerdown`,down,true);document.removeEventListener(`keydown`,key)};
  },[menu]);
  const menuRef=useCallback(el=>{if(el&&el.scrollIntoView)el.scrollIntoView({block:`nearest`})},[]);
  // Drag to reorder: press the grip and move. The lifted panel follows the pointer; the others slide aside to show
  // where it will land; on release it glides into that slot and the new order is saved.
  const infoRef=useRef(null);
  const [drag,setDrag]=useState(null);   // {id, from, to, dy, shift:{id:px}, settling} while dragging

  // Screenshot about every second while the video is off; a failed fetch keeps the last picture, and so does an
  // emulator that went away (shotWanted): the last real picture stays on the screen.
  useEffect(()=>{
    if(!visible||videoOn)return;
    let stop=false,timer=0;
    const ctl=new AbortController();
    const step=async()=>{
      let wait=2000;
      const f=pic.current,sc=scr.current;
      if(!shotWanted(sc.source,f,new Date(sc.at).getTime()-clock.current))wait=1000;
      else try{
        const r=await fetch(`${API}screen.jpg?t=${Date.now()}`,Object.assign({signal:ctl.signal},FETCH));
        if(r.ok){
          const b=await r.blob();if(stop)return;
          f.from=`shot`;if(liveSource(scr.current.source))f.at=Date.now();
          setShotUrl(URL.createObjectURL(b));wait=1000;
        }
      }catch{}
      if(!stop)timer=setTimeout(step,wait);
    };
    step();
    return()=>{stop=true;ctl.abort();clearTimeout(timer)};
  },[visible,videoOn,attempt]);
  useEffect(()=>()=>{if(shotUrl)URL.revokeObjectURL(shotUrl)},[shotUrl]);

  const startVideo=useCallback(async()=>{
    const v=vid.current;
    v.trying=true;
    const ctl=new AbortController();
    let dec=null,config=null,spsKey=``,ts=0,gotKey=false,done=false;
    const stop=(why,delay)=>{
      if(done)return;
      done=true;ctl.abort();
      try{if(dec&&dec.state!==`closed`)dec.close()}catch{}
      v.on=false;v.trying=false;v.why=why||``;v.retryAt=Date.now()+(delay==null?10000:delay);v.stop=null;
      if(alive.current.mounted){setVideoOn(false);rerender()}
    };
    v.stop=stop;
    const onFrame=(kind,data)=>{
      if(kind===0){config=data.slice();return}
      if(kind===1){
        const sps=config&&findSps(config);
        if(!sps)return;
        const key=Array.from(sps).join(`,`);
        if(!dec||key!==spsKey){                        // first key frame, or the resolution changed (rotation): reconfigure
          if(dec&&dec.state!==`closed`)dec.close();
          dec=new VideoDecoder({
            output:f=>{
              const c=canvasRef.current;
              if(c){
                if(c.width!==f.displayWidth||c.height!==f.displayHeight){c.width=f.displayWidth;c.height=f.displayHeight}
                c.getContext(`2d`).drawImage(f,0,0);
              }
              f.close();v.frames++;pic.current.at=Date.now();pic.current.from=`video`;
              if(!v.on&&!done){v.on=true;v.why=``;if(alive.current.mounted)setVideoOn(true)}
            },
            error:e=>stop(`视频解码出错：`+e.message),
          });
          dec.configure({codec:`avc1.`+hex2(sps[1])+hex2(sps[2])+hex2(sps[3]),optimizeForLatency:true});
          spsKey=key;
        }
        gotKey=true;
      }
      if(!gotKey||!dec||dec.state!==`configured`)return;
      if(kind===2&&dec.decodeQueueSize>30)return;     // can't keep up: drop deltas rather than fall further behind
      dec.decode(new EncodedVideoChunk({type:kind===1?`key`:`delta`,timestamp:ts+=1,data:kind===1?join([config,data]):data}));
    };
    const feed=videoPackets();
    try{
      const r=await fetch(API+`stream`,Object.assign({signal:ctl.signal},FETCH));
      if(!r.ok){let t=``;try{t=await r.text()}catch{}stop(t.trim().slice(0,200)||`视频流开不了（${r.status}）`);return}
      const rd=r.body.getReader();
      for(;;){
        const {value,done:end}=await rd.read();
        if(end||done)break;
        for(const packet of feed(value)){
          if(!packet){stop(`视频帧过大`);return}
          onFrame(...packet);
        }
      }
      stop(`视频流断了，先用截图`);
    }catch(e){stop(`视频流断了：`+(e&&e.message||e))}
  },[rerender]);

  // Start the video when the backend says the stream is ready (retry 10 s after it stopped); stop it when hidden / unmounted.
  // (`tick`: the state no longer arrives every 2 s, so the retry sets its own timer.)
  useEffect(()=>{
    const v=vid.current,sc=st&&st.screen;
    if(!(visible&&!v.on&&!v.trying&&v.can&&sc&&sc.stream&&sc.stream.ready))return;
    const wait=v.retryAt-Date.now();
    if(wait<=0){startVideo();return}
    const t=setTimeout(rerender,wait+20);
    return()=>clearTimeout(t);
  },[st,visible,startVideo,tick,rerender]);
  useEffect(()=>{
    if(!visible)return;
    return()=>{const s=vid.current.stop;if(s)s(``,0)};
  },[visible]);

  // Frames per second while the video plays (by elapsed time: background timers get slowed down).
  useEffect(()=>{
    if(!videoOn)return;
    const v=vid.current;let at=performance.now();v.frames=0;
    const t=setInterval(()=>{const now=performance.now();v.fps=Math.round(v.frames*10000/Math.max(1,now-at))/10;v.frames=0;at=now;rerender()},2000);
    return()=>clearInterval(t);
  },[videoOn,rerender]);
  // Let the "0:57" of a running command tick every second.
  const running=!!(st&&(st.running||st.daily&&st.daily.running));   // a command or a daily run: the top-left timer ticks
  useEffect(()=>{
    if(!running||!visible)return;
    const t=setInterval(rerender,1000);
    return()=>clearInterval(t);
  },[running,visible,rerender]);
  // Everything else worked out from the clock (sanity, events, 今天 / 昨天): data now arrives only when it changes.
  useEffect(()=>{
    if(!visible)return;
    const t=setInterval(rerender,CLOCK_MS);
    return()=>clearInterval(t);
  },[visible,rerender]);

  // ---- Screen overlays.
  const v=vid.current;
  const sc=st&&st.screen||{};
  scr.current=sc;
  const nowMs=Date.now()+clock.current;         // now on the backend's clock: its timestamps are compared with this
  const run=st&&st.running;
  const daily=st&&st.daily||{};
  const dr=daily.running,open=daily.open;
  const runName=run?label(run.job||run.owner):``;
  const estat=dr?`日常运行中`+(stepName(dr.step)?` · ${stepName(dr.step)}`:``)+(dr.started_at?` · ${since(dr.started_at,nowMs)}`:``)
    :runName?runName+(run.since?` · ${since(run.since,nowMs)}`:``):``;
  // Where the picture comes from, in plain words; the technical reasons stay out of the panel.
  // The emulator or the backend went away after a real picture arrived: that picture stays, dimmed, with when it stopped.
  const fr=pic.current;
  const onCanvas=videoOn||fr.from===`video`;    // the canvas keeps the last video frame after the video stops
  const hasPic=onCanvas||!!shotUrl;
  const frozen=!videoOn&&fr.at>0&&hasPic&&!!(backend||st&&!liveSource(sc.source));
  let src=``;
  if(frozen)src=frozenText(fr.at,Date.now());
  else if(videoOn)src=`实时`+(v.fps?` · ${v.fps} FPS`:``);
  else if(sc.source===`live`&&sc.at)src=`${hm(sc.at)} 更新`;
  else if(sc.source===`file`&&sc.at)src=`${hm(sc.at)} 的画面（模拟器未连接）`;
  else if(sc.source===`demo`)src=`演示`;
  // One centred message for every case: preparing / can't show the panel (any cause) / no game picture.
  const retry=h(`button`,{type:`button`,onClick:()=>setAttempt(n=>n+1)},`重试`);
  const PREPARING=`正在准备游戏画面…`;
  let msg=null,warn=true;
  if(backend)msg=backend.state===`starting`||(backend.state===`down`&&backend.launchable)?PREPARING:[`暂时无法显示游戏画面`,retry];
  else if(!st){msg=PREPARING;warn=false}
  else if(frozen||!videoOn&&!(liveSource(sc.source)||sc.source===`file`))msg=`看不到游戏画面，请确认模拟器已启动`;
  else if(!hasPic){msg=PREPARING;warn=false}
  const alerts=st&&Array.isArray(st.alerts)?st.alerts.filter(a=>a&&typeof a.text===`string`):[];
  const urgent=alerts.filter(a=>a.level!==`info`);       // the chip on the screen is only for things to act on
  const screen=h(`div`,{className:cx(`wrap`)},h(`div`,{className:cx(`screen`)},
    shotUrl&&!onCanvas?h(`img`,{src:shotUrl,alt:TITLE}):null,
    h(`canvas`,{ref:canvasRef,style:onCanvas?void 0:{display:`none`}}),
    msg?h(`div`,{className:cx(`msg`,warn&&`warn`,warn&&frozen&&`over`)},...(Array.isArray(msg)?msg.map((m,i)=>typeof m===`string`?h(`div`,{key:i},m):h(React.Fragment,{key:i},m)):[msg])):null,
    src?h(`div`,{className:cx(`src`)},src):null,
    estat?h(`div`,{className:cx(`estat`)},estat):null,
    // No room for panels: the things waiting for the user still show, as one chip on the screen.
    !withPanels&&urgent.length?h(`button`,{type:`button`,className:cx(`achip`,canDraft&&`click`),title:urgent.map(a=>a.text).join(`\n`)+(canDraft?`\n`+ASK_HINT:``),
      onClick:canDraft?()=>ask(urgent[0].ask):void 0},urgent.length>1?`${urgent.length} 件事待处理`:urgent[0].text):null));
  if(!withPanels)return h(`div`,{ref:rootRef,className:cx(`root`)},screen);

  // ---- Panels: 日常.
  const dailyRows=[];
  if(dr)dailyRows.push(h(`div`,{key:`r`},h(`b`,null,`运行中`),(stepName(dr.step)?` · ${stepName(dr.step)}`:``)+`（${hm(dr.started_at)} 开始）`));
  else if(open)dailyRows.push(h(`div`,{key:`o`},h(`b`,null,`等待收尾`),`：推进目标、领取奖励、核对资源`));
  else if(!st)dailyRows.push(h(`div`,{key:`l`,className:cx(`muted`)},`加载中…`));
  else{
    const ld=daily.last;
    if(ld&&ld.at){
      const how=ld.ok?`全部完成`:ld.failed?`${ld.failed} 项未完成`:`未完成`;
      dailyRows.push(h(`div`,{key:`l`},`上次：${dayOf(ld.at)} ${hm(ld.at)} · ${how}`));
    }else dailyRows.push(h(`div`,{key:`l`,className:cx(`muted`)},`还没有运行记录`));
  }
  if(canDraft){
    dailyRows.push(h(React.Fragment,{key:`sc`},scheduleLines(sched)));
    const asks=dr?[[`查看进度`,`日常现在进行到哪一步了？`]]
      :open?[[`完成收尾`,`把上一次日常收尾`]]
      :[[`立即运行`,`跑一次日常`],[`今日总结`,`今天的日常做了什么？`]];
    if(sched.available)asks.push(sched.items.some(t=>t.status===`active`)?[`修改定时`,`把定时运行日常的时间改成：`]:[`设置定时`,`设置每天定时运行日常，时间：`]);
    if(st)dailyRows.push(h(`div`,{key:`a`,className:cx(`asks`)},asks.map(([t,a])=>
      h(`button`,{key:t,type:`button`,className:cx(`ask`),onClick:()=>ask(a)},t))));
  }

  // 进行中的目标.
  const goals=st&&Array.isArray(st.goals)?st.goals:[];
  const goalRows=!st?h(`div`,{className:cx(`muted`)},`加载中…`):!goals.length?h(`div`,{className:cx(`muted`)},`没有进行中的目标`):h(React.Fragment,null,
    goals.slice(0,4).map((g,i)=>h(`div`,{key:i,className:cx(`goal`,canDraft&&`click`),title:canDraft?ASK_HINT:void 0,
      onClick:canDraft?()=>ask(`「${g.title}」这个目标现在进度怎么样？`):void 0},
      h(`div`,{className:cx(`goal-h`)},h(`div`,{className:cx(`goal-t`)},g.title),
        goalPct(g.progress)!=null?h(`span`,{className:cx(`pct`)},`${goalPct(g.progress)}%`):null),
      goalPct(g.progress)!=null?h(`div`,{className:cx(`bar`)},h(`i`,{style:{width:`${goalPct(g.progress)}%`}})):null,
      goalLine(g)?h(`div`,{className:cx(`muted`)},goalLine(g)):null)),
    goals.length>4?(canDraft?h(`div`,{className:cx(`muted`,`click`),title:ASK_HINT,onClick:()=>ask(`列一下所有进行中的目标和进度`)},`查看全部（${goals.length}）`)
      :h(`div`,{className:cx(`muted`)},`还有 ${goals.length-4} 个`)):null);

  // 最近的命令, grouped by day.
  const feed=[];
  // Each row: the player-facing name, then the original command line (muted, cut off when long; full text on hover).
  const rawRun=run?[run.job||run.owner,run.step].filter(Boolean).join(` · `):``;
  if(runName)feed.push(h(`div`,{key:`run`,className:cx(`item`)},h(`span`,{className:cx(`dot`,`run`)}),
    h(`span`,{className:cx(`cmd`),title:rawRun},runName,h(`span`,{className:cx(`a`)},` `+rawRun)),h(`span`,{className:cx(`when`)},`进行中`)));
  let day=``;
  (st&&Array.isArray(st.commands)?st.commands:[]).forEach((c,i)=>{
    const d=dayOf(c.at);
    if(d!==day){feed.push(h(`div`,{key:`d${i}`,className:cx(`day`)},d));day=d}
    const name=label(c.command),key=keyArg(c),fail=c.ok===false,raw=[c.command,c.args].filter(Boolean).join(` `);
    const q=fail?`${hm(c.at)} 的「${name}${key?` `+key:``}」为什么失败了？`:``;
    feed.push(h(`div`,{key:`c${i}`,className:cx(`item`,fail&&canDraft&&`click`),
      title:raw+(fail&&canDraft?`\n`+ASK_HINT:``),onClick:fail&&canDraft?()=>ask(q):void 0},
      h(`span`,{className:cx(`dot`,fail&&`err`)}),
      h(`span`,{className:cx(`cmd`)},name,fail?h(`span`,{className:cx(`code`)},`失败`):null,
        h(`span`,{className:cx(`a`)},` `+raw)),
      h(`span`,{className:cx(`when`)},hm(c.at)+(c.duration_s?` · `+dur(c.duration_s):``))));
  });

  // ---- The panels this device shows, each foldable, with a ⋯ menu (上移 / 下移 / 移除); then 添加面板.
  const now=nowMs;
  const customs=pn&&pn.custom||[];
  const customIds=customs.map(c=>`custom:${c.id}`);
  const shown=shownIds(layout,customIds);
  const b=pn&&pn.builtin||{};
  const later=x=>pn===void 0?h(`div`,{className:cx(`muted`)},LOADING):x;
  const pick=(id,fn)=>{setMenu(null);changeLayout(l=>fn(l,customIds,id))};
  const frame=(id,title,body,action)=>{
    const folded=!!layout.collapsed[id],i=shown.indexOf(id);
    const toggle=()=>changeLayout(l=>toggleFolded(l,id));
    const startDrag=e=>{
      if(e.button!==void 0&&e.button!==0)return;
      const box=infoRef.current;if(!box||drag)return;
      e.preventDefault();setMenu(null);
      const el=e.currentTarget;try{el.setPointerCapture(e.pointerId)}catch{}
      // Where every panel sits now, in the scroll box's content coordinates.
      const br=box.getBoundingClientRect();
      const meta=[...box.querySelectorAll(`[data-dsh-maapilot-panel]`)].map(p=>{const r=p.getBoundingClientRect();
        return{id:p.getAttribute(`data-dsh-maapilot-panel`),top:r.top-br.top+box.scrollTop,h:r.height}});
      const from=meta.findIndex(m=>m.id===id);if(from<0)return;
      const gap=meta.length>1?Math.max(0,meta[1].top-meta[0].top-meta[0].h):8,size=meta[from].h+gap;
      const y0=e.clientY,s0=box.scrollTop;let y=y0,scroll=0,to=from,frame=0;
      let last=``;
      const layoutAt=()=>{
        const dy=Math.round(y-y0+box.scrollTop-s0),mid=meta[from].top+meta[from].h/2+dy;
        to=meta.filter((m,j)=>j!==from&&m.top+m.h/2<mid).length;
        const shift={};
        meta.forEach((m,j)=>{if(from<to&&j>from&&j<=to)shift[m.id]=-size;else if(to<from&&j>=to&&j<from)shift[m.id]=size});
        const key=`${dy}/${to}`;if(key===last)return;last=key;          // re-render only when something moved
        setDrag({id,from,to,dy,shift,settling:false});
      };
      const tick=()=>{if(scroll)box.scrollTop+=scroll;layoutAt();frame=requestAnimationFrame(tick)};
      frame=requestAnimationFrame(tick);
      const move=ev=>{y=ev.clientY;const r=box.getBoundingClientRect();scroll=y<r.top+40?-10:y>r.bottom-40?10:0};
      const end=ev=>{
        cancelAnimationFrame(frame);
        el.removeEventListener(`pointermove`,move);el.removeEventListener(`pointerup`,end);el.removeEventListener(`pointercancel`,end);
        if(ev.type!==`pointerup`)to=from;
        // Glide into the slot, then save the order (rendered without transitions so nothing jumps).
        let slot=0;
        if(to>from)for(let j=from+1;j<=to;j++)slot+=meta[j].h+gap;
        else if(to<from)for(let j=to;j<from;j++)slot-=meta[j].h+gap;
        setDrag(d=>d&&Object.assign({},d,{dy:slot,settling:true}));
        setTimeout(()=>{
          const others=meta.filter((m,j)=>j!==from).map(m=>m.id);
          if(to!==from)changeLayout(l=>placePanel(l,customIds,id,others[to]||null));
          setDrag(null);
        },180);
      };
      el.addEventListener(`pointermove`,move);el.addEventListener(`pointerup`,end);el.addEventListener(`pointercancel`,end);
    };
    const lifted=drag&&drag.id===id;
    const style=!drag?void 0:lifted?{transform:`translateY(${drag.dy}px)`,transition:drag.settling?`transform .18s ease`:`none`,
        position:`relative`,zIndex:5}
      :{transform:drag.shift[id]?`translateY(${drag.shift[id]}px)`:`none`,transition:`transform .18s ease`};
    return h(`div`,{key:id,"data-dsh-maapilot-panel":id,style,className:cx(`panel`,folded&&`folded`,lifted&&`lifted`)},
      h(`h3`,null,
        h(`span`,{className:cx(`grip`),title:`拖动调整顺序`,onPointerDown:startDrag,onContextMenu:e=>e.preventDefault()},h(Grip)),
        h(`span`,{className:cx(`head`),role:`button`,tabIndex:0,"aria-expanded":!folded,onClick:toggle,
          onKeyDown:e=>{if(e.key===`Enter`||e.key===` `){e.preventDefault();toggle()}}},h(Chevron),h(`span`,null,title)),
        folded?null:action,
        h(`span`,{className:cx(`menuwrap`),"data-dsh-maapilot-menu":id},
          h(`button`,{type:`button`,className:cx(`more`),"aria-label":`更多`,"aria-haspopup":`menu`,"aria-expanded":menu===id,
            onClick:()=>setMenu(m=>m===id?null:id)},`⋯`),
          menu===id?h(`div`,{ref:menuRef,className:cx(`menu`),role:`menu`},
            h(`button`,{type:`button`,role:`menuitem`,disabled:i<=0,onClick:()=>pick(id,(l,c,x)=>movePanel(l,c,x,-1))},`上移`),
            h(`button`,{type:`button`,role:`menuitem`,disabled:i<0||i>=shown.length-1,onClick:()=>pick(id,(l,c,x)=>movePanel(l,c,x,1))},`下移`),
            h(`button`,{type:`button`,role:`menuitem`,onClick:()=>pick(id,removePanel)},`移除`)):null)),
      folded?h(`div`,{className:cx(`sum`)},panelSummary(id,st,pn,now))
        :body);
  };
  const panel=id=>{
    if(id===`daily`)return frame(id,PANEL_NAMES.daily,h(`div`,null,dailyRows));
    if(id===`goals`)return frame(id,PANEL_NAMES.goals,goalRows,
      canDraft?h(`button`,{type:`button`,className:cx(`ask`),onClick:()=>ask(`我想加一个目标：`)},`＋ 添加目标`):null);
    if(id===`commands`)return frame(id,PANEL_NAMES.commands,feed.length?feed:h(`div`,{className:cx(`day`)},st?`暂无记录`:LOADING));
    if(id===`sanity`)return frame(id,PANEL_NAMES.sanity,later(sanityBody(b.sanity,now)));
    if(id===`events`)return frame(id,PANEL_NAMES.events,later(eventsBody(b.events,now)));
    const c=customs.find(x=>`custom:${x.id}`===id);
    if(!c)return null;
    return frame(id,c.title,customRows(c),
      canDraft&&c.ask?h(`button`,{type:`button`,className:cx(`ask`),title:c.ask,onClick:()=>ask(c.ask)},`提问`):null);
  };
  const addable=[...BUILTIN_IDS.filter(id=>!shown.includes(id)).map(id=>[id,PANEL_NAMES[id]]),
    ...customs.filter(c=>!shown.includes(`custom:${c.id}`)).map(c=>[`custom:${c.id}`,c.title])];
  const adder=addable.length||canDraft?h(`div`,{key:`add`,className:cx(`menuwrap`,`addwrap`),"data-dsh-maapilot-menu":`add`},
    h(`button`,{type:`button`,className:cx(`ask`),"aria-haspopup":`menu`,"aria-expanded":menu===`add`,
      onClick:()=>setMenu(m=>m===`add`?null:`add`)},`＋ 添加面板`),
    menu===`add`?h(`div`,{ref:menuRef,className:cx(`menu`,`left`),role:`menu`},
      addable.map(([id,t])=>h(`button`,{key:id,type:`button`,role:`menuitem`,onClick:()=>pick(id,addPanel)},t)),
      canDraft&&addable.length?h(`hr`,null):null,
      canDraft?h(`button`,{type:`button`,role:`menuitem`,title:ASK_HINT,onClick:()=>{setMenu(null);ask(`帮我加一个面板：`)}},`新建自定义面板…`):null):null):null;

  const alertBar=alerts.length?h(`div`,{key:`alerts`,className:cx(`alerts`)},alerts.map((a,i)=>h(`button`,{key:i,type:`button`,
    className:cx(`alert`,a.level===`info`&&`alert-info`,canDraft&&`click`),title:canDraft?ASK_HINT:void 0,onClick:canDraft?()=>ask(a.ask):void 0},a.text))):null;
  return h(`div`,{ref:rootRef,className:cx(`root`,`with`,mode===`stack`&&`tall`,mode===`side`&&`side`,mode===`shrink`&&`shrink`,drag&&`dragging`)},screen,
    h(`div`,{ref:infoRef,className:cx(`info`)},alertBar,shown.map(panel),adder));
}

/** Tab chip: a small screen glyph before the title. */
function MaaPilotTitle({useTabInfo}){
  const {tab}=useTabInfo();
  return h(React.Fragment,null,h(ScreenIcon,{style:{flex:`none`,marginRight:`4px`}}),tab.title||TITLE);
}

function ScreenIcon(props){
  const size=props&&props.size||15;
  return h(`svg`,{width:size,height:size,viewBox:`0 0 16 16`,fill:`none`,"aria-hidden":true,className:props&&props.className,style:props&&props.style},
    h(`rect`,{x:1.75,y:2.75,width:12.5,height:8.5,rx:1.5,stroke:`currentColor`,strokeWidth:1.2}),
    h(`path`,{d:`M5.5 13.5h5M8 11.5v2`,stroke:`currentColor`,strokeWidth:1.2,strokeLinecap:`round`}),
    h(`path`,{d:`M7 5.2v3.6l3-1.8z`,fill:`currentColor`}));
}

/** Required services. */
const inject=[`slots`,`sidebarRightTabs`];

function apply(ctx){
  ctx.effect(()=>ensureStyle(),`dsh-maapilot.style`);
  ctx.effect(()=>ctx.sidebarRightTabs.register({
    id:MAAPILOT_ID,
    kind:MAAPILOT_KIND,
    priority:`extension`,
    title:()=>TITLE,
    guide:[{id:`screen`,order:25,title:()=>TITLE,description:()=>`游戏实时画面、日常和目标`,icon:ScreenIcon}],
  }),`dsh-maapilot.type`);
  ctx.effect(()=>ctx.slots.inject(`sidebar.right.pane.tab`,()=>ctx.slots.register({
    name:`sidebar.right.pane.tab`,key:MAAPILOT_ID,
  },props=>h(MaaPilotBody,Object.assign({},props,{ctx})))),`dsh-maapilot.body`);
  ctx.effect(()=>ctx.slots.inject(`sidebar.right.pane.tab.title`,()=>ctx.slots.register({
    name:`sidebar.right.pane.tab.title`,key:MAAPILOT_ID,
  },MaaPilotTitle)),`dsh-maapilot.title`);
}

exports.apply=apply;exports.inject=inject;exports.MAAPILOT_KIND=MAAPILOT_KIND;
// Pure helpers, for plugins/dsh/test (Node): no DOM, no React rendering.
exports.__test={videoPackets,parseLayout,fullOrder,shownIds,movePanel,placePanel,removePanel,addPanel,toggleFolded,pruneLayout,cleanPanels,
  layoutMode,goalPct,goalLine,scheduleSummary,panelSummary,label,keyArg,dayWord,sanityEst,sanityNow,liveEvents,eventWhen,frozenText,clockSkew,feedPlan,sseJson,liveSource,shotWanted,since,INFO_MIN,SIDE_MIN};
return module.exports}});
