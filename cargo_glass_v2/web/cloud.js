const $=id=>document.getElementById(id)
export const colors=['#99bad1','#ffff00','#0000ff','#00ff00','#ff0000','#00ffff','#ff00ff','#ff9953']
const rgb=h=>h.match(/\w\w/g).map(c=>parseInt(c,16))
const pack=(r,g,b)=>((255<<24)|(b<<16)|(g<<8)|r)>>>0
const labels=colors.map(c=>pack(...rgb(c)))
function ramp(cs){
  const c=cs.map(rgb)
  return Uint32Array.from({length:256},(_,i)=>{
    const f=i*(cs.length-1)/255,k=Math.min(c.length-2,Math.floor(f))
    return pack(...c[k].map((n,j)=>n+(c[k+1][j]-n)*(f-k)))
  })
}
const heat=ramp(['#225deb','#298cf9','#38d4ff','#50efd5','#8af1b8','#ffdf63','#ff9657','#ff6558'])
const strength=ramp(['#314575','#819dca','#f3fafc'])
// In projection review only the candidate and conflict colors carry meaning.
const reviewGray=ramp(['#505050','#999999'])
const clamp=(x,min,max)=>Math.max(min,Math.min(max,x))
export function unpack(buf,legacy=false){
 if(legacy){
   const a=new Float32Array(buf),n=a.length/4,b=new Uint8Array(8*n),x=new Float32Array(n),y=new Float32Array(n),z=new Float32Array(n)
   for(let i=0;i<n;i++){
    x[i]=a[4*i];y[i]=a[4*i+1];z[i]=a[4*i+2];b[i*8+7]=1;b[i*8+6]=Math.min(255,Math.log1p(Math.max(0,a[4*i+3])*2500)*43)
   }
   return {x,y,z,b,n}
 }
 const xyz=new Int16Array(buf), b=new Uint8Array(buf), n=b.length/8
 const x=new Float32Array(n),y=new Float32Array(n),z=new Float32Array(n)
 for(let i=0;i<n;i++){x[i]=xyz[i*4]/1000;y[i]=xyz[i*4+1]/1000;z[i]=xyz[i*4+2]/1000}
 return {x,y,z,b,n}
}
export function relative(p,a,b){
 // a and b map the neighbour and active cloud to recorded_world.
 const c=new Float32Array(12)
 for(let i=0;i<3;i++)for(let j=0;j<4;j++)
   for(let k=0;k<3;k++)c[i*4+j]+=b[k*4+i]*(a[k*4+j]-(j===3?b[k*4+3]:0))
 const q={n:p.n,b:p.b}
 for(const [axis,idx] of [['x',0],['y',4],['z',8]]){
  const v=q[axis]=new Float32Array(p.n)
  for(let i=0;i<p.n;i++)v[i]=c[idx]*p.x[i]+c[idx+1]*p.y[i]+c[idx+2]*p.z[i]+c[idx+3]
 }
 return q
}
export class Cloud {
 constructor(onSelect,onStart){
  this.canvas=$('cloud');this.ctx=this.canvas.getContext('2d')
  this.g=$('gesture');this.pen=this.g.getContext('2d')
  this.onSelect=onSelect;this.onStart=onStart
  this.tool='orbit';this.ghost=[];this.active=new Map()
  this.view('free')
  new ResizeObserver(()=>this.render()).observe(this.canvas)
  this.input()
 }
 set(p,lab){
  this.abort();this.scope=null;this.p=p;this.lab=lab;this.ghost=[];this.hasRendered=false
  this.xy=new Int32Array(p.n);this.depth=new Float32Array(p.n)
  this.selected=new Uint8Array(p.n);this.render()
 }
 abort(){this.polygon=[];this.drag=null;this.active.clear();this.pinching=false;this.clearPen()}
 view(which){
  const [yaw,pitch]=({free:[-.38,.74],top:[0,Math.PI/2],front:[0,0],side:[Math.PI/2,0]})[which]
  Object.assign(this,{yaw,pitch,panX:0,panY:0,zoom:1})
  document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('on',x.dataset.view===which))
  this.render()
 }
 render(){
  if(this.queued)return
  this.queued=true;requestAnimationFrame(()=>{this.queued=false;this.draw()})
 }
 draw(){
  const ctx=this.ctx,w=this.canvas.clientWidth,h=this.canvas.clientHeight
  if(!w||!h||!this.p)return
  const d=Math.min(2,window.devicePixelRatio||1),W=Math.round(w*d),H=Math.round(h*d)
  if(this.canvas.width!==W||this.canvas.height!==H||!this.img){
    this.canvas.width=W;this.canvas.height=H;this.g.width=W;this.g.height=H
    this.img=ctx.createImageData(W,H);this.pixels=new Uint32Array(this.img.data.buffer)
    this.zbuf=new Float32Array(W*H);this.raster=document.createElement('canvas')
    this.raster.width=W;this.raster.height=H;this.pen.setTransform(d,0,0,d,0,0)
  }
  const sin=Math.sin(this.yaw),cos=Math.cos(this.yaw),sp=Math.sin(this.pitch),cp=Math.cos(this.pitch)
  const sc=Math.min(w/12.5,h/5.65)*this.zoom
  const ox=w*.417+this.panX,oy=h*.515+this.panY
  const project=(x,y,z)=>[ox+sc*(x*cos-y*sin),oy-sc*((x*sin+y*cos)*sp+z*cp)]
  ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h)
  if($('grid').checked){
    ctx.save()
    const grad=ctx.createRadialGradient(w/2,h*.54,0,w/2,h*.54,Math.max(w,h)*.63)
    grad.addColorStop(0,'#80b7ef40');grad.addColorStop(.67,'#6999ca22');grad.addColorStop(1,'#6690c500')
    ctx.strokeStyle=grad;ctx.lineWidth=.8;ctx.beginPath()
    for(let v=-16;v<=16;v+=.5){
      ctx.moveTo(...project(v,-16,-.69));ctx.lineTo(...project(v,16,-.69))
      ctx.moveTo(...project(-16,v,-.69));ctx.lineTo(...project(16,v,-.69))
    }
    ctx.stroke();ctx.restore()
  }
  const pix=this.pixels,zbuf=this.zbuf, showRobot=$('robot').checked, mode=$('color').value
  const zmin=$('zmin').value===''?-Infinity:+$('zmin').value,zmax=$('zmax').value===''?Infinity:+$('zmax').value
  const size=Math.max(1,Math.round(+$('size').value*d)),half=size>>1
  this.d=d
  pix.fill(0);zbuf.fill(-Infinity)
  const paint=(p,ghost)=>{
   const {x,y,z,n,b}=p, current=!ghost
   for(let j=0;j<n;j++){
    if(current)this.xy[j]=-1
    const flag=b[8*j+7]
    if(current&&this.dustMode==='clean'&&this.dustMask[j])continue
    if((current&&this.scope&&!this.scope[j])||flag===4||(!showRobot&&(flag&2))||z[j]<zmin||z[j]>zmax||(!current&&flag!==1))continue
    const X=x[j],Y=y[j]-1.65,Z=z[j]-.55
    const v=X*sin+Y*cos
    const u=Math.floor((ox+sc*(X*cos-Y*sin))*d),t=Math.floor((oy-sc*(v*sp+Z*cp))*d)
    if(u<half||u>=W-half||t<half||t>=H-half)continue
    const k=t*W+u,depth=Z*sp-v*cp
    if(!current){if(!pix[k])pix[k]=ghost;continue}
    this.xy[j]=k;this.depth[j]=depth
    const l=this.lab[j], val=b[j*8+6], selected=this.selected[j]
    let color
    if(this.preview)color=selected===2?0xff239fff:selected===3?0xff9a3cff:reviewGray[val]
    else if(selected)color=0xffffffff
    else if(l)color=labels[l&8?7:l]
    else if(mode==='intensity')color=strength[val]
    else if(mode==='label')color=labels[0]
    else color=heat[clamp(~~(Math.sqrt(Math.max(0,z[j]+.064)/2.2)*242+val*.17),0,255)]
    if(this.dustMode==='mask')color=this.dustMask[j]?0xff359cff:0xff000000|((color>>>1)&0x7f7f7f)
    const start=k-half*(W+1)
    for(let yy=0;yy<size;yy++){
     let a=start+yy*W
     for(let xx=0;xx<size;xx++,a++)if(zbuf[a]<depth){zbuf[a]=depth;pix[a]=color}
    }
   }
  }
  for(const [p,dir] of this.ghost)paint(p,this.preview?0xff484848:dir<0?0x958a67ff:0x95ffde47)
  paint(this.p,0)
  this.raster.getContext('2d').putImageData(this.img,0,0)
  ctx.drawImage(this.raster,0,0,w,h)
  const ax=48,ay=h-48
  ctx.font='bold 11px system-ui';ctx.lineWidth=2
  for(const [x,y,c,label] of [[cos,-sin*sp,'#ff7688','X'],[-sin,-cos*sp,'#57e5b5','Y'],[0,-cp,'#56a6ff','Z']]){
    if(x*x+y*y<.04)continue
    ctx.beginPath();ctx.moveTo(ax,ay);ctx.lineTo(ax+x*26,ay+y*26);ctx.strokeStyle=ctx.fillStyle=c;ctx.stroke()
    ctx.fillText(label,ax+x*36-4,ay+y*36+4)
  }
  ctx.fillStyle='white';ctx.beginPath();ctx.arc(ax,ay,3,0,7);ctx.fill()
  this.hasRendered=true
 }
 clearPen(){this.pen.clearRect(0,0,this.g.width,this.g.height)}
 path(pts,commit){
  this.clearPen()
  const c=this.pen,brush=['erase','brush'].includes(this.tool)
  c.lineJoin=c.lineCap='round';c.lineWidth=brush?2*+$('radius').value:1.5
  c.strokeStyle=commit?'white':brush?'#ffffff62':'#f7fbff';c.fillStyle=commit?'white':'#69bdff40'
  c.beginPath();const [x,y]=pts[0],[u,v]=pts.at(-1)
  if(this.tool==='rect')c.rect(Math.min(x,u),Math.min(y,v),Math.abs(u-x),Math.abs(v-y))
  else{c.moveTo(x,y);for(const point of pts)c.lineTo(...point);if(!brush)c.closePath();else c.lineTo(u+.01,v)}
  if(!brush)c.fill()
  if(!commit||brush)c.stroke()
  if(!commit)return
  const mask=c.getImageData(0,0,this.g.width,this.g.height).data
  const surface=$('surface').checked, ids=[]
  for(let i=0;i<this.xy.length;i++){
   const k=this.xy[i]
   if(k>=0&&mask[4*k+3]>127&&(!surface||this.depth[i]>=this.zbuf[k]-.018))ids.push(i)
  }
  this.clearPen();this.onSelect(ids,this.tool==='erase')
 }
 finishPolygon(){
  if(this.polygon.length>=3){this.path(this.polygon,true);this.polygon=[]}
 }
 input(){
  const g=this.g,at=e=>{const r=g.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top]}
  const pinch=()=>{const [a,b]=this.active.values();return Math.hypot(a[0]-b[0],a[1]-b[1])}
  g.oncontextmenu=e=>e.preventDefault();g.ondblclick=()=>{if(this.tool==='polygon')this.finishPolygon()}
  g.onpointerdown=e=>{
   if(!this.p||!this.hasRendered||!this.onStart())return
   g.setPointerCapture(e.pointerId);const pos=at(e);this.active.set(e.pointerId,pos)
   if(this.active.size===2){this.pinching=true;this.drag=null;this.dist=pinch();this.clearPen();return}
   if(this.pinching)return
   const kind=e.button!==0||e.shiftKey?'pan':this.tool
   if(kind==='polygon'){this.polygon.push(pos);this.path(this.polygon,false);return}
   this.drag={kind,pts:[pos],last:pos}
   if(kind==='orbit')g.style.cursor='grabbing'
  }
  g.onpointermove=e=>{
   const pt=at(e)
   if(this.active.has(e.pointerId))this.active.set(e.pointerId,pt)
   if(this.pinching&&this.active.size===2){
    const r=pinch();this.zoom=clamp(this.zoom*r/Math.max(1,this.dist),.14,20);this.dist=r;this.render();return
   }
   if(!this.drag){
    if(this.tool==='polygon'&&this.polygon.length){this.path([...this.polygon,pt],false);return}
    if(['brush','erase'].includes(this.tool)){this.clearPen();this.pen.beginPath();this.pen.arc(...pt,+$('radius').value,0,Math.PI*2);this.pen.lineWidth=1.4;this.pen.strokeStyle='white';this.pen.stroke()}
    return
   }
   const {kind,pts,last}=this.drag,dx=pt[0]-last[0],dy=pt[1]-last[1]
   this.drag.last=pt
   if(kind==='orbit'){
    this.yaw+=dx*.008;this.pitch=clamp(this.pitch+dy*.008,-1.55,Math.PI/2)
    document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('on',b.dataset.view==='free'));this.render()
   }else if(kind==='pan'){this.panX+=dx;this.panY+=dy;this.render()}
   else{pts.push(pt);this.path(pts,false)}
  }
  g.onpointerup=e=>{
   this.active.delete(e.pointerId)
   if(!this.active.size)this.pinching=false
   if(!this.drag)return
   const {kind,pts}=this.drag;this.drag=null
   if(kind!=='orbit'&&kind!=='pan'){pts.push(at(e));this.path(pts,true)}
   g.style.cursor=this.tool==='orbit'?'grab':'crosshair'
  }
  g.onpointercancel=()=>this.abort()
  g.onpointerleave=()=>{if(!this.drag)this.clearPen()}
  g.onwheel=e=>{
   e.preventDefault();if(this.drag)return
   if(e.ctrlKey&&['brush','erase'].includes(this.tool)){
    $('radius').value=+$('radius').value-Math.sign(e.deltaY);$('radius').oninput();return
   }
   const [x,y]=at(e),before=this.zoom
   this.zoom=clamp(this.zoom*Math.exp(-e.deltaY*.0014),.14,20)
   const factor=1-this.zoom/before
   this.panX+=factor*(x-g.clientWidth*.417-this.panX);this.panY+=factor*(y-g.clientHeight*.515-this.panY);this.render()
  }
 }
}
