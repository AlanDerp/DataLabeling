const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const fs=require('node:fs'), path=require('node:path'), os=require('node:os'), {spawn,execFileSync}=require('node:child_process')
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
const url='http://127.0.0.1:8789/', query='?rec=20261119_144849&frame=6419&dust=1&compare=1'
async function main(){
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--disable-gpu','--disable-dev-shm-usage','--disable-background-networking']})
 let test,dir
 try {
 const page=await browser.newPage({viewport:{width:1440,height:960}})
 page.setDefaultTimeout(30000)
 const errors=[]
 page.on('pageerror',e=>{console.error(e.message);errors.push(e.message)})
 page.on('response',r=>{if(r.status()>=400)console.log('HTTP',r.url(),r.status())})
 const preview=async base=>{
  await page.goto(base+query)
  await page.waitForSelector('#dustModes:visible')
  await page.waitForFunction(()=>document.getElementById('dustInfo').innerText.includes('3,118'))
  console.log(base,await page.innerText('#dustBar'))
  assert.match(await page.innerText('#dustInfo'),/3,118/)
 }
 await preview(url)
 await page.evaluate(()=>document.fonts.ready)
 if(process.env.UPDATE_PREVIEW)await page.screenshot({path:path.join(__dirname,'preview-v2.png')})
 for(const width of [1280,1024,390]){
   await page.setViewportSize({width,height:width===390?852:768})
   await sleep(170)
   console.log(width,await page.evaluate(()=>[document.body.scrollWidth,document.getElementById('viewport').clientHeight,document.getElementById('dustBar').clientHeight]))
 }
 await page.setViewportSize({width:1440,height:960})
 const shapes=new Set()
 for(const mode of ['before','mask','clean']){
   await page.click('[data-dust='+mode+']')
   await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))))
   shapes.add(await page.evaluate(()=>document.getElementById('cloud').toDataURL().length))
 }
 assert.equal(shapes.size,3)
 const base=await page.getAttribute('#original','href')
 assert.equal(base,'http://127.0.0.1:8788/?rec=20261119_144849&frame=6419')
 await page.click('#closeDust')
 await page.click('#runDust')
 await page.waitForSelector('#dustModes:visible')
 await page.click('#next')
 const frame=async(id,mode)=>{
   await page.waitForFunction(([id,mode])=>document.getElementById('frame').innerText.endsWith(id)&&
       document.getElementById('dustInfo').innerText.includes('可新增')&&
       document.querySelector('[data-dust][aria-pressed=true]')?.dataset.dust===mode,[String(id),mode])
 }
 await frame(6463,'mask')
 assert.match(await page.innerText('#dustInfo'),/前帧 6419/)
 await page.click('[data-dust=clean]')
 await page.keyboard.press('ArrowLeft')
 await frame(6419,'clean')
 assert.match(page.url(),/frame=6419&dust=clean/)
 await page.reload()
 await frame(6419,'clean')
 await page.click('#play')
 await page.waitForFunction(()=>Number(document.getElementById('frame').innerText.split(' ').pop())>=6497)
 await page.click('#play')
 await page.waitForFunction(()=>location.href.endsWith('dust=clean')&&location.href.includes('frame='+Number(document.getElementById('frame').innerText.split(' ').pop())))
 assert.equal(await page.getAttribute('[data-dust=clean]','aria-pressed'),'true')
 await page.click('#frame')
 await page.fill('#idInput','8114')
 await page.press('#idInput','Enter')
 await frame(8114,'clean')
 console.log('jump to 8114',await page.innerText('#dustInfo'))
 // Inject a mismatched frame. A failure must clear this frame's mask, keep the
 // chosen mode and permit a retry. No writes are made to the live service.
 const frames=(await (await fetch(url+'api/index/20261119_144849')).json()).frames
 const i=frames.findIndex(f=>f.id===8114)
 await page.route('**/api/dust/**',route=>route.fulfill({status:200,body:Buffer.from([1]),
    headers:{'X-Model':'fusion-v2','X-Frame':'0','X-Dust':'1'}}),{times:1})
 await page.click('#next')
 await page.waitForSelector('#retryDust:visible')
 assert.ok(await page.isHidden('#applyDust'))
 assert.equal(await page.getAttribute('[data-dust=clean]','aria-pressed'),'true')
 await page.click('#retryDust')
 await frame(frames[i+1].id,'clean')
 const track=await page.locator('#track').boundingBox()
 await page.mouse.move(track.x+track.width*.53,track.y+16)
 await page.mouse.down()
 await page.mouse.move(track.x+1,track.y+16,{steps:10})
 await page.mouse.up()
 await page.waitForFunction(()=>Number(new URL(location.href).searchParams.get('frame'))<1300)
 const first=new URL(page.url()).searchParams.get('frame')
 await frame(first,'clean')
 assert.match(page.url(),/dust=clean/)
 console.log('retry and rapid scrub',first,await page.innerText('#dustInfo'))
 await page.click('#export')
 await page.waitForSelector('#exportAll:enabled')
 if(process.env.EXPORT_PREVIEW)await page.locator('#modal').screenshot({path:process.env.EXPORT_PREVIEW})
 await page.click('#close')
 await page.click('#closeDust')
 assert.ok(!page.url().includes('dust='))
 await page.waitForSelector('#dustModes',{state:'hidden'})
 await page.goto(base)
 await page.waitForFunction(()=>document.getElementById('frame').innerText.includes('6419'))
 assert.equal(await page.locator('#dustBar').count(),0)
 // All write tests use a new temporary state and ephemeral port.
 dir=fs.mkdtempSync(path.join(os.tmpdir(),'cargo-v2-ui-'))
 execFileSync(process.env.CARGO_PYTHON||'../.venv/bin/python',['-B','-c',
  "import sys,team,pathlib;team.setup(pathlib.Path(sys.argv[1])).user('qa@example.test','reviewer','test-session-only')",dir],{cwd:__dirname})
 const socket=require('node:net').createServer()
 await new Promise(r=>socket.listen(0,'127.0.0.1',r))
 const port=socket.address().port
 await new Promise(r=>socket.close(r))
 test=spawn('./start',['--state',dir,'--port',String(port)],{cwd:__dirname,stdio:['ignore','pipe','inherit']})
 await new Promise((resolve,reject)=>{test.once('exit',()=>reject(Error('isolated service failed')));test.stdout.once('data',resolve)})
 const local='http://127.0.0.1:'+port+'/'
 const key='20261119_144849/136'
 const get=async()=>Buffer.from(await (await fetch(local+'api/labels/'+key)).arrayBuffer())
 const seed=await get()
 const mask=Buffer.from(await(await fetch(local+'api/dust/'+key,{method:'POST',headers:{Origin:local.slice(0,-1),'X-Cargo':'1'}})).arrayBuffer())
 const ore=mask.indexOf(1),manual=mask.indexOf(0)
 seed[ore]=1;seed[manual]=11
 const init=await fetch(local+'api/save/'+key+'/0',{method:'POST',headers:{Origin:local.slice(0,-1),'X-Cargo':'1'},body:seed})
 assert.equal(init.status,200)
 await preview(local)
 assert.deepEqual(await get(),seed)
 const saved=Buffer.from(seed.map((v,i)=>v|mask[i]*8))
 for(const [btn,expected] of [['applyDust',saved],['undo',seed],['redo',saved]]){
   const response=page.waitForResponse(r=>r.url().startsWith(local+'api/save/'))
   await page.click('#'+btn)
   assert.equal((await response).status(),200)
   assert.ok((await get()).equals(expected),btn)
   if(btn==='applyDust')await frame(6419,'mask')
 }
 await page.click('#runDust')
 await frame(6419,'mask')
 await page.click('[data-dust=clean]')
 await page.click('#export')
 await page.waitForSelector('#modal[open]')
 await page.click('#exportOne')
 await page.waitForSelector('#packResult code')
 const single=await page.innerText('#packResult code')
 assert.ok(single.startsWith(dir+'/exports/'))
 const pcd=fs.readFileSync(single)
 const off=pcd.indexOf('DATA binary\n')+12
 assert.equal(pcd.length-off,saved.length*19)
 for(let i=0;i<saved.length;i++)assert.equal(pcd.readUInt16LE(off+i*19+16)+pcd[off+i*19+18]*8,saved[i])
 await page.click('#exportAll')
 await page.waitForSelector('#packProgress:visible')
 await page.click('#cancelExport')
 await page.waitForFunction(()=>document.getElementById('packResult').innerText.includes('已取消'))
 await page.click('#exportAll')
 await page.waitForSelector('#packProgress:visible')
 await page.click('#close')
 await page.click('#next')
 await frame(6463,'clean')
 await page.click('#export')
 await page.waitForSelector('#packProgress:visible')
 console.log('background job',await page.innerText('#packStatus'))
 await page.waitForSelector('#packResult code',{timeout:180000})
 const zip=await page.innerText('#packResult code')
 assert.ok(zip.startsWith(dir+'/exports/'))
 const detail=await page.innerText('#packResult')
 console.log(detail)
 execFileSync('python3',['-c',`
import sys, json, zipfile, pathlib
p=pathlib.Path(sys.argv[2])
source=pathlib.Path('../DustCloud/temp_20261119/full_calib_20261119_144849/workspace/index.json')
frames=json.loads(source.read_text())['frames']
with zipfile.ZipFile(sys.argv[1]) as z:
    rows=json.loads(z.read('manifest.json'))['frames']
    assert len(rows)==len(frames)==686 and len(z.namelist())==len(rows)+1
    assert z.read(rows[136]['file'])==p.read_bytes()
    for r,f in zip(rows,frames):
        assert (r['frame'],r['points'])==(f['id'],f['points'])
        data=z.read(r['file']).split(b'DATA binary\\n',1)[1]
        assert len(data)==19*r['points']
        if r['index']!=136:
            assert r['rev']==0 and r['dust']==0
            assert not data[16::19].strip(b'\\0') and not data[18::19].strip(b'\\0')
    print('Verified full archive:',len(rows),'frames,',sum(x['points'] for x in rows),'points')
`,zip,single],{stdio:'inherit'})
 assert.deepEqual(errors,[])
 console.log('PASS: compare, cross-frame preview/playback/jump, isolated save/undo/redo, PCD, cancel, full ZIP')
 }finally{
   if(test)test.kill('SIGTERM')
   if(dir)fs.rmSync(dir,{recursive:true,force:true})
   await browser.close()
 }
}
main().catch(e=>{console.error(e);process.exitCode=1})
