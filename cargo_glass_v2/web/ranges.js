// Timeline frame tags are separate from annotation masks and point labels.
const $=id=>document.getElementById(id)
export function setupRanges(ctx){
 let a=null,b=null,tags,gesture=null,pending=null,restore='',current=-1
 const lane=$('tagLane'),overlay=$('keySelection')
 const selected=()=>a!==null&&b!==null
 const bounds=()=>[Math.min(a,b),Math.max(a,b)]
 const find=i=>tags.ranges.find(s=>s.first<=i&&i<=s.last)
 function reset(){
  tags=ctx.meta().tags;a=b=gesture=null;restore='';current=-1
 }
 function update(i=current){
  current=i
  const active=find(i),has=selected(),partial=a!==null||b!==null
  const badge=$('currentTag')
  badge.textContent='当前 · '+(active?active.label:'未标')
  badge.className=active?.label||''
  for(const [id,value] of [['keyIn',a],['keyOut',b]]){
   const el=$(id)
   el.classList.toggle('set',value!==null)
   el.querySelector('span').textContent=value===null?'':'#'+(value+1)
   el.title=value===null?'将当前帧设为'+(id==='keyIn'?'起点':'终点'):'帧 '+ctx.frames()[value].id+' · 点击改为当前帧'
   el.disabled=!!pending
  }
  const [lo,hi]=bounds()
  $('rangeInfo').textContent=pending?'处理中…':has?'已选 '+(hi-lo+1)+' 帧（含首尾）':partial?'移动到另一个关键帧':'拖动下方标注轨选区间'
  $('rangeInfo').title=has?'帧 '+ctx.frames()[lo].id+' 至 '+ctx.frames()[hi].id:'可用 I、O 设起止帧，也可按住 Shift 拖动时间轴'
  for(const name of ['tagClear','tagDust','untag'])$(name).disabled=!!pending||!has
  $('untag').disabled||=!tags.ranges.some(t=>t.first<=hi&&lo<=t.last)
  $('cancelRange').disabled=!!pending||!partial
  $('undoRange').disabled=!!pending||!restore
  $('undoRange').textContent=restore||'撤销'
  $('tagExport').disabled=!!pending
  const done=tags.ranges.reduce((n,s)=>n+s.last-s.first+1,0)
  $('tagCount').textContent=done+' / '+ctx.frames().length+' 帧'
 }
 function mark(which){
  if(pending||!ctx.ready()||gesture)return
  ctx.stop()
  if(which==='in')a=current
  else b=current
  if(selected())[a,b]=bounds()
  paintSelection();update()
 }
 function cancel(){
  if(pending)return
  a=b=gesture=null;paintSelection();update()
 }
 function pos(i){return ctx.pct(ctx.frames()[i].t)}
 function edge(i,dir){
  const {start,end}=ctx.window()
  if(i<=start&&dir<0)return 0
  if(i>=end&&dir>0)return 100
  const t=ctx.frames()[i].t,dt=ctx.frames()[i+dir].t-t
  return ctx.pct(t+Math.sign(dt)*Math.min(.075,Math.abs(dt)/2))
 }
 function span(host,lo,hi,style){
  const {start,end}=ctx.window()
  if(lo>end||hi<start)return
  const el=document.createElement('span')
  const l=edge(Math.max(lo,start),-1),r=edge(Math.min(hi,end),1)
  el.className=style
  el.style.left=l+'%';el.style.width=Math.max(0,r-l)+'%'
  host.append(el)
  return el
 }
 function paintSelection(){
  overlay.replaceChildren()
  if(selected())span(overlay,...bounds(),'keySpan')
  const {start,end}=ctx.window()
  for(const i of new Set([a,b])){
   if(i===null||i<start||i>end)continue
   const el=document.createElement('i')
   el.className='pin';el.style.left=pos(i)+'%'
   overlay.append(el)
  }
 }
 function draw(){
  lane.replaceChildren()
  const frames=ctx.frames()
  for(const r of tags.ranges){
   const node=span(lane,r.first,r.last,'tagSpan '+r.label)
   if(!node)continue
   node.dataset.first=r.first
   if(node.offsetWidth>40)node.textContent=r.label
   if(node.offsetWidth>52)node.classList.add('withPins')
   node.title=r.label+' · '+frames[r.first].id+' – '+frames[r.last].id+' · '+(r.last-r.first+1)+' 帧，点击重选'
  }
  paintSelection();update()
 }
 function begin(e,i){
  if(!e.shiftKey&&!lane.contains(e.target))return false
  if(pending)return true
  gesture={x:e.clientX,first:i,hit:e.target.dataset.first,original:[a,b],moved:false,force:e.shiftKey}
  a=b=i;paintSelection();update()
  return true
 }
 function drag(e,i,done){
  if(!gesture)return false
  gesture.moved||=Math.abs(e.clientX-gesture.x)>3
  a=gesture.first;b=i
  if(done){
   const existing=!gesture.moved&&!gesture.force&&find(gesture.hit===undefined?i:Number(gesture.hit))
   if(existing){a=existing.first;b=existing.last}
   else [a,b]=bounds()
   gesture=null
  }
  paintSelection();update()
  if(done&&i!==current)ctx.go(i)
  return true
 }
 function abort(){
  if(!gesture)return
  ;[a,b]=gesture.original;gesture=null;paintSelection();update()
 }
 async function send(label){
  if(pending||gesture)return
  if(!ctx.ready()||ctx.blocked())return ctx.toast('请等待当前帧加载或操作完成后再标记')
  if(!selected()&&!['restore','export'].includes(label))return
  ctx.stop()
  const url='/api/tags/'+ctx.meta().rec
  const [first,last]=bounds()
  const job={rev:tags.rev,label,first,last}
  // Hold navigation until the server has accepted the exact displayed recording and revision.
  pending=(async()=>{
   if(ctx.meta().pack){
    if(!await ctx.flushPoints())return false
    job.packRev=ctx.revision()
   }
   try{
    const result=await ctx.json(url,JSON.stringify(job))
    if(label==='export'){
     ctx.modal('帧标签已导出','<p>按时间轴顺序逐帧导出，未标帧留空。文件保存在主机。</p><code id="csvPath"></code>')
     $('csvPath').textContent='状态目录/'+result.path
     return true
    }
    if(result.packRev!==undefined)ctx.saved(result.packRev)
    tags=ctx.meta().tags=result
    restore=label==='restore'&&restore==='撤销'?'重做':'撤销'
    a=b=null;draw()
    ctx.toast(label==='restore'?'已恢复上一状态':(last-first+1)+' 帧 · '+(label==='remove'?'已移除标签':label+' 已保存'))
    return true
   }catch(e){
    if(e.status===409){
     try{tags=ctx.meta().tags=await ctx.json(url);restore='';draw()}catch{}
     ctx.toast(ctx.meta().pack?'任务已变化，请重新打开任务':'已载入其他窗口的帧标签，请核对选区再保存')
    }else ctx.toast('帧标签操作失败 · '+e.message)
    return false
   }
  })()
  update()
  try{await pending}finally{pending=null;update()}
 }
 $('keyIn').onclick=()=>mark('in');$('keyOut').onclick=()=>mark('out')
 $('cancelRange').onclick=cancel
 for(const [id,label] of Object.entries({tagClear:'clear',tagDust:'dust',untag:'remove',undoRange:'restore',tagExport:'export'}))
  $(id).onclick=()=>send(label)
 return {draw,reset,update,drag,begin,abort,busy:()=>!!pending,wait:()=>pending||true,
  key(e){
   if(!tags||e.ctrlKey||e.metaKey||e.altKey)return false
   const k=e.key.toLowerCase()
   if(k==='escape'&&(a!==null||b!==null)){cancel();return true}
   if(k==='i'||k==='o'){mark(k==='i'?'in':'out');return true}
   return false
  }}
}
