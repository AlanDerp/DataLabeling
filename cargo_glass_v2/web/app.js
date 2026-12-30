import {setupDust} from './dust.js'
import {setupRanges} from './ranges.js'
import {setup} from './precision.js'
import {Cloud,colors,unpack,relative} from './cloud.js'
const $=s=>document.getElementById(s)
const paths={
 folder:'M2 7V5q0-1 2-1h6l2 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2ZM2 10h20',
 down:'M5 9l7 7 7-7',check:'M20 12a8 8 0 1 1-5-7.42M9 11l3 3 9-10',
 wifi:'M2 8Q12 0 22 8M5 12q7-6 14 0M8 16q4-4 8 0M12 19v.5',
 help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 5 2.3L12 13v1M12 17v.2',
 export:'M12 16V3M7 8l5-5 5 5M4 13v6q0 2 2 2h12q2 0 2-2v-6',
 cube:'M12 2L3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10',
 layers:'M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5',
 tune:'M3 6h4m4 0h10M3 12h11m4 0h3M3 18h3m4 0h11M7 6a2 2 0 1 0 4 0 2 2 0 1 0-4 0M14 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
 expand:'M4 10V4h6M14 4h6v6M4 14v6h6M14 20h6v-6',
 orbit:'M5 10a7 8 0 1 1 4 9M3 7l2 4 4-2M3 12c-6 6 22 6 18 0M12 11v.1',
 lasso:'M6 17C-1 13 1 4 12 4s14 12 2 13H9M7 14a2 2 0 1 1 0 4 2 2 0 1 1 0-4M7 18q0 5 5 3',
 box:'M3 7V4h4m4 0h2m4 0h4v3m0 4v2m0 4v3h-4m-4 0h-2m-4 0H3v-3m0-4v-2',
 brush:'M9 13L18 3q4-2 3 2L12 16zM9 13q-4-1-5 4l-2 3q10 2 10-4',
 erase:'M4 17q-2-2 0-4L14 3q1-1 3 1l4 4q1 1 0 3L12 20H7zM9 8l8 8M12 20h9',
 undo:'M9 5 3 11l6 6M3 11h11q7 0 7 8',redo:'M15 5l6 6-6 6M21 11H10q-7 0-7 8',
 center:'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 2v5m0 10v5M2 12h5m10 0h5',
 camera:'M3 7h4l2-3h6l2 3h4v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0',
 tag:'M3 3h9l10 10-9 9L3 12zM8 8a1 1 0 1 0 0-.01',
 back5:'M11 6 3 12l8 6zM21 6l-8 6 8 6z',next5:'M3 6l8 6-8 6zM13 6l8 6-8 6z',
 prev:'M5 5v14M19 5 8 12l11 7z',next:'M19 5v14M5 5l11 7-11 7z',
 play:'M6 4q0-2 2-1l13 8q1 1 0 2L8 21q-2 1-2-1z',pause:'M6 5h4v14H6zM15 5h4v14h-4z',
 plus:'M4 12h16M12 4v16',minus:'M4 12h16',close:'M6 6l12 12M6 18 18 6'
}
function icon(k){return '<svg viewBox="0 0 24 24"><path '+(['play','pause','next','prev'].includes(k)?'fill="currentColor" ':'')+'d="'+paths[k]+'"/></svg>'}
document.querySelectorAll('[data-i]').forEach(i=>i.innerHTML=icon(i.dataset.i))
document.querySelectorAll('button[title]').forEach(b=>b.setAttribute('aria-label',b.title))
const names=['未标注','矿石','船舱壁','地面','人','自车','其它','扬尘']
let info,meta,frames,rec,idx=-1,wanted=-1,rev=0,lab,cat=7,sel=[],erase=false,history=[],future=[]
let token=0,dirty=false,saving=null,loading=false,playing=false,playTimer,scrubTimer,saveTimer,noticeTimer,dragging=false
let start=0,end=0,ghost=false,ghostToken=0,opening=false
const cache=new Map()
const cloud=new Cloud(selectPoints,()=>{stop();return ready()})
const ready=()=>!!lab&&!loading&&!opening&&wanted===idx
const fmt=n=>n.toLocaleString('en-US')
const pad=(a,n=2)=>String(a).padStart(n,'0')
const clock=t=>{let ms=Math.round(t*1000);return pad(Math.floor(ms/60000))+':'+pad(Math.floor(ms/1000)%60)+'.'+pad(ms%1000,3)}
const recLabel=r=>r.slice(0,4)+'.'+r.slice(4,6)+'.'+r.slice(6,8)+'  ·  '+r.slice(9,11)+':'+r.slice(11,13)+':'+r.slice(13)
const api=(key,i)=>'/api/'+key+'/'+rec+'/'+i
function toast(s){$('toast').textContent=s;$('toast').hidden=false;clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>$('toast').hidden=true,3100)}
function modal(title,html,large=false){
 stop();$('options').hidden=true;$('title').textContent=title;$('body').innerHTML=html
 $('modal').classList.toggle('photoDialog',large);$('modal').showModal()
}
$('close').onclick=()=>$('modal').close()
$('modal').onclick=e=>{if(e.target===$('modal'))$('modal').close()}
async function request(url,buf,signal){
 const res=await fetch(url,buf===undefined?{}:{method:'POST',headers:{'X-Cargo':'1'},body:buf,signal})
 if(!res.ok){
   const msg=await res.json()
   if(res.status===401&&url.includes('/P')){throw Error('任务登录已过期，请在新标签页登录任务中心后重试保存')}
   if(res.status===401){$('login').hidden=false;$('desk').hidden=true;stop()}
   throw Object.assign(new Error(msg.error),{status:res.status})
 }
 return res
}
const json=async(url,buf,signal)=>(await request(url,buf,signal)).json()
async function init(){
 try{
  info=await json('/api/list');$('desk').hidden=false;$('login').hidden=true
  const args=new URLSearchParams(location.search)
  const r=info.records.find(x=>x.rec===args.get('rec'))?.rec||info.records.find(x=>x.rec.endsWith('144849'))?.rec||info.records[0].rec
  if(!lab){
   if(/^[a-f0-9]{32}$/.test(args.get('pack')))await openRec('P'+args.get('pack'),args.get('frame'))
   else {
    await openRec(r,Number(args.get('frame'))||(r==='20261119_144849'?6419:0))
   }
   const m=args.get('dust')
   if(ready()&&['1','mask','before','clean'].includes(m)&&(!args.has('frame')||String(frames[idx].id)===args.get('frame')))dust.run(m==='1'?'mask':m)
  }
  else if(dirty)save()
 }catch(e){if(e.status!==401)toast(e.message)}
}
$('login').onsubmit=async e=>{
 e.preventDefault()
 try{await json('/api/login',$('code').value.trim().toUpperCase());$('code').value='';await init()}
 catch(err){$('loginMsg').textContent=err.message}
}
function recordList(){
 modal('切换录制 · '+info.records.length+' 组','<input placeholder="按日期或录制时间搜索" id="search"><div id="records"></div>')
 const filter=()=>{
  $('records').replaceChildren()
  for(const r of info.records.filter(r=>r.rec.includes($('search').value.replace(/[^0-9]/g,'')))){
   const b=document.createElement('button');b.className='record'+(r.rec===rec?' on':'')
   b.innerHTML='<b>'+recLabel(r.rec)+'</b><small>'+r.n+' 帧 · '+(r.dust?r.dust+' 段扬尘 / '+r.clean+' 段清洁':'未选段')+'</small>'
   b.onclick=()=>{$('modal').close();openRec(r.rec,r.rec==='20261119_144849'?6419:0)}
   $('records').append(b)
  }
 }
 $('search').oninput=filter;filter();$('search').focus()
}
$('pick').onclick=recordList
async function openRec(r,id){
 if(opening||cloud.drag||precision.blocked()||!await flush())return
 stop();precision.suspend();clearTimeout(scrubTimer);opening=true;++token;ghostToken++;$('gesture').style.visibility='hidden'
 try{
  const data=await json('/api/index/'+r)
  if(data.rec!==rec)dust.close()
  rec=data.rec;meta=data;frames=meta.frames;ranges.reset()
  const radius=localStorage.getItem('brush.'+(meta.viewer||'workspace'))
  $('radius').value=radius||22;$('radiusN').textContent=$('radius').value+' px'
  idx=-1;lab=null;wanted=-1;cache.clear();cloud.view('free')
  $('recName').textContent=meta.title||recLabel(rec);$('duration').textContent=meta.ordered?frames.length+' 帧':clock(meta.duration)
  $('submit').hidden=!meta.pack;$('ghost').hidden=!!meta.ordered
  $('pick').title=meta.title||'切换录制'
  $('zoom').value=0;start=0;end=frames.length-1;drawTrack()
  opening=false;tool('orbit');await go(Math.max(0,frames.findIndex(f=>String(f.id)===String(id))))
 }catch(e){if(r.startsWith('P'))location.href='/team.html';toast(e.message)}finally{opening=false;$('gesture').style.visibility=''}
}
function getCloud(i){
 const key=api('points',i)
 if(!cache.has(key)){
  const legacy=meta.ordered;const task=request(key).then(r=>r.arrayBuffer()).then(b=>unpack(b,legacy)).catch(e=>{cache.delete(key);throw e})
  cache.set(key,task)
  if(cache.size>16)cache.delete(cache.keys().next().value)
 }
 return cache.get(key)
}
function connected(a,b){
 const x=frames[a],y=frames[b]
 return !!(x?.pose&&y?.pose&&x.group===y.group&&Math.abs(x.t-y.t)<.15)
}
async function ghosts(){
 const g=++ghostToken,i=idx
 cloud.ghost=[];cloud.render()
 if(!ghost||!ready())return
 const list=[i-1,i+1].filter(j=>connected(i,j))
 if(!list.length)return
 try{
  const points=await Promise.all(list.map(getCloud))
  if(g!==ghostToken||!ready())return
  cloud.ghost=points.map((p,k)=>[relative(p,frames[list[k]].pose,frames[i].pose),list[k]-i]);cloud.render()
 }catch(e){if(g===ghostToken)toast(e.message)}
}
function showStatus(){
 const f=frames?.[idx];if(!f)return
 const seg=meta.segments.find(s=>s.start<=f.t&&f.t<s.end)
 const near=[connected(idx,idx-1)?'前帧粉色':'',connected(idx,idx+1)?'后帧青色':''].filter(Boolean).join(' · ')
 $('status').textContent=meta.ordered?'按帧序浏览 · '+(idx+1)+' / '+frames.length+' 帧':(seg?'参考 '+seg.name:'无参考段')+'  ·  '+(f.pose?'位姿有效':'位姿无效')+'  ·  '+(idx+1)+' / '+frames.length+' 帧'
 const gap=(idx>0&&f.t-frames[idx-1].t>.15)||(idx<frames.length-1&&frames[idx+1].t-f.t>.15)
 const hint=meta.ordered?'':!f.pose?'位姿无效 · 仅显示本帧':ghost?(near||'无连续邻帧'):gap?'相邻时间断档':''
 $('hint').textContent=hint;$('hint').hidden=!hint
}
function setPhoto(){
 const f=frames[idx]
 $('example').hidden=rec!=='20261119_144849'||f.id!==6419
 $('sync').textContent=f.image&&f.dt==null?'参考图':f.image?(f.dt>0?'+':'')+f.dt.toFixed(1)+' ms':'缺图'
}
$('example').onclick=()=>{
 if(ready())modal('邻图 6438 · 估计 +25 ms · 仅供对比','<img src="'+api('example',idx)+'" alt="估计邻图 6438">',true)
}
$('big').onclick=()=>{
 const wide=$('desk').classList.toggle('wideCamera')
 $('big').setAttribute('aria-pressed',wide)
}
async function go(i,playback=false){
 if(!frames||opening||cloud.drag||precision.blocked())return false
 if(!playback)stop()
 clearTimeout(scrubTimer)
 const t=++token
 i=Math.max(0,Math.min(frames.length-1,i));wanted=i
 if(!await flush()){if(t===token){wanted=idx;loading=false;if(idx>=0)needle(idx)}return false}
 if(t!==token)return false
 const f=frames[i]
 loading=true;precision.suspend();cloud.abort();needle(i)
 $('loading').hidden=true
 const timer=setTimeout(()=>{if(t===token)$('loading').hidden=false},180)
 try{
  const [p,L,prediction]=await Promise.all([getCloud(i),request(api('labels',i)).then(async r=>[+r.headers.get('X-Revision'),new Uint8Array(await r.arrayBuffer())]),dust.prepare(i)])
  if(t!==token||i!==wanted)return false
  if(p.n!==f.n||L[1].length!==p.n)throw Error('点数不一致')
  idx=i;[rev,lab]=L;loading=false;history=[];future=[];sel=[];$('action').hidden=true
  resetFusion(true);cloud.set(p,lab);dust.frame(rec,f.id,prediction);$('exitClip').hidden=true
  $('pointCount').textContent=fmt(p.n)+' 点';$('frame').textContent='帧 '+pad(f.id,8)
  $('clock').textContent=meta.ordered?'第 '+(i+1)+' 帧':clock(f.t)
  setPhoto();showStatus();counts();savedState();ghosts();ranges.update(idx)
  if(rev&&!meta.pack&&!meta.versions[f.id]){meta.versions[f.id]=rev;drawMarks()}
  if(!dragging&&(idx<start||idx>end))zoomTrack()
  if(!dragging&&!playing)window.history.replaceState(null,'',locationFor(f.id))
  clearTimeout(timer);$('loading').hidden=true
  await precision.load()
  if(!dragging)setTimeout(()=>{if(t===token)for(let j of [i+1,i-1])if(frames[j]&&(!playing||j>i))getCloud(j).catch(()=>{})},playing?0:220)
  return true
 }catch(e){
  if(t===token){stop();loading=false;wanted=idx;if(idx>=0){needle(idx);precision.load();if(dust.active())dust.run(dust.mode())}toast(e.message)}
  return false
 }finally{clearTimeout(timer);if(t===token)$('loading').hidden=true}
}
function choose(n){
 if(precision.blocked())return
 stop();cat=n
 if(n)precision.choose(n)
 document.querySelectorAll('[data-cat]').forEach(b=>b.classList.toggle('on',+b.dataset.cat===cat))
 if(sel.length)selectPoints(sel,erase)
}
for(const n of [7,1,2,3,4,5,6,0]){
 const b=document.createElement('button');b.className='category';b.dataset.cat=n
 b.innerHTML='<span class="swatch" style="--c:'+colors[n]+'"></span>'+names[n]+(n===7?'<small>独立标记</small>':'')+'<span class="num" id="n'+n+'">0</span><kbd>'+n+'</kbd>'
 b.title=names[n]+'  '+n+(n===7?' · 独立标记':'');b.onclick=()=>choose(n);$('categories').append(b)
}

