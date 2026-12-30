'use strict';
const $=id=>document.getElementById(id), text=(id,value)=>$(id).textContent=value;
let user,task,bitmap,vertices=[],stamp=0,feedback=null,busy=false,retry=null;
const roles={admin:'管理员',annotator:'标注员',reviewer:'验收员'};
const states={draft:'标注中',rejected:'已驳回',pending:'待验收',accepted:'已通过',held:'已挂起'};
const names={import:'导入',split:'拆分单帧送审',assign:'重新指派',mark:'保存标注',submit:'提交验收',reject:'驳回',hold:'挂起',resume:'恢复验收',accept:'通过'};
function options(id,items){$(id).replaceChildren(...items.map(([v,n])=>new Option(n,v)))}
async function api(path,body){
  const retryRead=!body&&(path==='/team/api/tasks'||path.startsWith('/team/api/dust-reviews'))
  let res,obj
  for(let n=0;;n++){
    const controller=new AbortController()
    const timer=retryRead?setTimeout(()=>controller.abort(),60000):null
    try{
      res=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Cargo':'1'},body:JSON.stringify(body)}:{signal:controller.signal})
      obj=await res.json()
      break
    }catch(err){
      if(!retryRead)throw err
      if(n)throw Error('读取超时或中断，请检查连接后刷新')
    }finally{clearTimeout(timer)}
  }
  if(!res.ok){
    if(res.status===401){
      clearDesk()
      if(obj.error==='请输入局域网访问码'||obj.error==='请输入 Tailscale 复核访问码')requireAccess(obj.error)
    }
    throw Error(obj.error)
  }
  return obj
}
function requireAccess(msg){
 $('access').hidden=false;$('login').hidden=true
 if(msg?.includes('Tailscale')){
   $('access').querySelector('h2').textContent='Tailscale 扬尘复核'
   $('access').querySelector('label').firstChild.textContent='复核访问码'
   $('lanCode').type='password'
 }
}
$('access').onsubmit=async e=>{
 e.preventDefault()
 try{
   const r=await fetch('/api/login',{method:'POST',headers:{'X-Cargo':'1'},body:$('lanCode').value.trim().toUpperCase()})
   if(!r.ok)throw Error((await r.json()).error)
   $('lanCode').value='';$('access').hidden=true;$('login').hidden=false
   await list()
 }catch(e){text('msg',e.message)}
}
function clearDesk(){window.dustDesk?.stop();user=null;packs=[];$('findPack').value='';$('media').value='all';options('pack',[]);resetAccounts();nativeStop();stamp++;task=null;bitmap=null;vertices=[];feedback=null;retry=null;paint();$('desk').hidden=$('logout').hidden=true;$('login').hidden=false;text('identity','')}
function bind(el,fn){el.onclick=async()=>{try{await fn()}catch(e){text('msg',e.message)}}}
function paint(){const c=$('canvas'),ctx=c.getContext('2d');ctx.clearRect(0,0,c.width,c.height);if(!bitmap)return;ctx.drawImage(bitmap,0,0);for(const [pts,color] of [[feedback||[],'#ff6657'],[vertices,'#51ead0']]){ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=3;ctx.beginPath();pts.forEach(([x,y],i)=>{if(i)ctx.lineTo(x*c.width,y*c.height);else ctx.moveTo(x*c.width,y*c.height)});ctx.closePath();ctx.stroke();for(const [x,y] of pts)ctx.fillRect(x*c.width-2,y*c.height-2,5,5)}}
async function render(region=null,previous=$('view').value,screenshot=false){const allowed=task.frameViews[$('frame').value]||task.views;options('view',allowed.map(v=>[v,v]));if(allowed.includes(previous))$('view').value=previous;const seq=++stamp;text('frameTag','');vertices=[];feedback=region;bitmap=null;paint();const params=new URLSearchParams({view:$('view').value,frame:$('frame').value,dust:$('dustOverlay').checked?'1':'0'});if($('version').value)params.set('version',$('version').value);const route=screenshot?'/feedback?':'/image?';const res=await fetch('/team/api/packs/'+task.id+route+params);if(!res.ok){if(res.status===401){clearDesk();if((await res.json()).error==='请输入局域网访问码')requireAccess()}throw Error('视图读取失败，请刷新任务')}const img=await createImageBitmap(await res.blob());if(seq!==stamp){img.close();return}text('frameTag',screenshot?'验收截图':'帧标签 · '+(res.headers.get('X-Frame-Label')||'未标'));bitmap=img;$('canvas').width=img.width;$('canvas').height=img.height;paint()}
async function change(action,extra={}){if(busy)return;const d={action,rev:task.rev,...extra},key=JSON.stringify([task.id,d]);const nonce=retry?.key===key?retry.nonce:Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');retry={key,nonce};busy=true;try{await api('/team/api/packs/'+task.id,{...d,nonce});retry=null;await list();text('msg','操作已保存')}finally{busy=false}}
function button(name,fn,host='actions'){const b=document.createElement('button');b.textContent=name;bind(b,fn);$(host).append(b)}
async function loadTask(){nativeStop();const id=$('pack').value,old=task;stamp++;bitmap=null;paint();$('work').hidden=true;if(!id)return;const next=await api('/team/api/packs/'+id);if($('pack').value!==id)return;task=next;$('work').hidden=false;text('title',task.title+' · '+states[task.state]+' · V'+task.version);const admin=user.role==='admin';$('assign').hidden=!admin;$('editor').hidden=admin;if(admin){$('ann').value=task.annotator;$('rev').value=task.reviewer;return}
const keep=old?.id===id?[$('frame').value,$('view').value]:[];options('frame',task.frames.map(v=>[v,v]));options('view',task.views.map(v=>[v,v]));if(keep.length&&task.frames.includes(keep[0])){$('frame').value=keep[0];$('view').value=keep[1]}
const versions=Array.from({length:task.version},(_,i)=>[task.version-i,'提交 V'+(task.version-i)]);if(user.role==='annotator'&&['draft','rejected'].includes(task.state))versions.unshift(['','当前草稿']);options('version',versions);actions();$('history').replaceChildren();for(const e of task.history.slice().reverse()){const p=document.createElement('p');p.textContent=e.actor+' · '+names[e.action]+' · V'+e.version+' '+(e.detail.note||'');$('history').append(p);if(e.action==='reject'){button('定位 V'+e.version+' 的批注',async()=>{nativeStop();for(const el of $('editor').children)el.hidden=false;$('frame').value=e.detail.frame;$('view').value=e.detail.view;$('version').value=e.version;actions();await render(e.detail.polygon,e.detail.view,e.detail.evidence==='screen')},'history')}}if(user.role==='annotator'&&['draft','rejected'].includes(task.state)){
    $('editor').hidden=false;for(const el of $('editor').children)el.hidden=!['history','H3'].includes(el.id||el.tagName);
    nativeStart(id);return
}for(const el of $('editor').children)el.hidden=false;actions();await render()}
function actions(){const review=user.role==='reviewer'&&Number($('version').value)===task.version;
$('actions').replaceChildren();$('hint').hidden=!review;
const region=()=>{if(vertices.length<3)throw Error('请先圈选至少三个顶点');return {frame:$('frame').value,view:$('view').value,polygon:vertices.slice()}};
if(task.state==='accepted'&&Number($('version').value)===task.version)button('生成验收交付包',async()=>{
 const q=new URLSearchParams({frame:$('frame').value,version:$('version').value})
 const result=await api('/team/api/packs/'+task.id+'/delivery?'+q)
 text('msg','已保存到服务端 状态目录/'+result.path)
})
if(review)button('撤回顶点',()=>{vertices.pop();paint()});
if(user.role==='annotator'&&['draft','rejected'].includes(task.state))button('返回标注草稿',loadTask);
if(review&&task.state==='pending'){button('通过',()=>change('accept'));button('挂起',()=>change('hold'));const t=document.createElement('textarea');t.placeholder='驳回原因';$('actions').append(t);button('驳回并附批注',()=>change('reject',{...region(),note:t.value}));button('附当前视图截图驳回',()=>change('reject',{frame:$('frame').value,view:$('view').value,evidence:'screen',dust:$('dustOverlay').checked,note:t.value}))}if(review&&task.state==='held')button('恢复验收',()=>change('resume'))}
let packs=[]
function filterPacks(){
 const selected=$('pack').value||params.get('pack'),key=$('findPack').value.trim().toLowerCase()
 const items=packs.filter(p=>{
    const {count,calibrated}=p.media
    return p.title.toLowerCase().includes(key)&&({all:true,photo:count>0,multi:count>1,cal:calibrated,cloud:!count})[$('media').value]
 })
 options('pack',items.map(p=>[p.id,p.title+' · '+(p.media.count>1?'多机位':p.media.count?'单机位':'仅点云')+' · '+states[p.state]]))
 if(items.some(p=>p.id===selected))$('pack').value=selected
 if(!items.length)options('pack',[['','没有匹配任务']])
}
function filterChanged(){filterPacks();loadTask().catch(e=>text('msg',e.message))}
$('media').onchange=filterChanged
$('findPack').oninput=filterChanged
async function list(){const data=await api('/team/api/tasks');user=data.user;packs=data.packs;filterPacks();$('desk').hidden=$('logout').hidden=false;$('login').hidden=true;text('identity',user.name+' · '+roles[user.role]);text('msg',data.packs.length?'':'暂无分配的小包');await showAccounts(user.role);setSource();if(!window.dustDesk||await window.dustDesk.start(user,api,loadTask))await loadTask()}
$('login').onsubmit=async e=>{e.preventDefault();try{await api('/team/api/login',{name:$('name').value,password:$('password').value});$('password').value='';await list()}catch(err){text('msg',err.message)}};
bind($('refresh'),async()=>{await list()});bind($('logout'),async()=>{await api('/team/api/logout',{});clearDesk()});bind($('reassign'),()=>change('assign',{annotator:$('ann').value,reviewer:$('rev').value}));
$('pack').onchange=async()=>{try{await loadTask()}catch(e){if(task)$('pack').value=task.id;text('msg',e.message)}};for(const id of ['frame','view','version'])$(id).onchange=()=>{if(id==='version'&&!$('version').value)return loadTask().catch(e=>text('msg',e.message));actions();render().catch(e=>text('msg',e.message))};
$('dustOverlay').onchange=()=>render().catch(e=>text('msg',e.message));
$('canvas').onclick=e=>{if(!bitmap)return;const box=e.target.getBoundingClientRect();vertices.push([(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height]);paint()};
const params=new URLSearchParams(location.search)
function nativeStop(){$('native').hidden=true}
function nativeStart(id){$('native').hidden=false;$('enter').href='/?pack='+id}

function setSource(){
 const show=user.role==='admin'&&/^\d{8}_\d{6}$/.test(params.get('rec')||'')
 $('createPack').hidden=!show
 if(!show)return
 const start=Number(params.get('i'))+1
 $('last').min=start;$('last').max=Math.min(Number(params.get('n')),start+99);$('last').value=start
 text('source',params.get('rec')+' · 从第 '+start+' 帧起，最多 100 帧。保留当前草稿，后续编辑独立保存。')
 for(const [id,role] of [['newAnn','annotator'],['newQA','reviewer']])
  options(id,directory.filter(a=>a.enabled&&a.role===role).map(a=>[a.name,a.name]))
}
$('createPack').onsubmit=async e=>{
 e.preventDefault();const button=e.target.querySelector('button');button.disabled=true
 try{
  text('msg','正在复制点云和候选…')
  const r=await api('/team/create',{rec:params.get('rec'),index:Number(params.get('i')),last:+$('last').value-1,annotator:$('newAnn').value,reviewer:$('newQA').value})
  location.href='/team.html?pack='+r.id
 }catch(e){text('msg',e.message)}finally{button.disabled=false}
}
list().catch(e=>text('msg',e.message));
