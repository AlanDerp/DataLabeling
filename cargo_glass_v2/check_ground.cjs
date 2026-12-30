// End-to-end ground review with all label and draft saves held in memory.
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
async function main(){
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--disable-gpu','--disable-dev-shm-usage','--disable-background-networking']})
 try{
  for(const frame of [8114,8477]){
   const page=await browser.newPage({viewport:{width:1600,height:1020}})
   page.setDefaultTimeout(20000)
   const errors=[]
   page.on('pageerror',e=>errors.push(e.message))
   let before,after,gotLayers
   await page.route('**/api/**',async route=>{
    const r=route.request(),name=new URL(r.url()).pathname.split('/')[2]
    if(name==='labels'){
     const response=await route.fetch()
     before=Buffer.from(await response.body())
     // Include known ore under some candidate rays to test hard protection.
     if(!process.argv[2])for(let i=0;i<before.length;i+=23)before[i]=(before[i]&8)|1
     return route.fulfill({body:before,contentType:'application/octet-stream',headers:{'X-Revision':'1'}})
    }
    if(r.method()==='GET'||['infer','projection'].includes(name))return route.continue()
    if(name==='layers'){
     const d=r.postDataJSON()
     gotLayers=d.layers
     return route.fulfill({json:{version:d.version+1}})
    }
    if(name==='save'){
      after=r.postDataBuffer()
      return route.fulfill({json:2})
    }
    errors.push(name)
    return route.abort()
   })
   await page.goto('http://127.0.0.1:8789/?rec=20261119_144849&frame='+frame+(process.argv[2]?'&target=3':''))
   await page.waitForSelector('#infer:enabled')
   if(!process.argv[2])await page.selectOption('#target','3')
   assert.equal(await page.inputValue('#target'),'3')
   assert.equal(await page.isChecked('#showAll'),false)
   assert.equal(await page.inputValue('#words'),'exposed floor')
   await page.waitForFunction(()=>document.getElementById('maskInfo').innerText!=='')
   const pending=page.waitForResponse(r=>r.url().includes('/api/infer/'))
   await page.click('#infer')
   const res=await pending
   const out=await res.json()
   assert.equal(res.status(),200,out.error)
   assert.ok(out.ground.geometry)
   await page.waitForSelector('#infer:enabled')
   assert.ok(gotLayers.forward[3].ground)
   console.log(frame,await page.innerText('#maskInfo'),out.ground,await page.innerText('#summary3'))
   if(frame===8114){
    await page.waitForSelector('#fusion:visible')
    assert.match(await page.innerText('#summary3'),/仅地面/)
    assert.ok(out.pixels>0)
    if(process.argv[2]){
     await page.waitForFunction(()=>!document.getElementById('inferInfo').textContent)
     await page.locator('.work').screenshot({path:process.argv[2]})
    }
    const save=page.waitForResponse(r=>r.url().includes('/api/save/'))
    await page.click('#accept3')
    await save
    let count=0
    assert.equal(after.length,before.length)
    for(let i=0;i<after.length;i++){
     if(after[i]!==before[i]){
      assert.equal(before[i]&7,0)
      assert.equal(after[i],before[i]|3)
      count++
     }
    }
    console.log('Ground changes',count)
    assert.ok(count>0)
   }else{
    assert.equal(out.pixels,0)
    assert.equal(await page.isVisible('#fusion'),false)
    assert.match(await page.innerText('#maskInfo'),/无可靠裸地/)
    assert.equal(after,undefined)
   }
   assert.deepEqual(errors,[])
   await page.close()
  }
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