function counts(){
 const c=Array(8).fill(0)
 for(const v of lab){c[v&7]++;if(v&8)c[7]++}
 for(let i=0;i<8;i++)$('n'+i).textContent=fmt(c[i])
 $('classified').textContent='已分类 '+((lab.length-c[0])*100/lab.length).toFixed(1)+'%'
 $('footnote').innerHTML='<span>扬尘占比 '+(c[7]*100/lab.length).toFixed(2)+'%</span><span>修订 '+rev+'</span>'
 $('undo').disabled=!history.length;$('redo').disabled=!future.length
}
function selectPoints(ids,remove){
 if(!ready())return
 resetFusion();sel=ids;erase=remove;cloud.selected.fill(0)
 for(const i of ids)cloud.selected[i]=1
 cloud.render()
 $('action').hidden=!ids.length
 if(!ids.length){toast('未选中点');return}
 $('selection').textContent=fmt(ids.length)+' 点 · '+(remove?'擦除':'')+names[cat]
}
function clearSel(){
 sel=[];$('action').hidden=true;cloud.selected?.fill(0);cloud.render()
}
function apply(){
 if(!ready()||!sel.length)return
 const ids=[],prev=[],next=[]
 for(const i of sel){
  const v=lab[i],old=v&7
  let w
  if(cat===7)w=erase?v&7:v|8
  else if(erase)w=old===cat?v&8:v
  else if(cat!==0&&old&&$('protect').checked)continue
  else w=(v&8)|cat
  if(w!==v){ids.push(i);prev.push(v);next.push(w);lab[i]=w}
 }
 clearSel()
 if(!ids.length){toast('没有可修改的点，请检查类别或标签保护设置');return}
 recordEdit(ids,prev,next)
}
function recordEdit(ids,prev,next){
 if(!ids.length)return
 history.push([Uint32Array.from(ids),Uint8Array.from(prev),Uint8Array.from(next)])
 if(history.length>40)history.shift()
 future=[];changed()
}
function undo(redo=false){
 stop();if(!ready())return
 const from=redo?future:history,to=redo?history:future
 if(!from.length)return
 resetFusion();clearSel();const op=from.pop();to.push(op)
 op[0].forEach((id,i)=>lab[id]=op[redo?2:1][i]);changed()
}
function changed(){
 dirty=true;counts();savedState();cloud.render();precision.labelsChanged();clearTimeout(saveTimer);saveTimer=setTimeout(save,450)
}
function savedState(){
 $('save').classList.toggle('dirty',dirty);$('save').querySelector('span').textContent=dirty?'待保存':rev?'已保存':'无修改'
}
async function save(){
 clearTimeout(saveTimer)
 if(saving)return saving
 if(!dirty)return true
 const buf=lab.slice(),url=api('save',idx)+'/'+rev
 $('save').querySelector('span').textContent='保存中…'
 saving=(async()=>{
  try{
   rev=await json(url,buf);meta.versions[frames[idx].id]=rev;drawMarks()
   dirty=!buf.every((v,i)=>lab[i]===v);counts()
   if(dirty)saveTimer=setTimeout(save,250)
   return true
  }catch(e){
   if(e.status===409){
    modal('存在更新的版本','<p>另一台设备已保存此帧。当前修改仍保留在本页，切换帧前请先处理冲突。</p><button id="reload" class="primary">放弃本地修改并载入最新版本</button>')
    $('reload').onclick=()=>{$('modal').close();dirty=false;go(idx)}
   }else toast('保存失败 · '+e.message)
   return false
  }finally{saving=null;savedState()}
 })()
 return saving
}
async function flushPoints(){while(dirty||saving){if(!await save())return false}return true}
async function flush(){if(!await ranges.wait()||!await precision.flush())return false;return flushPoints()}
window.onbeforeunload=e=>{if(dirty||saving||precision.dirty()||ranges.busy()){e.preventDefault();e.returnValue=''}}
$('save').onclick=async()=>{if(await flush())toast('当前帧已与服务端同步')}
$('apply').onclick=apply;$('cancel').onclick=clearSel;$('undo').onclick=()=>undo();$('redo').onclick=()=>undo(true)
$('export').onclick=async()=>{
 stop()
 if(!ready()||precision.blocked()||!await flush()||!ready())return
 if(sel.length||fusion){toast('请先应用或取消预览选区');return}
 const url='/api/handoff/'+rec,payload={index:idx,rev,tagRev:meta.tags.rev}
 const scope=meta.pack?'当前任务包':'当前录制'
 const counts={dust:0,clear:0}
 for(const range of meta.tags.ranges)counts[range.label]+=range.last-range.first+1
 const missing=frames.length-counts.dust-counts.clear
 const label=meta.tags.ranges.find(x=>x.first<=idx&&idx<=x.last)?.label||'未标'
 modal('导出并提交 · 扬尘专项复核',`
  <section id="pcdPanel">
    <div class="pcdRow"><div><b>当前帧 · PCD</b><small id="singleDetail"></small></div><button id="exportOne" class="primary" disabled>提交单帧</button></div>
    <div class="pcdRow"><div><b>${scope} · ZIP</b><small>${fmt(frames.length)} 帧　dust ${counts.dust}　clear ${counts.clear}　未标 ${missing}</small></div><button id="exportAll" class="primary" disabled>提交整包</button></div>
    <div id="packProgress" hidden>
      <progress id="packMeter" aria-label="导出并提交进度"></progress>
      <div><span id="packStatus" role="status"></span><button id="cancelExport">取消提交</button></div>
      <small>关闭后继续在后台提交，可重新打开查看进度。</small>
    </div>
    <div id="packResult" role="status" hidden></div>
    <p>点击后导出文件，并把本次快照送至任务中心。保留原始点、逐点扬尘和帧级标签。未确认的判尘预览不会写入。</p>
    <small>${missing?'整包还有 '+missing+' 帧未标 dust / clear，可提交排查，补齐后才能通过。':'整包帧级标签已齐全。'}扬尘复核无需完成语义分类。</small>
  </section>`)
 const panel=$('pcdPanel'),one=$('exportOne'),all=$('exportAll'),cancel=$('cancelExport')
 const packResult=$('packResult'),meter=$('packMeter'),progress=$('packProgress')
 $('singleDetail').textContent='帧 '+pad(frames[idx].id,8)+' · '+label+' · '+fmt(frames[idx].n)+' 点 · r'+rev
 const live=()=>panel.isConnected&&$('modal').open
 function message(msg){packResult.hidden=false;packResult.textContent=msg}
 function result(r){
   message('已导出并提交 · '+(r.single?'单帧':'整包')+' V'+r.version+' · '+fmt(r.total)+' 帧，未标 '+r.missing+' 帧')
   const path=document.createElement('code'),btn=document.createElement('button'),link=document.createElement('a')
   path.textContent=(info.output||'state')+'/'+r.path+r.file
   btn.textContent='复制路径'
   btn.onclick=async()=>{
     try{await navigator.clipboard.writeText(path.textContent);btn.textContent='已复制'}
     catch{const range=document.createRange();range.selectNodeContents(path);window.getSelection().removeAllRanges();window.getSelection().addRange(range);btn.textContent='已选中路径'}
   }
   link.href='/team.html?review='+r.review
   link.textContent='在任务中心查看复核包 ↗';link.target='_blank';link.rel='noopener'
   packResult.append(btn,path,link)
 }
 let timer,seq=0
 async function status(body){
   if(!live())return
   clearTimeout(timer)
   const requestId=++seq
   all.disabled=one.disabled=true
   if(body){message('正在提交…');cancel.disabled=true}
   try{
     const r=await json(url,body&&JSON.stringify(body))
     if(requestId!==seq||!live())return
     const running=r.state==='running'||r.state==='cancelling'
     all.disabled=one.disabled=running;progress.hidden=!running;packResult.hidden=true
     if(running){
       meter.max=r.total;meter.value=r.done
       $('packStatus').textContent=(r.state==='cancelling'?'正在取消':r.done===r.total?'正在登记复核包':'正在导出')+' · '+r.done+' / '+r.total+' 帧'
       cancel.disabled=r.state!=='running'
       cancel.onclick=()=>status({cancel:r.id})
       timer=setTimeout(()=>status(),r.single?180:700)
     }else if(r.state==='done')result(r)
     else if(r.state==='failed')message(r.error)
     else if(r.state==='cancelled')message('已取消，未送审')
   }catch(e){
     if(requestId!==seq||!live())return
     progress.hidden=true;all.disabled=one.disabled=false;message(e.message)
   }
 }
 function submit(mode){
   const nonce=Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
   status({...payload,nonce,mode})
 }
 one.onclick=()=>submit('single')
 all.onclick=()=>submit('all')
 status()
}
function nearest(t){
 let lo=0,hi=frames.length-1
 while(lo<hi){const m=(lo+hi)>>1;if(frames[m].t<t)lo=m+1;else hi=m}
 return lo&&t-frames[lo-1].t<frames[lo].t-t?lo-1:lo
}
const pct=t=>100*(t-frames[start].t)/(frames[end].t-frames[start].t||.1)
function needle(i){
 const x=pct(frames[i].t)
 $('needle').style.left=Math.min(100,Math.max(0,x))+'%'
 $('track').setAttribute('aria-valuenow',i+1)
 $('track').setAttribute('aria-valuemax',frames.length)
}
function drawMarks(){
 $('marks').replaceChildren()
 for(const f of frames.slice(start,end+1))if(meta.versions[f.id]||meta.masks[f.id]){
  const m=document.createElement('span');m.className='mark';if(meta.masks[f.id])m.style.background='#caa0ff';m.style.left=pct(f.t)+'%';$('marks').append(m)
 }
}
function drawTrack(){
 const low=frames[start].t,high=frames[end].t+(start===end?.1:0)
 $('ruler').replaceChildren();$('clips').replaceChildren()
 $('track').querySelectorAll('.hole').forEach(x=>x.remove())
 const count=Math.max(4,Math.floor($('track').clientWidth/92))
 const step=[.1,.2,.5,1,2,5,10,15,20,30,60].find(x=>x>=(high-low)/count)||60
 $('ruler').style.setProperty('--sub',(step*20/(high-low))+'%')
 for(let t=Math.ceil(low/step)*step;t<high;t+=step){
  const e=document.createElement('span');e.className='tick';e.style.left=pct(t)+'%'
  e.textContent=meta.ordered?'#'+(1+Math.round(t*10)):clock(t).slice(0,step>=1?5:7);$('ruler').append(e)
 }
 function band(a,b,kind,label){
  if(b<=low||a>=high)return
  const e=document.createElement('span'),l=Math.max(0,pct(a)),w=Math.min(100,pct(b))-l
  e.className=kind;e.style.left=l+'%';e.style.width=w+'%'
  if(label){
   if(w*$('track').clientWidth>4300)e.textContent=label
   else e.style.padding=0
   e.title=label+'  '+clock(a)+' – '+clock(b)
  }
  $(label?'clips':'track').append(e)
 }
 for(const s of meta.segments)band(s.start,s.end,'segment '+s.role,s.name)
 for(let j=start+1;j<=end;j++)if(frames[j].t-frames[j-1].t>.15)band(frames[j-1].t,frames[j].t,'hole')
 $('film').style.backgroundImage='url("'+api('strip',start)+'/'+end+'")'
 drawMarks();ranges.draw();if(idx>=0)needle(idx)
 $('minus').disabled=+$('zoom').value===0;$('plus').disabled=+$('zoom').value===5
}
function zoomTrack(){
 if(!frames||idx<0)return
 const w=meta.duration/2**Number($('zoom').value)
 const base=Math.max(0,Math.min(meta.duration-w,frames[idx].t-w/2))
 start=nearest(base);end=nearest(base+w)
 if(end<=start){start=Math.max(0,idx-1);end=Math.min(frames.length-1,idx+1)}
 drawTrack()
}
$('minus').onclick=()=>{$('zoom').stepDown();zoomTrack()}
$('plus').onclick=()=>{$('zoom').stepUp();zoomTrack()}
$('zoom').oninput=zoomTrack
let lastDrag=0,playId=0
function trackIndex(e){
 const r=$('track').getBoundingClientRect()
 const x=Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))
 return nearest(frames[start].t+x*(frames[end].t-frames[start].t))
}
function scrub(e,done){
 const i=trackIndex(e)
 if(ranges.drag(e,i,done))return
 if(!done&&i===wanted)return
 needle(i);wanted=i
 clearTimeout(scrubTimer)
 if(done||performance.now()-lastDrag>90){
  lastDrag=performance.now();go(i)
 }else scrubTimer=setTimeout(()=>go(i),90)
}
$('track').onpointerdown=e=>{
 if(!frames||opening||cloud.drag||precision.blocked())return
 if(ranges.busy()||dragging||e.button!==0)return
 stop();clearTimeout(scrubTimer);dragging=true;$('track').setPointerCapture(e.pointerId)
 if(!ranges.begin(e,trackIndex(e)))scrub(e,false)
}
$('track').onpointermove=e=>{if(dragging)scrub(e,false)}
$('track').onpointerup=e=>{if(dragging){dragging=false;scrub(e,true)}}
$('track').onpointercancel=()=>{dragging=false;ranges.abort();if(idx>=0)go(idx)}
function stop(){if(playing&&idx>=0&&frames)window.history.replaceState(null,'',locationFor(frames[idx].id));playing=false;playId++;clearTimeout(playTimer);$('play').innerHTML=icon('play')}
async function toggle(){
 if(playing){stop();return}
 if(!ready()||precision.blocked())return
 if(sel.length||fusion){toast('请先应用或取消预览选区');return}
 const id=++playId
 playing=true;$('play').innerHTML=icon('pause')
 async function tick(){
  if(!playing||id!==playId)return
  if(idx>=frames.length-1){stop();return}
  const wait=frames[idx+1].t-frames[idx].t
  if(wait>.15){stop();toast('前方断档 '+wait.toFixed(2)+' 秒，按 → 跳至下一帧');return}
  const t=performance.now()
  const ok=await go(idx+1,true)
  if(id!==playId)return
  if(!ok){stop();return}
  playTimer=setTimeout(tick,Math.max(0,wait*1000/+$('speed').value-(performance.now()-t)))
 }
 if(idx===frames.length-1)await go(0,true)
 tick()
}
function step(n){go(wanted+n)}
for(const [id,n] of [['back5',-5],['prev',-1],['next',1],['next5',5]])$(id).onclick=()=>step(n)
$('play').onclick=toggle
$('frame').onclick=()=>{
 if(!ready())return
 modal('跳转到点云帧','<p>输入点云文件编号，或以 s 结尾的相对时间，例如 13.9s。</p><form id="jump"><input id="idInput" required autocomplete="off"><button class="primary">跳转</button><p id="jumpMsg"></p></form>')
 $('idInput').value=frames[idx].id;$('idInput').select()
 $('jump').onsubmit=e=>{
  e.preventDefault();const v=$('idInput').value.trim()
  const j=/^\d+(\.\d+)?s$/.test(v)&&parseFloat(v)<=meta.duration+.001?nearest(parseFloat(v)):frames.findIndex(x=>String(x.id)===v||(!meta.ordered&&x.id===+v))
  if(j<0){$('jumpMsg').textContent='本次录制没有这个编号或时间';return}
  $('modal').close();go(j)
 }
}
function tool(k){
 stop();cloud.abort();cloud.tool=k;cloud.g.style.cursor=k==='orbit'?'grab':'crosshair'
 document.querySelectorAll('[data-tool]').forEach(b=>b.classList.toggle('on',b.dataset.tool===k))
 $('brushbar').hidden=!['brush','erase'].includes(k)
}
document.querySelectorAll('[data-tool]').forEach(b=>b.onclick=()=>tool(b.dataset.tool))
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>cloud.view(b.dataset.view))
$('reset').onclick=()=>cloud.view('free')
$('radius').oninput=()=>{$('radiusN').textContent=$('radius').value+' px';localStorage.setItem('brush.'+(meta.viewer||'workspace'),$('radius').value)}
$('config').onclick=()=>$('options').hidden=!$('options').hidden
document.addEventListener('pointerdown',e=>{if(!e.target.closest('#options,#config'))$('options').hidden=true})
for(const key of ['grid','size','color','robot','zmin','zmax','surface','protect'])$(key).oninput=()=>{
 $('scale').hidden=$('color').value!=='height'
 $('sizeText').textContent=$('size').value+' px'
 if(!fusion&&['robot','zmin','zmax','surface'].includes(key))clearSel()
 cloud.render()
}
$('resetZ').onclick=()=>{$('zmin').value='';$('zmax').value='';clearSel()}
$('ghost').onclick=()=>{ghost=!ghost;$('ghost').classList.toggle('on',ghost);ghosts();showStatus()}
$('expand').onclick=()=>{$('desk').classList.toggle('focus');if(!$('desk').classList.contains('focus')&&frames)drawTrack()}
$('share').onclick=()=>{
 const tail=info.tailReview
 const qa=tail?'<p><b>Tailscale · 扬尘专项复核</b></p><code>'+tail.url+'</code><p>固定复核访问码　<strong>'+tail.pin+'</strong></p><p>服务重启后仍可使用。仅供验收员使用，还需登录验收账号。</p>':''
 const lan=info.lan?'<p><b>局域网 · 标注与任务中心</b></p><code>'+info.lan+'</code>'+(info.pin?'<p>局域网访问码　<strong>'+info.pin+'</strong></p>':'<p>访问码可在主机上查看。</p>')+'<p>局域网访问码随服务重启更新。持码可编辑共享草稿，仅限可信网络。</p>':''
 modal('访问入口',qa+lan||'<p>当前仅监听本机。</p>')
}
$('help').onclick=()=>modal('操作帮助',`
 <p><b>V2 扬尘分割</b>　点击「扬尘分割」后，判尘或去尘模式会随切帧、拖动和播放保持，橙色为当前帧模型预测。点击「退出预览」或按 Esc 关闭。「原标注」对照当前草稿，「去尘」临时隐藏预测点。「确认本帧」只新增当前帧裁剪与高度范围内的扬尘标记，保留所有语义和已有扬尘。切帧或取消不写入。可用「原版同帧」打开原版独立草稿。</p>
<p><b>SAM 3 精标</b>　直接在相机画面点选、框选或补画。滚轮缩放，右键平移。运行后在点云核对候选，点击「确认回标」写入。连续帧按文本独立推理，停止前请保持页面打开。橙色可写，粉色表示冲突。其余点暂时显示为灰色，确认或取消后恢复原来的着色方式。P 多边形双击闭合，立方体可裁剪局部。</p>
<p><b>地面</b>　运行 SAM 3 会同时检查矿堆和机械臂，并扣除当前机位的矿石掩膜。DustCloud 还按点云高度筛选。选中地面时只预览和回标地面，保留矿石与已有扬尘。无可靠裸地时可补画。旧地面候选需重新运行或手动修订。</p>
<p><b>区间标注</b>　在下方标注轨拖选，或用 I 和 O 标记起点与终点。含首尾，按实际帧计数。点 clear 或 dust 立即保存，重叠部分以新标签为准。点色块可重选，Esc 取消选区。原始参考段和逐点扬尘标记保持独立。</p>
<p><b>切换帧</b>　拖动时间轴，或用 ← → 逐帧，按住 Shift 每次 5 帧。空格播放，断档处自动暂停。单击帧号跳转。蓝色标记表示已存三维修订，紫色表示有二维草稿。</p>
<p><b>浏览</b>　V 旋转，右键或 Shift 拖动平移，滚轮缩放，H 复位，F 专注。叠加仅显示同一连续组内且有有效位姿的相邻帧，不参与标注。</p>
<p><b>选点</b>　L 套索、R 矩形、B 画刷。白色为预览，数字键切换类别，回车应用，Esc 取消。默认仅选可见表面。切换帧时清除未应用的预览。</p>
<p><b>标记</b>　7 独立添加扬尘，1–6 设置语义类别，0 清除语义。E 只擦除当前类别。要替换已有语义，先清除或关闭设置中的保护。</p>
<p><b>保存</b>　应用后自动保存。⌘ / Ctrl + Z 撤销，Shift + Z 配合相同修饰键重做。撤销仅限本帧。</p>
<p><b>导出并提交</b>　单帧生成一个 PCD，整包按当前录制或任务包生成 ZIP。导出后自动送至任务中心的扬尘专项复核。关闭弹窗后继续打包，重开可查看进度、取消或复制文件路径。只导出已保存的标注，保留所有原始点。</p>
<p>图像取自索引配对。目标图 6438 仅作估计邻图，借用的 8 月标定仅用于试投影，需人工核对。显示坐标单位为米，导出保留传感器原始坐标。</p>`)
window.onkeydown=e=>{
 if($('modal').open||$('desk').hidden||e.target.matches('input:not([type=range],[type=checkbox]),textarea'))return
 if(ranges.key(e)||e.target.matches('input,select')||precision.key(e))return
 const k=e.key.toLowerCase(),modifier=e.ctrlKey||e.metaKey
 if(modifier){
  if(['z','y','s'].includes(k)){e.preventDefault();if(k==='s')flush();else undo(k==='y'||e.shiftKey)}
  return
 }
 if(k==='arrowleft'||k==='arrowright'){e.preventDefault();step((k==='arrowleft'?-1:1)*(e.shiftKey?5:1))}
 else if(k===' '){e.preventDefault();if(!e.repeat)toggle()}
 else if(k==='escape'){resetFusion();cloud.abort();clearSel();$('options').hidden=true;$('desk').classList.remove('focus')}
 else if(k==='enter'&&cloud.polygon?.length){e.preventDefault();cloud.finishPolygon()}
 else if(k==='enter'&&sel.length){e.preventDefault();apply()}
 else if(/^[0-7]$/.test(k))choose(+k)
 else if(['v','p','l','r','b','e'].includes(k))tool(({v:'orbit',p:'polygon',l:'lasso',r:'rect',b:'brush',e:'erase'})[k])
 else if(k==='h')cloud.view('free')
 else if(k==='f')$('expand').click()
 else if(k==='?')$('help').click()
}
window.onresize=()=>{if(frames)drawTrack()}

