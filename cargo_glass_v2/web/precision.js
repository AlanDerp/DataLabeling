import {colors} from './cloud.js'
const $=k=>document.getElementById(k)
const defaultWords=['','pile of rocks','steel cargo hold wall','exposed floor','person','excavator arm','other object','dust cloud']
const cameraName=k=>({forward:'前视相机',forward_hd:'高清相机'})[k]||k
const enc=canvas=>canvas.toDataURL('image/png').split(',')[1]
const make=(w,h)=>Object.assign(document.createElement('canvas'),{width:w,height:h})
async function bitmap(src){
 const image=new Image();image.src=src;await image.decode();return image
}
async function maskCanvas(png,w,h){
 const c=make(w,h),g=c.getContext('2d',{willReadFrequently:true})
 if(png){
  const img=await bitmap('data:image/png;base64,'+png)
  g.drawImage(img,0,0)
  const data=g.getImageData(0,0,w,h),b=data.data
  for(let i=0;i<b.length;i+=4){b[i+3]=b[i]?255:0;b[i]=b[i+1]=b[i+2]=255}
  g.putImageData(data,0,0)
 }
 return c
}
// An old automatic floor layer may be almost entirely ore. Keep its saved
// revision, but don't include it in a new projection until it is reviewed.
const legacyFloor=item=>item?.png&&item.text==='exposed floor'&&!item.ground&&!item.manual
async function effectiveMask(items,k,w,h){
 const m=await maskCanvas(items[k]?.png,w,h)
 if(+k===3&&items[1]?.png){
   const ore=await maskCanvas(items[1].png,w,h)
   const c=m.getContext('2d')
   c.globalCompositeOperation='destination-out'
   c.drawImage(ore,0,0)
   c.globalCompositeOperation='source-over'
 }
 return m
}
export function setup(ctx){
 const {json,request,snapshot,modal,stop,showCandidates}=ctx
 let cam='forward',state,frame,loading=true,dirty=false,pending=null,busy=false,seq=0,autoTimer
 let target=7,tool='box',image,layer,overlay,zoom=1,dx=0,dy=0,ratio=1,tx=0,ty=0
 let showOthers=$('showAll').checked,showWithGround=false
 let abortInfer,drag,polygon=[],undos=[],redos=[],cancelBatch=false,batchRunning=false
 const projections=new Map(),canvas=$('paint'),g=canvas.getContext('2d')
 let cameraFocus=false,previewTimer,previewId=0
 document.addEventListener('pointerdown',e=>{
  cameraFocus=!!e.target.closest('#camera')
  if(cameraFocus)stop()
 },true)
 function invalidate(keepDust=false){
  clearTimeout(previewTimer);previewId++;ctx.resetFusion(keepDust)
 }
 function queuePreview(){
  invalidate()
  previewTimer=setTimeout(()=>preview(true),230)
 }
 const group=()=>state.layers[cam]??={}
 const current=()=>group()[target]??={}
 const active=()=>!loading&&image&&state?.cams[cam]&&ctx.ready()
 const url=(action,i=frame.idx)=>'/api/'+action+'/'+frame.rec+'/'+i
 const call=(action,body,i)=>json(url(action,i),body===undefined?undefined:JSON.stringify(body))
 let statusTimer
 function status(s){
  clearTimeout(statusTimer);$('inferInfo').textContent=s
  if(s&&!s.startsWith('正在分割')&&!s.startsWith('处理中'))statusTimer=setTimeout(()=>$('inferInfo').textContent='',5500)
 }
 function saveStatus(){ $('state2').textContent=dirty?'待保存':state?'已同步 · '+state.version:'' }
 function mark(){
  dirty=true;saveStatus();clearTimeout(autoTimer)
  autoTimer=setTimeout(()=>flush(),550)
 }
 async function flush(){
  clearTimeout(autoTimer)
  while(pending)if(!await pending)return false
  if(!dirty)return true
  if(!state||!frame)return false
  const original=state
  const data=JSON.stringify({layers:state.layers,version:state.version})
  $('state2').textContent='保存中…'
  pending=(async()=>{
   try{
    const result=await json(url('layers'),data)
    dirty=JSON.stringify({layers:original.layers,version:original.version})!==data
    original.version=result.version;ctx.mark2(frame.idx);saveStatus();return true
   }catch(e){
    status('保存失败 · '+e.message)
    if(e.status===409){
      modal('二维候选已更新','<p>另一窗口已更新这张图的草稿。重新载入会放弃当前未保存的二维修改。</p><button id="refreshMask">重新载入</button>')
      $('refreshMask').onclick=()=>{dirty=false;$('modal').close();load()}
    }
    return false
   }finally{pending=null}
  })()
  if(!await pending)return false
  return dirty?flush():true
 }
 function enable(){
  const has=!!active()
  for(const b of document.querySelectorAll('#inspector input,#inspector button,#inspector select,#cam,#fit,.paintTools button'))b.disabled=!has||busy
  if(abortInfer)$('cancelInfer').disabled=false
  $('undoMask').disabled=!has||busy||!undos.length;$('redoMask').disabled=!has||busy||!redos.length
  if(batchRunning){$('batch').disabled=false;$('batch').textContent='停止队列'}
  else $('batch').textContent='连续帧'
 }
 function control(k){
  if(!active())return
  const t=current(),c=state.cams[cam]
  if(k){t.mode=k;mark()}
  $('words').value=t.text??defaultWords[target];$('engine').value=t.mode||'text'
  $('words').hidden=t.mode==='point';$('pointTip').hidden=t.mode!=='point'
  $('threshold').value=t.threshold??.5;$('thresholdN').textContent=(+$('threshold').value).toFixed(2)
  const custom=group().calibration
  $('quality').textContent=custom?'自定义 · 当前帧':c.trial?'借用 8 月标定 · 试投影':c.base?'任务包标定':'无标定'
  $('quality').classList.toggle('good',!!custom||(!c.trial&&!!c.base))
  canvas.title=(t.mode==='point'?'正负点只作用于当前图像，同组提示精修一个目标。':'文本和正负框共同推理。连续帧仅使用文本。')+'  滚轮缩放，右键拖动平移。多边形双击闭合。'
  $('both').hidden=Object.keys(state.cams).length<2||t.mode==='point'
  $('target').value=target
  $('preview3').textContent=target===3?'预览地面':'投影到点云'
  $('preview3').title=target===3?'仅回标地面，保留已有矿石和独立扬尘标记':'合并本帧各机位的有效掩膜'
 }
 function toolSet(t,change=true){
  drag=null;polygon=[];tool=t
  if(change&&active()){
   if(t.includes('point'))control('point')
   else if(t.includes('box'))control('text')
  }
  document.querySelectorAll('[data-paint]').forEach(b=>b.classList.toggle('on',b.dataset.paint===tool))
  draw()
 }
 async function load(){
  invalidate(true);const id=++seq;frame=snapshot();loading=true;image=overlay=layer=state=null;projections.clear()
  $('blank').textContent='正在读取配图和草稿…';$('maskInfo').textContent='';$('state2').textContent=''
  $('imageName').textContent=frame.f.image?'IMG '+String(frame.f.image).padStart(8,'0'):''
  $('quality').textContent='';$('words').value='';$('both').hidden=true
  $('cam').replaceChildren(new Option('前视相机','forward'))
  $('camera').classList.toggle('missing',!frame.f.image)
  status('');enable();draw()
  if(!frame.f.image){$('blank').textContent='这帧没有配图，可直接标注三维点云';loading=false;return}
  try{
   const data=await call('layers')
   if(id!==seq)return
   state=data
   const keys=Object.keys(state.cams)
   cam=keys.includes(cam)?cam:keys[0]
   $('cam').replaceChildren(...keys.map(k=>new Option(cameraName(k),k)))
   await changeCam()
  }catch(e){if(id===seq){loading=false;image=null;enable();$('blank').textContent=e.message}}
 }
 async function changeCam(){
  const id=++seq;loading=true;image=layer=overlay=null;$('maskInfo').textContent='';enable();draw()
  $('cam').value=cam;undos=[];redos=[];dx=dy=0;zoom=1;drag=null;polygon=[]
  let img
  try{img=await bitmap(url('photo')+'?cam='+cam)}
  catch(e){if(seq===id){loading=false;$('blank').textContent='配图无法加载，请切帧重试';enable()}return}
  if(seq!==id)return
  image=img;loading=false;$('blank').textContent=''
  $('imageName').title=frame.f.image+'  ·  '+img.width+' × '+img.height
  saveStatus();await targetChanged()
 }
 async function targetChanged(){
  if(!active())return
  const id=++seq
  layer=overlay=null;$('maskInfo').textContent='';undos=[];redos=[];control();enable();toolSet(current().mode==='point'?'point':'box',false)
  await refresh(id)
 }
 async function refresh(id=seq){
  if(!active())return
  const w=image.width,h=image.height
  const a=await effectiveMask(group(),target,w,h)
  if(id!==seq)return
  layer=a
  await redrawLayers(id)
 }
 let redrawId=0
 async function redrawLayers(id=seq){
  if(!active()||!layer)return
  const ticket=++redrawId
  const w=image.width,h=image.height
  const codes=Object.keys(group()).filter(k=>+k>0&&+k!==target&&group()[k].png&&$('showAll').checked&&!(k==='3'&&legacyFloor(group()[k])))
  if(current().png)codes.push(String(target))
  if(!codes.length&&!$('reproject').checked){
    overlay=null;maskCount(0);draw();return
  }
  const out=make(w,h),o=out.getContext('2d')
  for(const code of codes){
   const m=+code===target?layer:await effectiveMask(group(),code,w,h)
   if(id!==seq||ticket!==redrawId)return
   const color=make(w,h),p=color.getContext('2d')
   p.drawImage(m,0,0);p.globalCompositeOperation='source-in';p.fillStyle=colors[+code];p.fillRect(0,0,w,h)
   o.drawImage(color,0,0)
  }
  if($('reproject').checked){
   try{
    const xy=await project(cam)
    if(id!==seq||ticket!==redrawId)return
    const labels=frame.lab
    for(let i=0;i<xy.length;i+=2){
     const code=labels[xy[i]]
     if(code){o.fillStyle=colors[code&8?7:code];o.fillRect(xy[i+1]&65535,xy[i+1]>>>16,Math.max(2,w/700),Math.max(2,w/700))}
    }
   }catch(e){if(ticket!==redrawId||id!==seq)return;$('reproject').checked=false;status(e.message)}
  }
  if(ticket!==redrawId||id!==seq)return
  overlay=out
  const b=layer.getContext('2d').getImageData(0,0,w,h).data
  let n=0;for(let i=3;i<b.length;i+=4)if(b[i])n++
  maskCount(n);draw()
 }
 function maskCount(n){
  if(target===3){
   const info=$('maskInfo'),t=current()
   info.title='自动扣除矿堆和机械臂。DustCloud 还检查地面附近的点云支撑。'
   if(legacyFloor(t)){info.textContent='旧地面候选 · 请重新运行 SAM 3';return}
   if(t.ground&&!n){info.textContent='无可靠裸地 · 可手动补画';return}
   if(t.ground){
    info.textContent='地面 '+n.toLocaleString()+' 像素 · '+(t.ground.geometry?'已排除矿堆并筛选高度':'已排除矿堆')
    return
   }
  }
  $('maskInfo').title=''
  $('maskInfo').textContent=n.toLocaleString()+' 像素 · '+(n*100/image.width/image.height).toFixed(1)+'% · '+(current().boxes?.length||0)+' 框 / '+(current().points?.length||0)+' 点'
 }
 function draw(){
  const w=canvas.clientWidth,h=canvas.clientHeight,d=Math.min(devicePixelRatio,2)
  if(!w||!h)return
  if(canvas.width!==Math.round(w*d)||canvas.height!==Math.round(h*d)){canvas.width=w*d;canvas.height=h*d}
  g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,w,h)
  if(!active())return
  ratio=Math.min(w/image.width,h/image.height)*zoom
  const iw=image.width*ratio,ih=image.height*ratio
  tx=(w-iw)/2+dx;ty=(h-ih)/2+dy
  g.drawImage(image,tx,ty,iw,ih)
  g.globalAlpha=+$('opacity').value
  if(overlay)g.drawImage(overlay,tx,ty,iw,ih)
  g.globalAlpha=1;g.lineWidth=2
  const box=([x,y,u,v,label])=>{g.strokeStyle=label?'#53ffbb':'#ff596f';g.strokeRect(tx+x*iw,ty+y*ih,(u-x)*iw,(v-y)*ih)}
  for(const b of current().boxes||[])box(b)
  if(drag?.kind.includes('box'))box([...drag.a,...drag.b,+(drag.kind==='box')])
  for(const [x,y,l] of current().points||[]){
    g.fillStyle=l?'#44fca2':'#ff5065';g.strokeStyle='white';g.beginPath();g.arc(tx+x*iw,ty+y*ih,5,0,7);g.fill();g.stroke()
  }
  if(polygon.length){
    g.strokeStyle='white';g.beginPath();for(const [x,y] of polygon)g.lineTo(tx+x*iw,ty+y*ih);g.stroke()
  }
 }
 function remember(){undos.push(JSON.stringify(state.layers));if(undos.length>14)undos.shift();redos=[];enable()}
 function undo(dir){
  const from=dir?redos:undos
  if(!active()||busy||drag||!from.length)return
  ;(dir?undos:redos).push(JSON.stringify(state.layers))
  state.layers=JSON.parse(from.pop());layer=overlay=null;polygon=[];projections.clear();mark();control();enable();refresh(++seq);queuePreview()
 }
 function commitLayer(){
  // Always serialize opaque binary black/white. Transparent black must not become foreground.
  const m=make(image.width,image.height),c=m.getContext('2d')
  c.fillStyle='black';c.fillRect(0,0,m.width,m.height);c.drawImage(layer,0,0)
  const d=c.getImageData(0,0,m.width,m.height)
  for(let i=0;i<d.data.length;i+=4)d.data[i]=d.data[i+1]=d.data[i+2]=d.data[i]>127?255:0
  c.putImageData(d,0,0)
  current().png=enc(m)
  if(target===3){current().manual=true;delete current().ground}
  mark();refresh(++seq);queuePreview()
 }
 function pos(e){
  const r=canvas.getBoundingClientRect()
  return [(e.clientX-r.left-tx)/(image.width*ratio),(e.clientY-r.top-ty)/(image.height*ratio)]
 }
 function stroke(a,b,remove){
  const p=layer.getContext('2d'),w=layer.width,h=layer.height
  p.globalCompositeOperation=remove?'destination-out':'source-over'
  p.lineWidth=2*+$('penWidth').value/ratio;p.lineCap='round';p.strokeStyle='white'
  p.beginPath();p.moveTo(a[0]*w,a[1]*h);p.lineTo(b[0]*w+.001,b[1]*h);p.stroke()
  p.globalCompositeOperation='source-over';overlay=layer;draw()
 }
 canvas.oncontextmenu=e=>e.preventDefault()
 canvas.onpointerdown=e=>{
  if(!active()||busy||!layer||drag)return
  stop()
  const a=pos(e),kind=e.button||e.shiftKey?'pan':tool
  if(kind!=='pan'&&a.some(v=>v<0||v>1))return
  if(kind==='poly'){polygon.push(a);draw();return}
  if(kind.includes('point')){
    if((current().points?.length||0)>=128)return status('已达提示点上限')
    remember();(current().points??=[]).push([...a,+(kind==='point')]);mark();redrawLayers();return
  }
  canvas.setPointerCapture(e.pointerId);drag={kind,a,b:a,x:e.clientX,y:e.clientY}
  if(['add','subtract'].includes(kind)){invalidate();remember();stroke(a,a,kind==='subtract')}
 }
 canvas.onpointermove=e=>{
   if(!drag||!active())return
   const b=pos(e).map(v=>Math.max(0,Math.min(1,v)))
   if(drag.kind==='pan'){dx+=e.clientX-drag.x;dy+=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY}
   else if(['add','subtract'].includes(drag.kind))stroke(drag.b,b,drag.kind==='subtract')
   drag.b=b;draw()
 }
 canvas.onpointerup=canvas.onpointercancel=()=>{
  if(!drag||!active())return
  const {a,b,kind}=drag;drag=null
  if(kind.includes('box')&&Math.abs(a[0]-b[0])>.001&&Math.abs(a[1]-b[1])>.001){
   if((current().boxes?.length||0)>=128)return status('已达提示框上限')
   remember();(current().boxes??=[]).push([Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1]),+(kind==='box')]);mark();redrawLayers()
  }else if(['add','subtract'].includes(kind))commitLayer()
  draw()
 }
 function closePolygon(){
  if(polygon.length<3||!active()||!layer||busy)return
  remember();const c=layer.getContext('2d');c.fillStyle='white';c.beginPath()
  for(const [x,y] of polygon)c.lineTo(x*layer.width,y*layer.height)
  c.closePath();c.fill();polygon=[];commitLayer()
 }
 canvas.ondblclick=closePolygon
 canvas.onwheel=e=>{
  if(!active()||drag)return;e.preventDefault()
  const before=zoom;zoom=Math.max(1,Math.min(15,zoom*Math.exp(-.0016*e.deltaY)))
  dx+=(e.offsetX-canvas.clientWidth/2-dx)*(1-zoom/before)
  dy+=(e.offsetY-canvas.clientHeight/2-dy)*(1-zoom/before)
  if(zoom===1)dx=dy=0;draw()
 }
 function spec(){
  const t=current()
  return {mode:$('engine').value,text:$('words').value.trim(),threshold:+$('threshold').value,points:t.points||[],boxes:t.boxes||[]}
 }
 function inferSpec(job,key,layers){
  const spec={...job,code:target,cam:key}
  if(target===3){
   spec.ore=layers[key]?.[1]?.png
   spec.config=layers[key]?.calibration
  }
  return spec
 }
 function setResult(item,job,out){
  Object.assign(item,{mode:job.mode,text:job.text,threshold:job.threshold,png:out.png})
  if(target===3){item.ground=out.ground;delete item.manual}
 }
 async function run(both){
  if(busy||!active())return
  stop();invalidate();busy=true;enable();abortInfer=new AbortController();$('cancelInfer').hidden=false;$('cancelInfer').disabled=false
  try{
    const job=spec(),cams=both?Object.keys(state.cams):[cam]
    if(job.mode==='point'&&!job.points.some(p=>p[2]))throw Error('请先在图像上添加正点')
    const results={}
    for(const key of cams){
      status('正在分割 '+cameraName(key)+'，首次加载模型需要一些时间…')
      const boxes=state.layers[key]?.[target]?.boxes||[]
      results[key]=await json(url('infer'),JSON.stringify(inferSpec({...job,boxes},key,state.layers)),abortInfer.signal)
    }
    $('cancelInfer').hidden=true;remember()
    for(const [key,out] of Object.entries(results)){
      const d=(state.layers[key]??={})[target]??={}
      setResult(d,job,out)
    }
    mark();await refresh(++seq)
    const result=results[cam],ratio=result.pixels/(image.width*image.height)
    if(result.ground){
     status(result.pixels?'仅预览地面 · 已排除 '+result.ground.ore.toLocaleString()+' 个疑似矿石像素':'未找到可靠裸地，不回标其他类别。可手动补画。')
    }else status('SAM 3 · '+result.device.toUpperCase()+' · '+cams.length+' 路完成'+(ratio>.75?' · 覆盖过大，请核对或改用正负点':ratio===0?' · 未检出，试试正点或更换提示词':''))
    if(await flush())await preview(true)
  }catch(e){status(e.name==='AbortError'?'本次结果已取消，主机将完成正在计算的图像':e.message)}
  finally{abortInfer=null;$('cancelInfer').hidden=true;busy=false;enable()}
 }
 $('cancelInfer').onclick=()=>abortInfer?.abort()
 async function project(key,ground=false){
  const config=state.layers[key]?.calibration
  const id=key+JSON.stringify([config,ground])
  if(!projections.has(id)){
    const src=frame,r=await request(url('projection'),JSON.stringify({cam:key,config,ground}))
    const xy=new Uint32Array(await r.arrayBuffer());if(src!==frame)return xy;projections.set(id,xy)
  }
  return projections.get(id)
 }
 async function preview(automatic=false){
  if(!active()||drag||(!automatic&&busy))return
  if(!ctx.canPreview())return status('请先应用或取消三维选区，再点「投影到点云」')
  clearTimeout(previewTimer)
  const ticket=++previewId,src=frame
  const valid=()=>ticket===previewId&&src===frame&&active()&&!drag
  if(!automatic){stop();busy=true;enable();status('')}
  try{
    if(!automatic&&(!await flush()||!valid()))return
    const out=new Uint8Array(frame.lab.length),conflict=new Uint8Array(out.length)
    let used=0,trial=false
    const onlyGround=target===3
    for(const [key,c] of Object.entries(state.cams)){
      const items=state.layers[key]||{}
      const codes=Object.keys(items).filter(k=>items[k].png&&(!onlyGround||k==='3')&&!(k==='3'&&legacyFloor(items[k])))
      if(!codes.length)continue
      if(!items.calibration&&!c.base)throw Error(cameraName(key)+' 没有标定，请导入标定或清除该机位掩膜后再投影')
      if(!items.calibration&&c.trial)trial=true
      const [w,h]=c.size
      used++
      for(const k of codes){
        const xy=await project(key,k==='3'&&!!items[k].ground)
        if(!valid())return
        const m=await effectiveMask(items,k,w,h),pixels=m.getContext('2d').getImageData(0,0,w,h).data
        if(!valid())return
        for(let i=0;i<xy.length;i+=2){
           const uv=xy[i+1],idx=xy[i]
           if(!pixels[4*((uv>>>16)*w+(uv&65535))+3])continue
           if(k==='7'){out[idx]|=8;continue}
           if(k==='3'&&(frame.lab[idx]&7)===1)continue
           if((out[idx]&7)&&(out[idx]&7)!==+k)conflict[idx]=1
           else out[idx]|=+k
        }
      }
    }
    if(!used){if(!automatic)status(onlyGround?'请先运行地面分割或手绘地面':'请先运行分割、手绘或导入掩膜');return}
    if(onlyGround&&!out.some(Boolean)){
      if(valid())status('没有可回标的裸地点，已保留原标签。可手动补画。')
      return
    }
    if(valid()&&ctx.canPreview())showCandidates(out,conflict,trial,used,onlyGround)
  }catch(e){if(valid())status(e.message)}finally{if(!automatic){busy=false;enable()}}
 }
 function calibration(){
  const c=state.cams[cam]
  modal('当前帧标定 · '+cameraName(cam),'<p>使用点云到相机的刚性变换。可导入原版标定 JSON。保存会新建本帧候选修订，原数据保持不变。</p><input id="calFile" type="file" accept=".json"><textarea id="config2" spellcheck="false"></textarea><p class="error" id="calErr"></p><div class="line"><button id="baseCal">恢复原配置</button><button id="saveCal" class="primary">验证并保存</button></div>')
  $('config2').value=JSON.stringify(group().calibration||c.base||{image_size:c.size,camera_matrix:[],T_pointcloud_to_camera:[]},null,2)
  $('calFile').onchange=async e=>{$('config2').value=await e.target.files[0].text()}
  $('baseCal').onclick=()=>{remember();delete group().calibration;mark();control();$('modal').close();redrawLayers();queuePreview()}
  $('saveCal').onclick=async()=>{
    try{
      const src=frame,key=cam,config=JSON.parse($('config2').value)
      await request(url('projection'),JSON.stringify({cam,config}))
      if(src!==frame||key!==cam||!$('modal').open)return
      remember();group().calibration=config;mark();control();$('modal').close();redrawLayers();queuePreview()
    }catch(e){$('calErr').textContent=e.message}
  }
 }
 async function batch(){
  if(batchRunning){cancelBatch=true;status('当前帧完成后停止');return}
  if(busy||!active())return
  const job=spec()
  if(!job.text||job.mode!=='text')return status('连续帧推理请切换到文本与框并填写英文提示词')
  const count=frame.frames.length-frame.idx
  modal('连续帧分割','<p>从当前帧开始，逐张使用同一英文提示与阈值。每帧独立推理，跳过缺图和已有该类掩膜的帧。正负框和点不跨帧复制。结果仅保存为候选，不会自动写入点云。</p><input id="batchCount" type="number" min="1" max="'+count+'" value="'+Math.min(5,count)+'"><button id="startBatch" class="primary">开始处理</button>')
  $('startBatch').onclick=async()=>{
   const n=+$('batchCount').value;if(!Number.isInteger(n)||n<1||n>count)return
   $('modal').close()
   invalidate();busy=batchRunning=true;cancelBatch=false;enable()
   let k=0,skip=0
   try{
     if(!await flush())return
     for(let i=frame.idx;i<frame.idx+n&&!cancelBatch;i++){
       status('处理中 '+(i-frame.idx+1)+' / '+n+' · 已生成 '+k+' · 跳过 '+skip)
       if(!frame.frames[i].image){skip++;continue}
       const d=await call('layers',undefined,i)
       if(!d.cams[cam]||d.layers[cam]?.[target]?.png){skip++;continue}
       const out=await call('infer',inferSpec({...job,mode:'text',boxes:[],points:[]},cam,d.layers),i)
       if(target===3&&!out.pixels){skip++;continue}
       const item=(d.layers[cam]??={})[target]??={}
       setResult(item,job,out)
       const r=await call('layers',{version:d.version,layers:d.layers},i);ctx.mark2(i)
       if(i===frame.idx){remember();state=d;state.version=r.version;saveStatus();await refresh(++seq);await preview(true)}
       k++
     }
     status((cancelBatch?'已停止':'完成')+' · 生成 '+k+' 帧，跳过 '+skip+' 帧')
   }catch(e){status('已生成 '+k+' 帧 · '+e.message)}finally{busy=batchRunning=false;enable()}
  }
 }
 async function reference(e){
  const file=e.target.files[0];e.target.value=''
  if(!file||busy||!active())return
  busy=true;enable()
  try{
    const data=file.name.toLowerCase().endsWith('.png')?{png:await new Promise((resolve,reject)=>{
     const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file)
    })}:{appen:JSON.parse(await file.text())}
    const values=await call('reference',{cam,code:target,...data})
    remember()
    for(const [code,png] of Object.entries(values)){
      const d=(group()[code]??={})
      d.png=png
      if(+code===3){d.manual=true;delete d.ground}
    }
    invalidate();mark();await refresh(++seq);status('已导入 '+Object.keys(values).length+' 类参考掩膜');await preview(true)
  }catch(e){status(e.message)}finally{busy=false;enable()}
 }
 $('target').replaceChildren(...[7,1,2,3,4,5,6].map(n=>new Option(ctx.names[n],n)))
 $('target').onchange=()=>ctx.choose(+$('target').value)
 $('cam').onchange=()=>{cam=$('cam').value;image=overlay=layer=null;changeCam().catch(e=>status(e.message))}
 $('engine').onchange=()=>toolSet($('engine').value==='point'?'point':'box')
 $('words').oninput=()=>{current().text=$('words').value;mark()}
 $('threshold').oninput=()=>{current().threshold=+$('threshold').value;$('thresholdN').textContent=current().threshold.toFixed(2);mark()}
 $('penWidth').oninput=()=>$('penN').textContent=$('penWidth').value+' px'
 $('opacity').oninput=()=>{$('alphaN').textContent=Math.round(+$('opacity').value*100)+'%';draw()}
 $('showAll').onchange=$('reproject').onchange=()=>redrawLayers()
 $('fit').onclick=()=>{dx=dy=0;zoom=1;draw()}
 $('infer').onclick=()=>run(false);$('both').onclick=()=>run(true)
 $('preview3').onclick=()=>preview();$('batch').onclick=batch
 $('calib').onclick=calibration;$('loadRef').onclick=()=>$('ref').click();$('ref').onchange=reference
 $('clearPrompts').onclick=()=>{remember();current().boxes=[];current().points=[];mark();redrawLayers()}
 $('clearMask').onclick=()=>{remember();delete current().png;delete current().ground;mark();refresh(++seq);queuePreview()}
 $('undoMask').onclick=()=>undo(false);$('redoMask').onclick=()=>undo(true)
 document.querySelectorAll('[data-paint]').forEach(b=>b.onclick=()=>toolSet(b.dataset.paint))
 new ResizeObserver(draw).observe(canvas)
 function suspend(){
    clearTimeout(previewTimer);previewId++;++seq;loading=true;image=layer=overlay=null;polygon=[];enable();draw()
    $('blank').textContent='正在切换帧…';$('maskInfo').textContent=''
 }
 enable()
 return {flush,load,suspend,blocked:()=>busy||!!drag,dirty:()=>dirty||busy,
  choose(n){
    if(target===n)return
    if(target===3)showWithGround=$('showAll').checked
    else showOthers=$('showAll').checked
    $('showAll').checked=n===3?showWithGround:showOthers
    invalidate();target=n;$('target').value=n
    status('');targetChanged()
  },
  labelsChanged(){if($('reproject').checked)redrawLayers()},
  key(e){
    const k=e.key.toLowerCase()
    if(k==='enter'&&polygon.length){e.preventDefault();closePolygon();return true}
    if(k==='escape'&&polygon.length){polygon=[];draw();return true}
    if(cameraFocus&&(e.ctrlKey||e.metaKey)&&['z','y'].includes(k)){
     e.preventDefault();undo(k==='y'||e.shiftKey);return true
    }
    return false
  }}
}
