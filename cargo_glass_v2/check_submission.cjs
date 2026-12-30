// End-to-end editor + reviewer. All writes target an isolated temporary store.
const {chromium}=require('playwright')
const {spawn,execFileSync}=require('node:child_process')
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os')
async function main(){
 const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'cargo-review-'))
 const rec=process.env.CARGO_TEST_DATA?'20261119_144849':'20260101_120000'
 const setup=`
import sys,sqlite3,json
from server import Dataset,HERE,Path,team,frame_tags
tmp=Path(sys.argv[1])
from test_source import source, FIRST, REC
src=source(tmp)/('full_calib_'+REC)/'workspace'
w=tmp/src.parent.name/'workspace';w.mkdir(parents=True)
idx=json.loads((src/'index.json').read_text())
frames=idx['frames']=idx['frames'][FIRST:FIRST+5]
t0=frames[0]['time_s']
for f in frames:f['time_s']-=t0
idx['duration_s']=.4;idx['gaps']=[]
(w/'index.json').write_text(json.dumps(idx))
(w/'segments.json').write_text(json.dumps(dict(segments=[],revision=0)))
for k in ('frames','images'):(w/k).symlink_to(src/k)
ds=Dataset(tmp,tmp)
s=team.setup(tmp)
s.user('qa@example.test','reviewer','test-session-only')
rec=REC
for i,f in enumerate(frames):
    if i!=1:
        b=bytearray(f['points']);b[::6]=bytes([8])*len(b[::6]);ds.save(rec,i,0,b)
with sqlite3.connect(ds.db) as db:
    for i,tag in enumerate(('dust','clear','clear')):
        frame_tags.edit(db,rec,[f['id'] for f in frames],dict(first=i,last=i,label=tag,rev=i))
`
 let browser,test
 try{
  execFileSync(process.env.CARGO_PYTHON||'../.venv/bin/python',['-B','-c',setup,tmp],{cwd:__dirname})
  const socket=require('node:net').createServer()
  await new Promise(r=>socket.listen(0,'127.0.0.1',r))
  const port=socket.address().port
  await new Promise(r=>socket.close(r))
  test=spawn('./start',['--port',String(port),'--data',tmp,'--state',tmp],{cwd:__dirname,stdio:['ignore','pipe','inherit']})
  await new Promise((resolve,reject)=>{test.once('exit',()=>reject(Error('isolated server failed')));test.stdout.once('data',resolve)})
  const url='http://127.0.0.1:'+port
  browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--disable-dev-shm-usage','--disable-gpu','--disable-background-networking']})
  const edit=await browser.newPage(),qa=await browser.newPage({viewport:{width:1440,height:960}}),errors=[]
  for(const p of [edit,qa]){
    p.on('console',m=>{if(m.type()==='error')console.log('CONSOLE',m.text())});p.on('pageerror',e=>{errors.push(e.message);console.log('PAGE',e.message)})
    p.on('response',r=>{if(r.status()>=400)console.log(r.status(),r.url())})
    p.setDefaultTimeout(13000)
  }
  qa.on('dialog',d=>d.accept())
  const remote=process.env.CARGO_TEST_REMOTE==='1'
  let thumbAttempts=0,resumed=false
  if(remote){
    // Use the same temporary reviewer account, with the Tailscale UI on loopback.
    await qa.route('**/team/api/tasks',async route=>{
      const response=await route.fetch(),json=await response.json()
      if(json.user)json.user.dustOnly=true
      await route.fulfill({response,json})
    })
    await qa.route('**/thumb/*',route=>++thumbAttempts===1?route.abort():route.continue())
    qa.on('response',r=>{if(r.url().includes('/packed/')&&r.status()===206)resumed=true})
    await qa.addInitScript(()=>{
      const request=window.fetch
      let partial=true
      window.fetch=async(...args)=>{
        const res=await request(...args)
        if(!partial||!res.url.includes('/packed/'))return res
        partial=false
        const reader=res.body.getReader()
        let first=true
        return new Response(new ReadableStream({
          async pull(c){
            if(first){first=false;c.enqueue((await reader.read()).value.subarray(0,1024))}
            else{await reader.cancel();c.error(Error('simulated disconnect'))}
          }
        }),{headers:res.headers})
      }
    })
  }
  await qa.goto(url+'/team.html')
  await qa.waitForResponse(()=>false,{timeout:250}).catch(()=>{})
  await qa.fill('#name','qa@example.test');await qa.fill('#password','test-session-only');await qa.click('#login button')
  await qa.waitForSelector('#drList:visible')
  await edit.goto(url+'/?rec='+rec+'&frame=6419')
  await edit.waitForFunction(()=>document.querySelector('#frame').textContent.includes('6419'))
  await edit.click('#export');await edit.click('#exportAll')
  await edit.waitForSelector('#packResult a')
  assert.match(await edit.innerText('#packResult'),/已导出并提交/)
  const ready=async n=>qa.waitForFunction(id=>document.querySelector('#drFrame').textContent.endsWith(id)&&!document.querySelector('#drLoad').textContent&&document.querySelector('#drCloud').width>400,String(n))
  await ready(6419)
  console.log('synchronized',await qa.innerText('#drStats'),await qa.innerText('#drCounts'))
  assert.match(await qa.innerText('#drStats'),/未标 2/)
  const pixels=async()=>qa.evaluate(async()=>{
    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))
    const el=document.getElementById('drCloud')
    const p=new Uint32Array(el.getContext('2d').getImageData(0,0,el.width,el.height).data.buffer)
    return [p.filter(v=>v===0xff2c9bff).length,p.filter(v=>v===0xffffb562).length]
  })
  const before=await pixels()
  console.log('orange and blue',before)
  assert.ok(before.every(n=>n>0))
  if(remote){
    await qa.waitForSelector('#drPhoto:visible')
    assert.ok(thumbAttempts>=2)
    assert.equal(await qa.getAttribute('#drLight','aria-pressed'),'true')
    await qa.click('#drOriginal');await qa.waitForSelector('#drSource:visible');await qa.click('#drClosePhoto')
    await qa.click('[data-rmode=only]');assert.equal((await pixels())[1],0)
    await qa.click('[data-rmode=robot]');await qa.click('[data-rmode=mask]')
    await qa.click('#drFull');await ready(6419);assert.ok(resumed)
    assert.ok((await pixels()).every(n=>n>0))
    await qa.click('#drLight');await ready(6419)
    console.log('PASS remote projection, photo retry, original, partial 3D resume')
  }
  await qa.screenshot({path:path.join(tmp,'review.png'),fullPage:true})
  await qa.click('[data-rmode=clean]');assert.equal((await pixels())[0],0)
  await qa.click('[data-rmode=mask]')
  await qa.click('#drOK');await ready(6463)
  await qa.click('#drMissing');await ready(6533)
  assert.ok(await qa.isDisabled('#drOK'));assert.ok(await qa.isDisabled('#drAccept'))
  await qa.fill('#drNote','缺少帧级标签');await qa.click('#drFlag')
  await qa.waitForSelector('#drReject:enabled')
  await qa.locator('#drRange').scrollIntoViewIfNeeded()
  const box=await qa.locator('#drRange').boundingBox()
  await qa.mouse.move(box.x+box.width*.75,box.y+box.height/2);await qa.mouse.down()
  await qa.mouse.move(box.x+box.width*.51,box.y+box.height/2,{steps:10});await qa.mouse.up()
  await ready(6497)
  assert.match(await qa.innerText('#drIssue'),/clear 帧仍有尘点/)
  await qa.click('#drHold');await qa.waitForFunction(()=>document.querySelector('#drDecision').textContent==='已挂起')
  await qa.click('#drHold');await qa.waitForSelector('#drReject:enabled')
  await qa.click('#drReject');await qa.waitForFunction(()=>document.querySelector('#drDecision').textContent==='已驳回')
  await edit.click('#exportOne');await edit.waitForFunction(()=>document.querySelector('#packResult').innerText.includes('单帧 V'))
  await qa.click('#drLatest');await ready(6419)
  await qa.click('#drOK');await qa.waitForSelector('#drAccept:enabled');await qa.click('#drAccept')
  await qa.waitForFunction(()=>document.querySelector('#drDecision').textContent==='扬尘通过')
  if(remote)assert.ok(await qa.isHidden('#oldTab'))
  else{
    await qa.click('#oldTab');await qa.waitForSelector('#classic:visible')
    await qa.click('#dustTab');await ready(6419)
  }
  await qa.setViewportSize({width:390,height:844})
  assert.ok(await qa.evaluate(()=>document.body.scrollWidth<=innerWidth))
  await qa.click('#logout');await qa.waitForSelector('#login:visible')
  assert.deepEqual(errors,[])
  console.log('PASS submit+sync, color separation, drag, problem, reject, hold/resume, single acceptance, classic and mobile')
 }finally{if(browser)await browser.close();if(test)test.kill('SIGTERM');fs.rmSync(tmp,{recursive:true,force:true})}
}
main().catch(e=>{console.error(e);process.exitCode=1})