function locationFor(id){
 const view=dust.mode()
 return (meta.pack?'?pack='+meta.pack:'?rec='+rec)+'&frame='+encodeURIComponent(id)+(view?'&dust='+view:'')
}
let fusion=null
function resetFusion(keepDust=false){
 if(keepDust!==true)dust.close()
 if(fusion){fusion=null;cloud.preview=false;cloud.selected?.fill(0);cloud.render()}
 $('fusion').hidden=true
}
function inScope(i){
 if(cloud.p.b[8*i+7]===4)return false
 const z=cloud.p.z[i]
 return (!cloud.scope||cloud.scope[i])&&($('zmin').value===''||z>=+$('zmin').value)&&($('zmax').value===''||z<=+$('zmax').value)
      &&($('robot').checked||!(cloud.p.b[i*8+7]&2))
}
function showCandidates(values,conflicts,trial,used,onlyGround=false){
 clearSel();fusion={values,conflicts,trial,used,onlyGround};cloud.preview=true
 let writes=0,blocked=0
 for(let i=0;i<values.length;i++){
  if(!values[i]||!inScope(i))continue
  const old=lab[i]&7,code=values[i]&7
  const bad=conflicts[i]||($('protect').checked&&old&&code&&old!==code)
  if(bad)blocked++
  if((!bad&&code&&code!==old)||(values[i]&8&&!(lab[i]&8))){
    cloud.selected[i]=2;writes++
  }else if(bad)cloud.selected[i]=3
 }
 $('summary3').innerHTML=(trial?'8 月试投影 · ':'')+(onlyGround?'仅地面':used+' 路合并')+' · <strong>可写 '+fmt(writes)+'</strong> · <em>冲突 '+fmt(blocked)+'</em>'
 $('accept3').disabled=!writes;$('fusion').hidden=false;cloud.render()
}
$('accept3').onclick=()=>{
 if(!ready()||!fusion)return
 if(precision.blocked())return toast('请先完成当前相机操作')
 const {values,conflicts}=fusion
 const ids=[],a=[],b=[]
 for(let i=0;i<values.length;i++)if(cloud.selected[i]===2&&inScope(i)){
   const prev=lab[i],v=values[i],code=v&7
   let next=prev|(v&8)
   if(code&&!conflicts[i]&&(!($('protect').checked&&(prev&7))))next=(next&8)|code
   if(prev!==next){ids.push(i);a.push(prev);b.push(next);lab[i]=next}
 }
 resetFusion()
 if(ids.length){recordEdit(ids,a,b);toast('已写入 '+fmt(ids.length)+' 点，可撤销')}
}
for(const k of ['protect','robot','zmin','zmax','resetZ'])$(k).addEventListener(k==='resetZ'?'click':'input',()=>{
 dust.update()
 if(fusion)showCandidates(fusion.values,fusion.conflicts,fusion.trial,fusion.used,fusion.onlyGround)
})
$('discard3').onclick=resetFusion
$('exitClip').onclick=()=>{resetFusion();cloud.scope=null;clearSel();$('exitClip').hidden=true}
let boxParams=[0,1.8,.6,2,2,1.8,0,0,0]
$('cuboid').onclick=()=>{
 if(!ready())return
 modal('立方体与局部裁剪','<div class="boxLine"><span></span><b>X</b><b>Y</b><b>Z</b>'+['中心 m','尺寸 m','旋转 °'].map((n,j)=>'<span>'+n+'</span>'+boxParams.slice(j*3,j*3+3).map(v=>'<input type="number" step="0.1" value="'+v+'">').join('')).join('')+'</div><p>以当前显示坐标为准，按 X、Y、Z 输入旋转角。选中后可旋转视图核对，或只显示框内点。</p><div class="line"><button id="clip">局部裁剪</button><button id="boxPreview" class="primary">预览框内点</button></div><p id="boxErr" class="error"></p>')
 const check=clip=>{
   const vals=Array.from(document.querySelectorAll('.boxLine input'),i=>i.valueAsNumber)
   if(!vals.every(Number.isFinite)||vals.slice(3,6).some(n=>n<=0)){ $('boxErr').textContent='请填写有效数值和正尺寸';return}
   boxParams=vals
   const [x,y,z,w,h,d]=vals,[a,b,c]=vals.slice(6).map(v=>v*Math.PI/180)
   const ca=Math.cos(a),sa=Math.sin(a),cb=Math.cos(b),sb=Math.sin(b),cc=Math.cos(c),sc=Math.sin(c)
   const p=cloud.p,ids=[]
   for(let i=0;i<p.n;i++){
     const X=p.x[i]-x,Y=p.y[i]-y,Z=p.z[i]-z
     const r=Y*ca+Z*sa,s=Z*ca-Y*sa,q=X*cb-s*sb
     if(Math.abs(q*cc+r*sc)<=w/2&&Math.abs(r*cc-q*sc)<=h/2&&Math.abs(s*cb+X*sb)<=d/2&&(clip||inScope(i)))ids.push(i)
   }
   if(!ids.length){$('boxErr').textContent='框内没有可选点';return}
   $('modal').close();resetFusion()
   if(clip){
    clearSel();cloud.scope=new Uint8Array(p.n);for(const i of ids)cloud.scope[i]=1
    $('exitClip').hidden=false;cloud.render();toast('已裁剪至 '+fmt(ids.length)+' 点')
   }else selectPoints(ids,false)
 }
 $('clip').onclick=()=>check(true);$('boxPreview').onclick=()=>check(false)
}
const dust=setupDust({
 cloud,stop,request,toast,inScope,
 labels:()=>lab,legacy:()=>!!meta?.ordered,
 snapshot:(i=idx)=>({url:api('dust',i),id:frames[i].id,n:frames[i].n}),
 syncUrl:()=>{if(ready()&&!playing&&!dragging)window.history.replaceState(null,'',locationFor(frames[idx].id))},
 available:()=>ready()&&!fusion&&!precision.blocked()&&!sel.length&&!cloud.drag&&!cloud.polygon?.length,
 commit(mask){
  const ids=[],prev=[],next=[]
  for(let i=0;i<mask.length;i++){
   if(!mask[i]||(lab[i]&8)||!inScope(i))continue
   ids.push(i);prev.push(lab[i]);lab[i]|=8;next.push(lab[i])
  }
  recordEdit(ids,prev,next)
  toast('新增 '+fmt(ids.length)+' 个扬尘标记，可撤销')
 }
})
const ranges=setupRanges({json,ready,modal,toast,stop,go,pct,flushPoints,
 frames:()=>frames,meta:()=>meta,window:()=>({start,end}),revision:()=>rev,
 saved:n=>{rev=n;counts();savedState()},blocked:()=>precision.blocked()||!!cloud.drag})
