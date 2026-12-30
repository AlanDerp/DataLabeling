// A view mode belongs to the timeline. A mask belongs to exactly one frame.
export function setupDust(ctx){
 const $=id=>document.getElementById(id), cloud=ctx.cloud
 const modes=[...document.querySelectorAll('[data-dust]')]
 const fmt=n=>n.toLocaleString('en-US')
 const cache=new Map()
 let selected=null, job=null, pending=null, count=0
 function idle(){
   $('dustBar').classList.remove('active')
   $('runDust').disabled=!!ctx.legacy()
   $('dustModes').hidden=$('applyDust').hidden=$('closeDust').hidden=$('retryDust').hidden=true
   $('dustInfo').textContent=ctx.legacy()?'旧任务缺少原始掩码，暂不支持 V2':'双帧融合 V2 · 切帧时保持预览模式'
   $('dustInfo').title=''
 }
 function close(){
   if(!selected)return
   job?.abort()
   job=selected=pending=cloud.dustMask=cloud.dustMode=null
   idle()
   cloud.render()
   ctx.syncUrl()
 }
 function mode(m){
   selected=m
   cloud.dustMode=pending?m:null
   for(const b of modes)b.setAttribute('aria-pressed',b.dataset.dust===m)
   $('applyDust').disabled=m==='before'||!count||!pending||!!job
   cloud.render()
   ctx.syncUrl()
 }
 function update(){
   if(!pending)return
   count=0
   const labels=ctx.labels()
   for(let i=0;i<pending.mask.length;i++)if(pending.mask[i]&&!(labels[i]&8)&&ctx.inScope(i))count++
   $('dustInfo').textContent=pending.summary+' · 可新增 '+fmt(count)
   $('applyDust').disabled=!count||selected==='before'||!!job
 }
 async function read(state,signal){
   const key=state.url
   if(cache.has(key))return cache.get(key)
   const r=await ctx.request(key,'',signal)
   const mask=new Uint8Array(await r.arrayBuffer())
   const get=k=>r.headers.get('X-'+k)
   if(get('Frame')!==String(state.id)||mask.length!==state.n||get('Model')!=='fusion-v2')
     throw Error('分割结果与当前帧不符，已丢弃')
   const prev=get('Previous'), n=+get('Dust')
   if(mask.some(v=>v>1)||mask.reduce((a,b)=>a+b,0)!==n)throw Error('扬尘掩码校验失败')
   const result={mask,summary:(prev==='single'?'V2 单帧回退':'V2 前帧 '+prev)+' · 判尘 '+fmt(n),
     title:'有效非自车点 '+fmt(+get('Usable'))+' · 阈值 '+Number(get('Threshold')).toFixed(2)+' · 只新增当前帧裁剪和高度范围内的扬尘标记'}
   cache.set(key,result)
   if(cache.size>24)cache.delete(cache.keys().next().value)
   return result
 }
 // Load in parallel with the cloud. Only the winning navigation can install the result.
 async function prepare(i){
   if(!selected||ctx.legacy())return null
   job?.abort()
   const owner=job=new AbortController()
   $('applyDust').disabled=true
   $('retryDust').hidden=true
   const state=ctx.snapshot(i)
   try{return {owner,data:await read(state,owner.signal)}}
   catch(e){return {owner,error:e.message}}
 }
 function install(result){
   if(!result||!selected||result.owner!==job)return
   job=null
   pending=result.data||null
   cloud.dustMask=pending?.mask||null
   $('dustInfo').title=pending?.title||result.error
   $('retryDust').hidden=!!pending
   $('applyDust').hidden=!pending
   if(pending)update()
   else{
     ctx.stop()
     $('dustInfo').textContent='识别失败 · 本帧显示原标注'
     ctx.toast(result.error)
   }
   mode(selected)
 }
 function frame(rec,id,result){
   if(ctx.legacy())close()
   if(selected)install(result)
   else idle()
   const original=$('original')
   original.hidden=!new URLSearchParams(location.search).has('compare')||rec.startsWith('P')||!['127.0.0.1','localhost'].includes(location.hostname)
   if(!original.hidden)original.href='http://'+location.hostname+':8788/?'+new URLSearchParams({rec,frame:id})
 }
 async function run(m='mask'){
   ctx.stop()
   if(ctx.legacy())return
   if(!ctx.available())return ctx.toast('请先完成当前操作或取消选区')
   $('runDust').disabled=true
   $('dustBar').classList.add('active')
   $('dustModes').hidden=$('closeDust').hidden=false
   $('dustInfo').textContent='正在识别扬尘…'
   mode(m)
   install(await prepare())
 }
 $('applyDust').onclick=()=>{
   ctx.stop()
   if(!pending||job||!ctx.available()||selected==='before')return
   update()
   if(!count)return
   ctx.commit(pending.mask)
   update()
 }
 $('runDust').onclick=()=>run()
 $('closeDust').onclick=close
 $('retryDust').onclick=()=>run(selected)
 for(const b of modes)b.onclick=()=>mode(b.dataset.dust)
 return {close,run,prepare,frame,update,active:()=>!!selected,mode:()=>selected}
}
