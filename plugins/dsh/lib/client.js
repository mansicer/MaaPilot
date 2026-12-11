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
/** Below the 16:9 screen at full width, at least this much height left → show the info panels. */
const INFO_MIN=160;
const FETCH={cache:`no-store`,credentials:`same-origin`};

const P=`dsh-maapilot-`;
const cx=(...names)=>names.filter(Boolean).map(n=>P+n).join(` `);

const STYLE_ID=`dsh-maapilot-style`;
const CSS=`.dsh-maapilot-root{position:relative;display:flex;flex-direction:column;flex:auto;width:100%;height:100%;min-width:0;min-height:0;overflow:hidden;background:#000;color:var(--dsw-alias-label-primary);font:var(--dsw-font-xs-13)}
.dsh-maapilot-root.dsh-maapilot-tall{background:var(--dsw-alias-bg-base)}
.dsh-maapilot-wrap{flex:auto;width:100%;min-height:0;container-type:size;display:flex;justify-content:center;align-items:center}
.dsh-maapilot-tall .dsh-maapilot-wrap{flex:none;container-type:normal}
.dsh-maapilot-screen{position:relative;overflow:hidden;background:#000;aspect-ratio:16/9;width:min(100cqw,100cqh*16/9)}
.dsh-maapilot-tall .dsh-maapilot-screen{width:100%}
.dsh-maapilot-screen img,.dsh-maapilot-screen canvas{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:block}
.dsh-maapilot-msg{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:12px;text-align:center;color:#9aa3b2;font-size:13px}
.dsh-maapilot-msg.dsh-maapilot-warn{background:rgba(0,0,0,.7);color:#e6ebf5}
.dsh-maapilot-src,.dsh-maapilot-estat{position:absolute;font-size:11px;line-height:1.5;padding:1px 6px;border-radius:6px;background:rgba(11,15,23,.7);color:#e6ebf5;max-width:calc(100% - 12px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dsh-maapilot-src{right:6px;bottom:6px;color:#9aa3b2}
.dsh-maapilot-estat{left:6px;top:6px}
.dsh-maapilot-info{display:flex;flex-direction:column;gap:8px;flex:1;min-height:0;padding:8px;overflow-y:auto;scrollbar-width:thin}
.dsh-maapilot-panel{flex:none;background:var(--dsw-alias-bg-layer-1);border:.5px solid var(--dsw-alias-border-l2);border-radius:var(--dsw-radius-sm);padding:8px 12px;font-size:12px;line-height:1.5}
.dsh-maapilot-panel.dsh-maapilot-cmds{flex:1 0 auto}
.dsh-maapilot-panel h3{margin:0 0 4px;font-size:12px;font-weight:500;color:var(--dsw-alias-label-tertiary);display:flex;align-items:center;gap:8px}
.dsh-maapilot-panel h3 .dsh-maapilot-ask{margin-left:auto}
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
.dsh-maapilot-click{cursor:pointer;border-radius:4px}
.dsh-maapilot-click:hover{background:var(--dsw-alias-bg-base)}`;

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
const GROUPS={stronghold:`卫戍协议`,input:`界面操作`,screen:`查看画面`,goals:`目标`,feedback:`提交反馈`,news:`官方公告`,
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
const since=iso=>{
  const s=Math.max(0,Math.round((Date.now()-new Date(iso))/1000));
  return s>=3600?`${Math.floor(s/3600)}:${pad(Math.floor(s/60)%60)}:${pad(s%60)}`:`${Math.floor(s/60)}:${pad(s%60)}`;
};
const dur=s=>s==null?``:s>=60?`${Math.floor(s/60)} 分 ${Math.round(s%60)} 秒`:`${s} 秒`;
const WEEK=[``,`一`,`二`,`三`,`四`,`五`,`六`,`日`];

/** DSH's scheduled dailies (from the Node half's /_dsh/schedules), as one or two lines. */
function scheduleLines(sched){
  if(!sched.available)return null;
  const items=sched.items;
  if(!items.length)return h(`div`,{className:cx(`muted`)},`未设置定时`);
  const on=items.filter(t=>t.status===`active`);
  if(!on.length)return h(`div`,{className:cx(`muted`)},`定时已暂停`);
  const daily=on.filter(t=>t.kind===`daily`).map(t=>t.time).sort();
  const when=[daily.length?`每天 ${daily.join(`、`)}`:``,...on.filter(t=>t.kind!==`daily`).map(t=>
    t.kind===`weekly`?`每周${(t.weekdays||[]).map(w=>WEEK[w]||w).join(`、`)} ${t.time}`:`已设置定时`)]
    .filter(Boolean).join(`；`);
  const next=on.map(t=>t.next).filter(Boolean).sort()[0];
  return h(React.Fragment,null,h(`div`,null,`${when} 自动运行`),
    next?h(`div`,{className:cx(`muted`)},`下次：${dayOf(next)} ${hm(next)}`):null);
}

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

/** Tab body: the 16:9 screen; below it, when the tab is tall enough, the daily / goals / recent commands panels. */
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
  const [tall,setTall]=useState(false);
  const [visible,setVisible]=useState(()=>typeof document===`undefined`||document.visibilityState!==`hidden`);
  const [sched,setSched]=useState({available:false,items:[]});
  const [shotUrl,setShotUrl]=useState(null);
  const [videoOn,setVideoOn]=useState(false);
  const [attempt,setAttempt]=useState(0);
  const [,setTick]=useState(0);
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
    const fit=()=>{const r=el.getBoundingClientRect();setTall(r.height-r.width*9/16>=INFO_MIN)};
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

  // /api/state every 2 s; when it fails, ask the Node half why (starting / failed / not configured).
  useEffect(()=>{
    if(!visible)return;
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
        if(r.ok){const d=await r.json();if(!stop){setSt(d);setBackend(null)}ok=true}
      }catch{}
      clearTimeout(slow);
      if(stop)return;
      if(!ok)await checkBackend(false);
      if(!stop)timer=setTimeout(step,POLL_MS);
    };
    step();
    return()=>{stop=true;ctl.abort();clearTimeout(timer);clearTimeout(slow)};
  },[visible,attempt]);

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

  // Screenshot about every second while the video is off; a failed fetch keeps the last picture.
  useEffect(()=>{
    if(!visible||videoOn)return;
    let stop=false,timer=0;
    const ctl=new AbortController();
    const step=async()=>{
      let wait=2000;
      try{
        const r=await fetch(`${API}screen.jpg?t=${Date.now()}`,Object.assign({signal:ctl.signal},FETCH));
        if(r.ok){const b=await r.blob();if(stop)return;setShotUrl(URL.createObjectURL(b));wait=1000}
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
              f.close();v.frames++;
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
    let buf=new Uint8Array(0);                        // the frame not fully received yet
    const feed=chunk=>{
      const d=buf.length?join([buf,chunk]):chunk;let i=0;
      while(d.length-i>=5){
        const n=((d[i]<<24)|(d[i+1]<<16)|(d[i+2]<<8)|d[i+3])>>>0;
        if(d.length-i-5<n)break;
        onFrame(d[i+4],d.subarray(i+5,i+5+n));
        i+=5+n;
      }
      buf=d.slice(i);
    };
    try{
      const r=await fetch(API+`stream`,Object.assign({signal:ctl.signal},FETCH));
      if(!r.ok){let t=``;try{t=await r.text()}catch{}stop(t.trim().slice(0,200)||`视频流开不了（${r.status}）`);return}
      const rd=r.body.getReader();
      for(;;){
        const {value,done:end}=await rd.read();
        if(end||done)break;
        feed(value);
      }
      stop(`视频流断了，先用截图`);
    }catch(e){stop(`视频流断了：`+(e&&e.message||e))}
  },[rerender]);

  // Start the video when the backend says the stream is ready (retry 10 s after it stopped); stop it when hidden / unmounted.
  useEffect(()=>{
    const v=vid.current,sc=st&&st.screen;
    if(visible&&!v.on&&!v.trying&&v.can&&sc&&sc.stream&&sc.stream.ready&&Date.now()>=v.retryAt)startVideo();
  },[st,visible,startVideo]);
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

  // ---- Screen overlays.
  const v=vid.current;
  const sc=st&&st.screen||{};
  const run=st&&st.running;
  const daily=st&&st.daily||{};
  const dr=daily.running,open=daily.open;
  const runName=run?label(run.job||run.owner):``;
  const estat=dr?`日常运行中`+(stepName(dr.step)?` · ${stepName(dr.step)}`:``)+(dr.started_at?` · ${since(dr.started_at)}`:``)
    :runName?runName+(run.since?` · ${since(run.since)}`:``):``;
  // Where the picture comes from, in plain words; the technical reasons stay out of the panel.
  let src=``;
  if(videoOn)src=`实时`+(v.fps?` · ${v.fps} FPS`:``);
  else if(sc.source===`live`&&sc.at)src=`${hm(sc.at)} 更新`;
  else if(sc.source===`file`&&sc.at)src=`${hm(sc.at)} 的画面（模拟器未连接）`;
  else if(sc.source===`demo`)src=`演示`;
  // One centred message for every case: preparing / can't show the panel (any cause) / no game picture.
  const retry=h(`button`,{type:`button`,onClick:()=>setAttempt(n=>n+1)},`重试`);
  const PREPARING=`正在准备游戏画面…`;
  let msg=null,warn=true;
  if(backend)msg=backend.state===`starting`||(backend.state===`down`&&backend.launchable)?PREPARING:[`暂时无法显示游戏画面`,retry];
  else if(!st){msg=PREPARING;warn=false}
  else if(!videoOn&&!(sc.source===`live`||sc.source===`demo`||sc.source===`file`))msg=`看不到游戏画面，请确认模拟器已启动`;
  else if(!videoOn&&!shotUrl){msg=PREPARING;warn=false}
  const screen=h(`div`,{className:cx(`wrap`)},h(`div`,{className:cx(`screen`)},
    shotUrl&&!videoOn?h(`img`,{src:shotUrl,alt:TITLE}):null,
    h(`canvas`,{ref:canvasRef,style:videoOn?void 0:{display:`none`}}),
    msg?h(`div`,{className:cx(`msg`,warn&&`warn`)},...(Array.isArray(msg)?msg.map((m,i)=>typeof m===`string`?h(`div`,{key:i},m):h(React.Fragment,{key:i},m)):[msg])):null,
    src?h(`div`,{className:cx(`src`)},src):null,
    estat?h(`div`,{className:cx(`estat`)},estat):null));
  if(!tall)return h(`div`,{ref:rootRef,className:cx(`root`)},screen);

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
      h(`div`,{className:cx(`goal-t`)},g.title),
      h(`div`,{className:cx(`muted`)},(g.status||``)+(g.days_left!=null?` · 还剩 ${g.days_left} 天`:``)))),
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

  return h(`div`,{ref:rootRef,className:cx(`root`,`tall`)},screen,
    h(`div`,{className:cx(`info`)},
      h(`div`,{className:cx(`panel`)},h(`h3`,null,`日常`),h(`div`,null,dailyRows)),
      h(`div`,{className:cx(`panel`)},h(`h3`,null,`进行中的目标`,
        canDraft?h(`button`,{type:`button`,className:cx(`ask`),onClick:()=>ask(`我想加一个目标：`)},`＋ 添加目标`):null),goalRows),
      h(`div`,{className:cx(`panel`,`cmds`)},h(`h3`,null,`最近操作`),
        feed.length?feed:h(`div`,{className:cx(`day`)},st?`暂无记录`:`加载中…`))));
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
return module.exports}});