const precision=setup({json,request,modal,stop,showCandidates,names,ready,choose,resetFusion,
 canPreview:()=>ready()&&!dust.active()&&!sel.length&&!cloud.drag&&!cloud.polygon?.length,
 mark2:i=>{meta.masks[frames[i].id]=1;drawMarks()},snapshot:()=>({rec,idx,cat,lab,f:frames[idx],frames})})
$('team').onclick=async()=>{
 stop();if(!ready()||precision.blocked()||!await flush())return
 location.href='/team.html?'+(meta.pack?'pack='+meta.pack:'rec='+rec+'&i='+idx+'&n='+frames.length)
}
$('submit').onclick=async()=>{
 stop();if(!ready()||precision.blocked()||!meta.pack||!await flush())return
 if(sel.length||fusion||dust.active())return toast('请先处理未接受的选区')
 modal('提交验收','<p>提交后冻结本次语义标签与扬尘标记。单帧提交会把这一帧从未提交过的多帧任务中拆出。</p><div class="line"><button id="oneFrame">提交当前帧</button><button id="wholePack" class="primary">提交整包</button></div><p class="error" id="submitError"></p>')
 for(const k of ['oneFrame','wholePack'])$(k).onclick=async()=>{
  try{
    const result=await json(api('submit',idx)+'/'+rev,JSON.stringify({single:k==='oneFrame'}))
    location.href='/team.html?pack='+(result.id||meta.pack)
  }catch(e){$('submitError').textContent=e.message}
 }
}
choose(new URLSearchParams(location.search).get('target')==='3'?3:7);init()
