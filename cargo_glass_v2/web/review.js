'use strict'
window.dustDesk=(()=>{
 const $=id=>document.getElementById(id), root=$('reviewDesk')
 const url='/team/api/dust-reviews', fmt=n=>n.toLocaleString('en-US')
 const states={pending:'待复核',held:'已挂起',accepted:'扬尘通过',rejected:'已驳回'}
 const names={ok:'已核对',issue:'需返修','':'待核对'}
 const query=new URLSearchParams(location.search)
 let account,api,classic,review=null,items=[],pos=0,target=0,ready=false,mode='mask',wire=null
 let epoch=0,selection=0,serial=0,pollTimer,tickTimer,slideTimer,playing=false,saving=false
 let light=false,projection=null,cloudJob,photoJob,sourceJob,poseTimer,photoURL,sourceURL
 let yaw=0,pitch=.89,zoom=1,shiftX=0,shiftY=0,drag,queued=false
 const notes=new Map(),cache=new Map(),photos=new Map()
 const pretty=f=>String(f.id).padStart(8,'0')
 const set=(id,value)=>$(id).textContent=value
 const note=s=>set('drMsg',s)
 const bind=(id,fn)=>{$(id).onclick=async()=>{try{await fn()}catch(e){note(e.message)}}}
 const signalId=()=>Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
 const active=()=>!root.hidden&&account
 const frame=()=>review.frames[pos]
 root.innerHTML=`
 <div class="drPanel drQueue">
  <div class="drRow"><b>扬尘专项复核</b><span id="drCount"></span><span class="drSpace"></span><span id="drSync"></span><button id="drReload">刷新</button></div>
  <div class="drRow"><select id="drList" aria-label="已提交的复核包"></select><button id="drLatest" hidden>查看新提交</button></div>
  <div class="drRow" id="drAdmin" hidden><label>共享录制默认验收员</label><select id="drQA"></select><button id="drDefault">保存默认</button><button id="drAssign">改派当前包</button></div>
  <div id="drMsg" role="status"></div>
 </div>
 <section id="drBody" hidden>
  <div class="drRow drSummary"><strong id="drCoverage"></strong><div id="drStats"></div><span class="drSpace"></span><button id="drMissing">下一未标帧</button><button id="drConflict">下一疑点</button><button id="drPending">下一待核对</button></div>
  <div class="drGrid">
   <article class="drPanel drView">
    <div class="drRow"><b id="drFrame"></b><span id="drTag"></span><span id="drTime"></span><span class="drSpace"></span>
     <div id="drModes"><button data-rmode="mask">判尘</button><button data-rmode="only">仅扬尘</button><button data-rmode="clean">去尘</button><button data-rmode="robot">自车重叠</button></div>
    </div>
    <div class="drStage"><canvas id="drCloud" aria-label="已提交的三维扬尘点云"></canvas>
     <div id="drQuality" hidden><button id="drLight">省流视图</button><button id="drFull">完整三维</button></div>
     <div class="drNotice"><span id="drLoad"></span><button id="drRetry" hidden>重新加载点云</button></div>
     <button id="drHome">复位</button><span id="drCounts"></span>
    </div>
    <div class="drRow drLegend"><span class="drDust">● 扬尘</span><span class="drOther">● 非扬尘</span><span class="drMiss" id="drRobot" hidden>● 与自车重叠</span><span class="drSpace"></span><small id="drGestures"></small></div>
   </article>
   <aside class="drPanel drAside">
    <div class="drRow"><b id="drStatus"></b><span class="drSpace"></span><span id="drProgress"></span></div>
    <div id="drPhotoBox"><img id="drPhoto" alt="源录制配图" hidden><small id="drNoPhoto">本帧无配图</small><button id="drRetryPhoto" hidden>重新加载配图</button><button id="drOriginal" hidden>原图 ↗</button></div>
    <dialog id="drPhotoDialog"><div class="drRow"><b id="drSourceTitle"></b><span class="drSpace"></span><button id="drClosePhoto">关闭</button></div><img id="drSource" alt="原始配图" hidden><p id="drSourceMsg"></p><button id="drSourceRetry" hidden>重新加载原图</button></dialog>
    <p id="drIssue"></p>
    <textarea id="drNote" rows="2" maxlength="2000" placeholder="填写问题位置和原因" aria-label="当前帧复核意见"></textarea>
    <div id="drChecks" class="drRow"><button id="drOK" class="drPrimary">核对并下一帧</button><button id="drFlag">记为问题</button><button id="drUndo">撤回</button></div>
    <small id="drAdvice"></small>
   </aside>
  </div>
  <div class="drPanel drTrack">
   <div class="drRow"><button id="drPrev">← 上一帧</button><button id="drPlay">播放</button><button id="drNext">下一帧 →</button><b id="drPos"></b><span class="drSpace"></span><input id="drFind" placeholder="原始帧号" aria-label="原始帧号"><button id="drGo">跳转</button></div>
   <div id="drChart"><canvas id="drBars" aria-label="逐点扬尘数、帧标签和审核结果"></canvas><span id="drCursor"></span></div>
   <input type="range" id="drRange" aria-label="拖动浏览整包帧" min="0" value="0" step="1">
   <div class="drRow drLegend"><small>柱高为尘点数　色带为帧标签</small><span class="drDust">■ dust</span><span class="drClear">■ clear</span><span class="drMiss">■ 未标</span><span class="drSpace"></span><small>白线定位当前帧 · 底部绿点已核对，红点需返修</small></div>
  </div>
  <div class="drPanel drEnd"><div class="drRow"><b id="drDecision"></b><span id="drReason"></span><span class="drSpace"></span><button id="drProblems">下一问题帧</button><button id="drReport">复核清单</button>
  <div id="drActions"><button id="drHold"></button><button id="drReject">驳回返修</button><button id="drAccept" class="drPrimary">扬尘专项通过</button></div></div>
  <details><summary>提交文件与记录</summary><div id="drMeta"></div></details></div>
 </section>`
 const canvas=$('drCloud'),ctx=canvas.getContext('2d',{alpha:true})
 const range=$('drRange')
 function stopPlay(){playing=false;clearTimeout(tickTimer);set('drPlay','播放')}
 function clearFrame(){
   ready=false;wire=projection=null;cloudJob?.abort();photoJob?.abort();serial++;clearTimeout(slideTimer);clearTimeout(poseTimer)
   drag=null
   $('drPhotoDialog').close();clearOriginal()
   $('drOriginal').hidden=$('drRetry').hidden=$('drRetryPhoto').hidden=true
   ctx.clearRect(0,0,canvas.width,canvas.height)
   $('drPhoto').hidden=true;$('drPhoto').removeAttribute('src')
   if(photoURL){URL.revokeObjectURL(photoURL);photoURL=null}
 }
 function stop(){
   ++epoch;++selection;clearInterval(pollTimer);stopPlay();clearFrame()
   account=null;review=null;items=[];cache.clear();photos.clear();notes.clear();$('drList').replaceChildren()
   root.hidden=$('reviewTabs').hidden=$('drBody').hidden=true
   $('classic').hidden=false
   set('drMeta','');$('drNote').value='';note('')
 }
 function changeTab(on){
   stopPlay();root.hidden=!on;$('classic').hidden=on
   $('dustTab').setAttribute('aria-pressed',on);$('oldTab').setAttribute('aria-pressed',!on)
   set('msg','')
 }
 async function start(u,request,legacy){
   stop();account=u;api=request;classic=legacy
   light=!!u.dustOnly
   $('drQuality').hidden=!u.dustOnly
   quality()
   $('reviewTabs').hidden=false
   $('oldTab').hidden=!!u.dustOnly
   const on=u.dustOnly||query.has('review')||(!query.has('rec')&&!query.has('pack')&&u.role==='reviewer')
   changeTab(on)
   $('dustTab').onclick=()=>{changeTab(true);refresh(true).catch(e=>note(e.message))}
   $('oldTab').onclick=()=>{changeTab(false);classic().catch(e=>set('msg',e.message))}
   if(on)await refresh(true)
   if(account)pollTimer=setInterval(()=>{if(active()&&!document.hidden&&!saving)refresh(false).catch(e=>set('drSync',e.message))},u.dustOnly?12000:4000)
   return !on
 }
 document.addEventListener('visibilitychange',()=>{
   if(document.hidden)stopPlay()
   else if(active()&&!saving)refresh().catch(e=>set('drSync',e.message))
 })
 function title(p){
   const date=new Date(p.created*1000).toLocaleString('zh-CN',{hour12:false})
   return p.title+'　·　'+(p.total===1?'单帧 '+p.series.split('/').pop():p.total+' 帧')+'　·　V'+p.version+'　'+states[p.state]+'　·　未标 '+p.missing+'　·　'+date
 }
 let pollId=0,syncing=0
 async function refresh(force=false){
   if(!force&&syncing)return
   const n=++pollId
   syncing=n
   try{await fetchQueue(force,n)}finally{if(syncing===n)syncing=0}
 }
 async function fetchQueue(force,n){
   const el=$('drList'),old=el.value,stamp=epoch
   const res=await api(url)
   if(stamp!==epoch||n!==pollId||!active())return
   const newItem=items.length&&res.items.length&&items[0].id!==res.items[0].id
   const prev=items;items=res.items
   set('drCount',items.length+' 个提交');set('drSync','● 自动同步')
   $('drAdmin').hidden=account.role!=='admin'
   if(res.reviewers){
     const chosen=$('drQA').value||res.default
     $('drQA').replaceChildren(...res.reviewers.map(v=>new Option(v+(v===res.default?' · 默认':''),v)))
     if(chosen)$('drQA').value=chosen
   }
   if(newItem)$('drLatest').hidden=false
   if(!force&&JSON.stringify(prev)===JSON.stringify(items)&&(!items.length||review?.id===el.value))return
   if(!items.length){
     $('drLatest').hidden=true;cache.clear();photos.clear();notes.clear();++selection;clearFrame();stopPlay();review=null;el.replaceChildren(new Option('尚无指派给你的扬尘复核包',''));$('drBody').hidden=true
     $('drAssign').disabled=true
     return
   }
   const wanted=el.value||old||query.get('review')
   const selected=items.find(p=>p.id===wanted)||items[0]
   el.replaceChildren(...items.map(p=>new Option(title(p),p.id)))
   el.value=selected.id
   if(force||review?.id!==selected.id||review.rev!==selected.rev){
     await select(selected.id)
     if(wanted&&wanted!==selected.id)note('原复核包不可见，已显示可访问的最新提交。')
   }
 }
 async function select(id){
   if(!id||!active()||saving)return
   const token=++selection,old=review
   stopPlay();clearFrame();note('正在读取复核包…');$('drBody').hidden=true
   const data=await api(url+'/'+id)
   if(token!==selection||!active())return
   review=data;cache.clear();photos.clear()
   if($('drList').value===items[0]?.id)$('drLatest').hidden=true
   $('drBody').hidden=false;note('')
   const from=query.get('review')===id?data.frames.findIndex(f=>String(f.id)===query.get('frame')):-1
   const i=old?.id===id?pos:from>=0?from:Math.max(0,data.frames.findIndex(f=>!f.status))
   range.max=data.total-1;range.disabled=data.total===1
   $('drStats').replaceChildren()
   for(const [cls,label,value] of [['drDust','dust',data.dust],['drClear','clear',data.clear],['drMiss','未标',data.missing]]){
     const span=document.createElement('b');span.className=cls;span.textContent=label+' '+fmt(value);$('drStats').append(span)
   }
   set('drCoverage',data.missing?'已标 '+(data.total-data.missing)+' / '+data.total+' 帧':'✓ '+data.total+' 帧标签齐全')
   $('drMissing').disabled=!data.missing
   $('drConflict').disabled=!data.frames.some(suspicious)
   $('drMeta').replaceChildren()
   for(const value of [data.file,'SHA-256　'+data.digest,'提交来源　'+(data.author||'共享录制')+'　验收员　'+data.reviewer,
      ...data.history.map(h=>new Date(h.at*1000).toLocaleString()+'　'+h.actor+'　'+({submit:'提交',reject:'驳回',accept:'通过',hold:'挂起',resume:'恢复',assign:'改派'}[h.action]||h.action))]){
     const line=document.createElement('p');line.textContent=value;$('drMeta').append(line)
   }
   if(old?.id!==id)resetView()
   updateProgress();go(i)
 }
 function suspicious(f){return f.robotDust>0||f.tag==='dust'&&!f.dust||f.tag==='clear'&&f.dust>0||!f.tag&&f.dust>0}
 function updateProgress(){
   const p=review,ok=p.frames.filter(f=>f.status==='ok').length,bad=p.frames.filter(f=>f.status==='issue').length
   set('drProgress','核对 '+ok+' / '+p.total+' · 问题 '+bad)
   set('drDecision',states[p.state]);set('drHold',p.state==='held'?'恢复复核':'挂起')
   const locked=!['pending','held'].includes(p.state)
   $('drActions').hidden=account.role!=='reviewer'||locked
   $('drAssign').disabled=locked
   $('drHold').disabled=saving
   $('drAccept').disabled=saving||p.state!=='pending'||ok!==p.total||!!p.missing
   $('drReject').disabled=saving||p.state!=='pending'||!bad
   $('drProblems').disabled=!bad;$('drPending').disabled=ok+bad===p.total
   set('drReason',locked?(p.state==='rejected'?'请按问题帧修订后重新提交。':'仅限本版本的扬尘复核。'):
     p.missing?'缺少 '+p.missing+' 帧标签，补齐并重提后才能通过。':bad?'有 '+bad+' 帧待返修。':ok<p.total?'逐帧核对完成后可通过。':'全部帧已核对。')
   timeline()
 }
 function controls(){
   if(!review)return
   const f=frame(),edit=account.role==='reviewer'&&review.state==='pending'
   $('drChecks').hidden=!edit
   $('drNote').readOnly=!edit;$('drNote').disabled=saving||!ready
   $('drOK').disabled=saving||!ready||!f.tag
   $('drFlag').disabled=saving||!ready
   $('drUndo').disabled=saving||!ready||!f.status
   set('drAdvice',edit?(!f.tag?'未标帧请记录问题，驳回后由标注端补齐。':'逐帧核对，浏览和播放不会自动通过。'):'只读快照 · '+states[review.state])
   set('drStatus',names[f.status])
 }
 function timeline(){
   if(!review||!active())return
   const bars=$('drBars'),c=bars.getContext('2d'),frames=review.frames
   const w=bars.width=Math.max(bars.clientWidth*2,frames.length),h=bars.height=122
   const dx=w/frames.length,peak=Math.max(1,...frames.map(f=>f.dust))
   frames.forEach((f,i)=>{
     const x=Math.floor(i*dx),width=Math.ceil(dx)
     c.fillStyle=f.dust?'#f7a24d':'#435474'
     const v=3+Math.round(f.dust/peak*73)
     c.fillRect(x,77-v,width,v)
     c.fillStyle=tagColor(f.tag);c.fillRect(x,83,width,24)
     if(f.status){c.fillStyle=f.status==='ok'?'#92fc99':'#ff4469';c.fillRect(x,111,width,10)}
   })
 }
 const tagColor=t=>t==='dust'?'#ffab49':t==='clear'?'#5ee3cf':'#ff638b'
 function move(i){
   target=Math.max(0,Math.min(review.total-1,i))
   range.value=target
   $('drCursor').style.left=(target+.5)*100/review.total+'%'
   set('drPos',(target+1)+' / '+review.total)
   $('drPrev').disabled=target===0;$('drNext').disabled=target===review.total-1
   $('drPlay').disabled=review.total===1
 }
 function go(i,play=false,delay=0){
   if(!review||saving)return
   if(!play)stopPlay()
   clearFrame();move(i);pos=target
   const f=frame(),token=serial
   set('drFrame','帧 '+pretty(f));set('drTag',f.tag||'未标');$('drTag').style.color=tagColor(f.tag)
   set('drTime',(f.t!=null?f.t.toFixed(2)+' s · ':'')+'r'+f.rev)
   set('drCounts',fmt(f.dust)+' / '+fmt(f.points)+' 点　'+(100*f.dust/f.points).toFixed(2)+'% 扬尘')
   const alerts=[]
   if(!f.tag)alerts.push('缺少帧级 dust / clear')
   if(f.tag==='clear'&&f.dust)alerts.push('clear 帧仍有尘点')
   if(f.tag==='dust'&&!f.dust)alerts.push('dust 帧无尘点')
   if(f.robotDust)alerts.push(fmt(f.robotDust)+' 个尘点与自车重叠')
   if(f.source&&!f.rev)alerts.push('无逐点修订，零值不能证明无尘')
   set('drIssue',alerts.join('。')||'未触发自动提示，仍需看图核对。')
   $('drNote').value=notes.get(review.id+':'+pos)??f.note
   $('drNoPhoto').hidden=false;set('drNoPhoto',f.image?'载入配图…':'本帧无源配图')
   set('drLoad','正在载入…');controls()
   slideTimer=setTimeout(()=>loadFrame(token,play),delay)
 }
 // Retry idle or interrupted transfers. Only join byte ranges when the server
 // confirms the same ETag, review, frame and byte offset.
 async function asset(kind,r,i,job,status,query=''){
   const path=url+'/'+r.id+'/'+kind+'/'+i+query,signal=job.signal
   let parts=[],offset=0,etag='',total=0
   for(let attempt=0;attempt<4;attempt++){
     if(signal.aborted)throw Error('已切帧')
     const ctrl=new AbortController(),cancel=()=>ctrl.abort()
     let timer
     function arm(){clearTimeout(timer);timer=setTimeout(cancel,25000)}
     signal.addEventListener('abort',cancel,{once:true})
     arm()
     try{
       const headers=offset&&etag?{Range:'bytes='+offset+'-','If-Range':etag}:{}
       const res=await fetch(path,{signal:ctrl.signal,headers})
       const h=k=>res.headers.get(k)
       if(!res.ok){
         if(res.status===401||res.status===403)refresh(true).catch(()=>{})
         const msg=(await res.json().catch(()=>null))?.error||'请求失败 '+res.status
         throw Object.assign(Error(msg),{permanent:res.status<500})
       }
       const f=r.frames[i]
       if(h('X-Review')!==r.id||h('X-Index')!==String(i)||
          (kind!=='photo'&&kind!=='thumb'&&(h('X-Points')!==String(f.points)||h('X-Dust')!==String(f.dust))))
         throw Object.assign(Error('数据与当前帧不符'),{permanent:true})
       if(res.status===206){
         if(!etag||h('ETag')!==etag||h('Content-Range')!=='bytes '+offset+'-'+(total-1)+'/'+total)
           throw Object.assign(Error('续传校验失败'),{permanent:true})
       }else{
         parts=[];offset=0;etag=h('ETag')
         total=h('Content-Encoding')?0:Number(h('Content-Length'))
       }
       const reader=res.body.getReader()
       for(;;){
         const {value,done}=await reader.read()
         if(done)break
         arm()
         parts.push(value);offset+=value.length
         if(total&&!signal.aborted)status(Math.min(99,Math.floor(100*offset/total))+'%')
       }
       if(total&&total!==offset)throw Error('分帧数据不完整')
       return new Blob(parts,{type:h('Content-Type')})
     }catch(e){
       ctrl.abort()
       if(signal.aborted||e.permanent)throw e
       if(attempt===3)throw Error('网络中断，请重试')
       status((offset&&etag?'断点续传':'连接重试')+' '+(attempt+1)+'/3')
       await new Promise(resolve=>setTimeout(resolve,500*2**attempt))
     }finally{
       signal.removeEventListener('abort',cancel)
       clearTimeout(timer)
     }
   }
 }
 function remember(map,key,data){
   map.set(key,data)
   if(map.size>10)map.delete(map.keys().next().value)
 }
 function clearOriginal(){
   sourceJob?.abort()
   $('drSource').hidden=true;$('drSource').removeAttribute('src')
   if(sourceURL){URL.revokeObjectURL(sourceURL);sourceURL=null}
 }
 async function original(){
   if(!review||!frame().image)return
   stopPlay();clearOriginal()
   const job=sourceJob=new AbortController()
   const dialog=$('drPhotoDialog')
   if(!dialog.open)dialog.showModal()
   set('drSourceTitle','帧 '+pretty(frame())+' · 原始配图')
   $('drSourceRetry').hidden=true
   set('drSourceMsg','正在载入原图…')
   try{
     const blob=account.dustOnly?await asset('photo',review,pos,job,s=>set('drSourceMsg','原图 · '+s)):photos.get(review.id+'/'+pos)
     if(job.signal.aborted)return
     const img=$('drSource')
     img.src=sourceURL=URL.createObjectURL(blob)
     await img.decode()
     if(job.signal.aborted)return
     img.hidden=false;set('drSourceMsg','')
   }catch(e){if(!job.signal.aborted){set('drSourceMsg',e.message);$('drSourceRetry').hidden=false}}
 }
 $('drPhotoDialog').onclose=clearOriginal
 $('drClosePhoto').onclick=()=>$('drPhotoDialog').close()
 $('drOriginal').onclick=$('drPhoto').onclick=$('drSourceRetry').onclick=original
 async function loadPhoto(){
   if(!frame().image)return
   photoJob?.abort()
   const r=review,i=pos,key=r.id+'/'+i,job=photoJob=new AbortController()
   const img=$('drPhoto')
   $('drRetryPhoto').hidden=true
   set('drNoPhoto','正在载入配图…')
   try{
     const blob=photos.get(key)||await asset(account.dustOnly?'thumb':'photo',r,i,job,s=>set('drNoPhoto','配图 · '+s))
     if(job.signal.aborted)return
     if(photoURL)URL.revokeObjectURL(photoURL)
     img.src=photoURL=URL.createObjectURL(blob)
     await img.decode()
     if(job.signal.aborted)return
     remember(photos,key,blob)
     img.hidden=$('drOriginal').hidden=false;$('drNoPhoto').hidden=true
   }catch(e){
     if(job.signal.aborted)return
     set('drNoPhoto',e.message);$('drRetryPhoto').hidden=false
   }
 }
 $('drRetryPhoto').onclick=loadPhoto
 function quality(){
   $('drLight').setAttribute('aria-pressed',light);$('drFull').setAttribute('aria-pressed',!light)
   set('drGestures',light?'全点投影 · 拖动松开后更新 · Shift 平移 · 滚轮缩放':'拖动旋转 · Shift 拖动平移 · 滚轮缩放')
   canvas.classList.toggle('drProjected',light)
 }
 function switchQuality(next){
   if(!review||saving||next===light)return
   const scale=Math.min(canvas.clientWidth/720,canvas.clientHeight/360)||1
   shiftX*=next?1/scale:scale;shiftY*=next?1/scale:scale
   light=next;quality();go(pos)
 }
 $('drLight').onclick=()=>switchQuality(true)
 $('drFull').onclick=()=>switchQuality(false)
 $('drRetry').onclick=()=>loadCloud(false)
 async function loadFrame(token,play){
   if(token!==serial||!review)return
   const photo=loadPhoto()
   await loadCloud(play,photo)
 }
 async function decodePlanes(blob,n){
   const stream=blob.stream().pipeThrough(new DecompressionStream('gzip'))
   const planes=new Uint8Array(await new Response(stream).arrayBuffer())
   if(planes.length!==13*n)throw Error('点云长度不符')
   const bytes=new Uint8Array(planes.length)
   for(let j=0;j<13;j++)for(let k=0;k<n;k++)bytes[13*k+j]=planes[j*n+k]
   return bytes.buffer
 }
 async function loadCloud(play,photo){
   if(!review||saving)return
   cloudJob?.abort()
   const job=cloudJob=new AbortController(),r=review,i=pos,f=frame()
   const kind=light?'projection':account.dustOnly&&typeof DecompressionStream==='function'?'packed':'points'
   const query=light?'?'+new URLSearchParams({yaw,pitch,zoom,dx:shiftX,dy:shiftY}):''
   const key=kind+'/'+r.id+'/'+i+query
   ready=false;controls();$('drRetry').hidden=true
   const label=light?'省流视图':'完整三维'
   set('drLoad','正在载入'+label+'…')
   try{
     let data=cache.get(key)
     if(!data){
       const blob=await asset(kind,r,i,job,s=>set('drLoad',label+' · '+s),query)
       if(job.signal.aborted)return
       const b=kind==='packed'?await decodePlanes(blob,f.points):await blob.arrayBuffer()
       if(job.signal.aborted)return
       if(b.byteLength!==(light?720*360:f.points*13))throw Error('点云与当前帧不符')
       data=light?new Uint8Array(b):unpack(b,f)
       remember(cache,key,data)
     }
     if(job.signal.aborted)return
     if(light)projection=data
     else wire=data
     ready=true;set('drLoad','');controls();draw()
     if(!play||!playing||i===r.total-1)history.replaceState(null,'','?review='+r.id+'&frame='+encodeURIComponent(f.id))
     if(play&&playing){
       if(account.dustOnly)await photo
       if(job.signal.aborted||!playing)return
       if(i===r.total-1)stopPlay()
       else tickTimer=setTimeout(()=>go(i+1,true),160)
     }
   }catch(e){
     if(!job.signal.aborted){stopPlay();set('drLoad',e.message);$('drRetry').hidden=false}
   }
 }
 function unpack(b,f){
   const d=new DataView(b),v=new Float32Array(4*f.points)
   let dust=0
   for(let j=0,k=0;j<v.length;j+=4,k+=13){
     const x=d.getFloat32(k,true),y=d.getFloat32(k+4,true),z=d.getFloat32(k+8,true),mask=d.getUint8(k+12)
     v[j]=-.00822584*x+.99996617*y
     v[j+1]=.67552788*x+.00555697*y+.7373135*z
     v[j+2]=.73728856*x+.00606502*y-.67555074*z+2.201824
     v[j+3]=mask;dust+=mask&1
   }
   if(dust!==f.dust)throw Error('逐点扬尘数量与快照不符')
   return v
 }
 function resetView(){yaw=0;pitch=.89;zoom=1;shiftX=shiftY=0}
 function updatePose(delay=0){
   if(!light)return draw()
   if(!review||saving||!projection)return
   stopPlay();clearTimeout(poseTimer);cloudJob?.abort()
   ready=false;controls();set('drLoad','更新视角…')
   poseTimer=setTimeout(()=>loadCloud(false),delay)
 }
 function paintProjection(){
   const w=canvas.width=720,h=canvas.height=360
   const img=ctx.createImageData(w,h),dst=new Uint32Array(img.data.buffer)
   for(let k=0;k<projection.length;k++){
     const v=projection[k],top=v&3
     if(!top)continue
     if(mode==='only'){if(v&4)dst[k]=0xff2c9bff}
     else if(mode==='clean'){if(v&8)dst[k]=0xffffb562}
     else if(mode==='robot')dst[k]=top===3?0xff8750ff:0xff95765b
     else dst[k]=top>1?0xff2c9bff:0xffffb562
   }
   ctx.putImageData(img,0,0)
 }
 function draw(){
   if(queued)return
   queued=true
   requestAnimationFrame(()=>{
     queued=false
     if(!active())return
     if(light&&projection)return paintProjection()
     if(!wire)return
     const ratio=Math.min(2,window.devicePixelRatio||1),w=canvas.width=Math.max(1,Math.floor(canvas.clientWidth*ratio)),h=canvas.height=Math.max(1,Math.floor(canvas.clientHeight*ratio))
     const img=ctx.createImageData(w,h),dst=new Uint32Array(img.data.buffer),depth=new Float32Array(w*h)
     depth.fill(-Infinity)
     const s=Math.sin(yaw),c=Math.cos(yaw),p=Math.sin(pitch),q=Math.cos(pitch),scale=Math.min(w/12,h/6)*zoom
     const ox=w*.5+shiftX*ratio,oy=h*.55+shiftY*ratio,side=Math.ceil(ratio)
     for(let j=0;j<wire.length;j+=4){
       const mask=wire[j+3],dust=mask&1,robot=mask&2
       if((mode==='clean'&&dust)||(mode==='only'&&!dust))continue
       const x=wire[j],y=wire[j+1]-1.85,z=wire[j+2]-.72
       if(!Number.isFinite(x+y+z))continue
       const d=x*s+y*c,u=Math.floor(ox+scale*(x*c-y*s)),v=Math.floor(oy-scale*(p*d+q*z))
       if(u<0||v<0||u>=w-side||v>=h-side)continue
       const t=z*p-d*q,hot=mode==='robot'&&dust&&robot
       const color=hot?0xff8750ff:mode==='robot'?0xff95765b:dust?0xff2c9bff:0xffffb562
       for(let dy=0;dy<side;dy++)for(let dx=0;dx<side;dx++){
         const k=(v+dy)*w+u+dx
         if(depth[k]<t){depth[k]=t;dst[k]=color}
       }
     }
     ctx.putImageData(img,0,0)
   })
 }
 new ResizeObserver(()=>{draw();timeline()}).observe(canvas)
 canvas.onpointerdown=e=>{if((!wire&&!projection)||saving)return;stopPlay();canvas.setPointerCapture(e.pointerId);drag={x:e.clientX,y:e.clientY,yaw,pitch,shiftX,shiftY,pan:e.shiftKey||e.button===2}}
 canvas.onpointermove=e=>{
   if(!drag)return
   const x=e.clientX-drag.x,y=e.clientY-drag.y
   const ratio=light?Math.min(canvas.clientWidth/720,canvas.clientHeight/360):1
   if(drag.pan){shiftX=drag.shiftX+x/ratio;shiftY=drag.shiftY+y/ratio}
   else{yaw=drag.yaw+x*.01;pitch=drag.pitch+y*.01}
   if(light){drag.changed=true;set('drLoad','松开后更新视角')}
   else draw()
 }
 canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=()=>{if(drag?.changed)updatePose();drag=null}
 canvas.oncontextmenu=e=>e.preventDefault()
 canvas.onwheel=e=>{e.preventDefault();if(saving||(!wire&&!projection))return;zoom=Math.max(.08,Math.min(22,zoom*Math.exp(-e.deltaY*.001)));updatePose(220)}
 canvas.ondblclick=$('drHome').onclick=()=>{if(saving||(!projection&&!wire))return;resetView();updatePose()}
 for(const btn of $('drModes').children)btn.onclick=()=>{
   mode=btn.dataset.rmode
   for(const b of $('drModes').children)b.setAttribute('aria-pressed',b===btn)
   $('drRobot').hidden=mode!=='robot'
   root.querySelector('.drLegend .drDust').hidden=['clean','robot'].includes(mode)
   root.querySelector('.drLegend .drOther').hidden=['only','robot'].includes(mode)
   draw()
 }
 $('drModes').firstElementChild.click()
 function seek(predicate){
   for(let j=1;j<=review.total;j++){
     const i=(target+j)%review.total
     if(predicate(review.frames[i])){go(i);break}
   }
 }
 bind('drLatest',()=>{$('drList').selectedIndex=0;return select($('drList').value)})
 $('drList').onchange=()=>select($('drList').value).catch(e=>note(e.message))
 bind('drReload',()=>refresh(true))
 bind('drDefault',async()=>{await api(url+'/default',{reviewer:$('drQA').value});await refresh(true);note('已保存默认验收员')})
 bind('drAssign',()=>save('assign',{reviewer:$('drQA').value}))
 bind('drPrev',()=>go(target-1));bind('drNext',()=>go(target+1))
 bind('drMissing',()=>seek(f=>!f.tag));bind('drConflict',()=>seek(suspicious))
 bind('drPending',()=>seek(f=>!f.status));bind('drProblems',()=>seek(f=>f.status==='issue'))
 bind('drPlay',()=>{
   if(playing){stopPlay();if(ready)history.replaceState(null,'','?review='+review.id+'&frame='+encodeURIComponent(frame().id));return}
   if(saving)return
   playing=true;set('drPlay','暂停');go(target===review.total-1?0:target+1,true)
 })
 range.oninput=()=>{if(!saving)go(+range.value,false,65)}
 range.onchange=()=>{if(!ready&&!saving)go(+range.value)}
 const bars=$('drBars')
 function scrub(e){
   const box=bars.getBoundingClientRect()
   go(Math.floor((e.clientX-box.left)/box.width*review.total),false,e.type==='pointerup'?0:65)
 }
 bars.onpointerdown=e=>{bars.setPointerCapture(e.pointerId);scrub(e)}
 bars.onpointermove=e=>{if(bars.hasPointerCapture(e.pointerId))scrub(e)}
 bars.onpointerup=scrub
 bind('drGo',()=>{
   const id=$('drFind').value.trim(),i=review.frames.findIndex(f=>String(f.id)===id||f.frame===id||(/^\d+$/.test(id)&&Number(id)===f.id))
   if(i<0)return note('当前包找不到这个帧号')
   note('');go(i)
 })
 $('drFind').onkeydown=e=>{if(e.key==='Enter')$('drGo').click()}
 document.addEventListener('keydown',e=>{
   if(!active()||!review||$('drBody').hidden||$('drPhotoDialog').open||e.target.matches('textarea,input,select')||e.altKey||e.ctrlKey||e.metaKey)return
   if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();go(target+(e.key==='ArrowLeft'?-1:1))}
   if(e.key===' '){e.preventDefault();if(!e.repeat)$('drPlay').click()}
 })
 $('drNote').oninput=()=>notes.set(review.id+':'+pos,$('drNote').value)
 async function save(action,fields={}){
   if(saving||!review)return
   stopPlay()
   const r=review,i=pos
   if(action==='check'&&!ready)return
   if(action==='check'&&fields.status==='issue'&&!fields.note.trim())return note('请填写当前帧的问题说明')
   if(['accept','reject','assign'].includes(action)&&!confirm(({accept:'确认本版本全部帧的扬尘审核通过？',reject:'确认按记录的问题帧驳回本版本？',assign:'确认改派此包？原验收员将失去访问权限。'})[action]))return
   saving=true;controls();updateProgress();note('正在保存…')
   range.disabled=$('drList').disabled=$('drReload').disabled=true
   try{
     const result=await api(url+'/'+r.id,{action,rev:r.rev,nonce:signalId(),...fields})
     if(review!==r)return
     r.rev=result.rev;r.state=result.state
     if(action==='check'){
       notes.delete(r.id+':'+i)
       Object.assign(r.frames[i],{status:fields.status,note:fields.note})
       set('drStatus',names[fields.status]);$('drNote').value=fields.note
       note('已保存帧 '+pretty(r.frames[i])+' 的复核结果')
     }else {saving=false;await refresh(true)}
   }finally{
     saving=false;$('drList').disabled=$('drReload').disabled=false
     if(review){range.disabled=review.total===1;controls();updateProgress()}
   }
   if(action==='check'&&fields.status==='ok'&&review===r&&pos===i)seek(f=>!f.status)
 }
 bind('drOK',()=>save('check',{index:pos,status:'ok',note:$('drNote').value}))
 bind('drFlag',()=>save('check',{index:pos,status:'issue',note:$('drNote').value}))
 bind('drUndo',()=>save('check',{index:pos,status:'',note:''}))
 bind('drHold',()=>save(review.state==='held'?'resume':'hold'))
 bind('drAccept',()=>save('accept'))
 bind('drReject',()=>save('reject'))
 bind('drReport',()=>{
   const blob=new Blob([JSON.stringify(review,null,2)],{type:'application/json'})
   const a=document.createElement('a');a.href=URL.createObjectURL(blob)
   a.download='dust-review-'+review.id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1500)
 })
 return {start,stop}
})()
