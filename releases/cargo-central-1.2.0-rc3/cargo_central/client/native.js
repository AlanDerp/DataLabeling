'use strict';
const screenView = document.getElementById('screen');
const nativeStatus = document.getElementById('nativeState');
let studioId = null, epoch = 0, events = [], sending, imageURL, screenTimer, dragButton = 0;
const keys = {Control:'Control_L',Shift:'Shift_L',Enter:'Return',' ':'space',ArrowUp:'Up',ArrowDown:'Down',ArrowLeft:'Left',ArrowRight:'Right','-':'minus','.':'period'};
const held = new Set();
let lastInput = 0;

function nativeStop(){
    epoch++;
    studioId = null;
    events = [];
    held.clear();
    dragButton = 0;
    clearTimeout(screenTimer);
    document.getElementById('native').hidden = true;
    screenView.removeAttribute('src');
    if(imageURL) URL.revokeObjectURL(imageURL);
    imageURL = null;
}
async function rpc(payload, id = studioId){
    const init = payload ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)} : {};
    const response = await fetch('/api/packs/'+id+'/studio', init);
    if(!response.ok){
        const error = new Error((await response.json()).error);
        error.status = response.status;
        throw error;
    }
    return response;
}
function nativeStart(id){
    nativeStop();
    studioId = id;
    const token = epoch;
    document.getElementById('native').hidden = false;
    nativeStatus.textContent = '正在连接标注工作台…';
    let attached = false;
    async function tick(){
        if(token !== epoch) return;
        try{
            if(!attached){await rpc({type:'attach'},id);attached=true}
            const blob = await (await rpc(null,id)).blob();
            if(token !== epoch) return;
            const previous = imageURL;
            imageURL = URL.createObjectURL(blob);
            screenView.src = imageURL;
            if(previous) URL.revokeObjectURL(previous);
            nativeStatus.textContent = '';
        }catch(error){
            if(token !== epoch) return;
            nativeStop();
            if(error.status===403 || error.status===401){
                await list().catch(e=>text('msg',e.message));
            }else{
                text('msg',error.message+'。请点击“刷新任务”重连。');
            }
            return;
        }
        screenTimer = setTimeout(tick,performance.now()-lastInput < 1000 ? 20 : 200);
    }
    tick();
}
async function drain(){
    if(sending) await sending;
    if(!events.length || !studioId) return;
    const id = studioId;
    sending = (async()=>{
        while(events.length && studioId===id) await rpc({type:'input',events:events.splice(0,100)},id);
    })();
    try{await sending}finally{sending=null}
}
function push(...items){
    if(!studioId) return;
    lastInput = performance.now();
    events.push(...items);
    if(!sending) drain().catch(e=>text('msg',e.message));
}
async function saveRemote(){
    if(!studioId) return;
    await drain();
    await rpc({type:'save'});
}
function pointer(e){
    const r = screenView.getBoundingClientRect();
    return ['move',Math.floor(1440*(e.clientX-r.left)/r.width),Math.floor(900*(e.clientY-r.top)/r.height)];
}
screenView.onpointerdown = e=>{
    screenView.focus({preventScroll:true});
    screenView.setPointerCapture(e.pointerId);
    dragButton = e.button+1;
    push(pointer(e),['down',dragButton]);
    e.preventDefault();
};
screenView.onpointermove = e=>{
    if(events.at(-1)?.[0]==='move' && !dragButton) events.pop();
    push(pointer(e));
};
screenView.onpointerup = e=>{push(pointer(e),['up',e.button+1]);dragButton=0};
screenView.onpointercancel = ()=>{if(dragButton) push(['up',dragButton]);dragButton=0};
screenView.oncontextmenu = e=>e.preventDefault();
screenView.addEventListener('wheel',e=>{
    e.preventDefault();
    if(!e.deltaY) return;
    const button = e.deltaY<0 ? 4 : 5;
    const wheel = [pointer(e),['down',button],['up',button]];
    // Ctrl may have been pressed before the remote canvas received focus.
    if(e.ctrlKey && !held.has('Control_L')){
        push(['keyDown','Control_L'],...wheel,['keyUp','Control_L']);
    }else{
        push(...wheel);
    }
},{passive:false});
for(const kind of ['keydown','keyup']){
    screenView.addEventListener(kind,e=>{
        if(e.isComposing) return;
        if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='v') return;
        e.preventDefault();
        const key = keys[e.key] || (e.key.length===1 ? e.key.toLowerCase() : e.key);
        if(kind==='keydown') held.add(key); else held.delete(key);
        push([kind==='keydown'?'keyDown':'keyUp',key]);
    });
}
screenView.onblur = ()=>{for(const key of held) push(['keyUp',key]);held.clear()};
screenView.onpaste = e=>{
    e.preventDefault();
    rpc({type:'text',text:e.clipboardData.getData('text/plain')}).catch(err=>text('msg',err.message));
};
document.getElementById('wide').onclick = ()=>document.fullscreenElement ? document.exitFullscreen() : document.getElementById('native').requestFullscreen();
document.getElementById('returnList').onclick = async()=>{
    try{await saveRemote();await list()}catch(err){text('msg',err.message)}
};
document.getElementById('reloadDraft').onclick = async()=>{
    if(!window.confirm('从中心重新载入当前帧并放弃本会话未保存的修改？')) return;
    try{await drain();await rpc({type:'reload'})}catch(err){text('msg',err.message)}
};
document.getElementById('refFile').onchange = async e=>{
    try{
        const f=e.target.files[0];
        if(!f) return;
        if(f.size>64*1024*1024) throw Error('二维参考标注超过 64 MiB');
        const reader = new FileReader();
        const data = await new Promise((resolve,reject)=>{
            reader.onload=()=>resolve(reader.result.split(',')[1]);
            reader.onerror=reject;
            reader.readAsDataURL(f);
        });
        await drain();
        await rpc({type:'reference',format:f.name.toLowerCase().endsWith('.png')?'png':'json',data});
        text('msg','已载入参考标注，请核对候选');
    }catch(err){text('msg',err.message)}finally{e.target.value=''}
};
