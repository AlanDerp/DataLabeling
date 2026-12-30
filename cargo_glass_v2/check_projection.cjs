// Exercise real SAM 3 and projection. Keep edits local to this browser test.
const assert=require('node:assert/strict')
const {chromium}=require('playwright')
async function main(){
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--disable-gpu','--disable-dev-shm-usage','--disable-background-networking']})
 try{
  const page=await browser.newPage({viewport:{width:1600,height:1020}})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/api/**',route=>{
   const r=route.request(), name=new URL(r.url()).pathname.split('/')[2]
   if(r.method()==='GET'||['infer','projection'].includes(name))return route.continue()
   if(name==='layers')return route.fulfill({json:{version:r.postDataJSON().version+1}})
   if(name==='save')return route.fulfill({json:Number(r.url().split('/').pop())+1})
   errors.push(name)
   return route.abort()
  })
  await page.goto('http://127.0.0.1:8789/?rec=20261119_144849&frame=6419')
  await page.waitForSelector('#infer:enabled')
  await page.selectOption('#target','1')
  await page.click('#config')
  await page.uncheck('#grid')
  await page.click('#config')
  await page.click('#ghost')
  await page.waitForLoadState('networkidle')
  const frame=()=>page.evaluate(async()=>{
   await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r())))
   const c=document.querySelector('#cloud')
   // Ignore the orientation axes in the bottom-left corner.
   const data=c.getContext('2d').getImageData(100,0,c.width-100,c.height).data
   let gray=0,orange=0,pink=0,other=0,ghost=0
   for(let i=0;i<data.length;i+=4){
    const r=data[i],g=data[i+1],b=data[i+2],a=data[i+3]
    if(!a)continue
    if(r===g&&g===b){gray++;if(r===72)ghost++}
    else if(r===255&&g===159&&b===35)orange++
    else if(r===255&&g===60&&b===154)pink++
    else other++
   }
   return {gray,orange,pink,other,ghost}
  })
  const original=await frame()
  assert.ok(original.other>1000)
  await page.click('#infer')
  await page.waitForSelector('#fusion:visible')
  const review=await frame()
  console.log({original,review})
  assert.equal(review.other,0)
  assert.ok(review.gray>1000&&review.orange>100&&review.ghost>0)
  assert.equal(await page.isVisible('#scale'),false)
  if(process.argv[2])await page.locator('#viewport').screenshot({path:process.argv[2]})
  await page.click('#discard3')
  assert.deepEqual(await frame(),original)
  assert.equal(await page.isVisible('#scale'),true)
  await page.click('#preview3')
  await page.waitForSelector('#fusion:visible')
  assert.deepEqual(await frame(),review)
  await page.click('#accept3')
  const after=await frame()
  assert.ok(after.other>1000&&after.orange===0)
  assert.equal(await page.isVisible('#scale'),true)
  await page.click('#undo')
  assert.deepEqual(await frame(),original)
  assert.deepEqual(errors,[])
  console.log('PASS: grayscale preview, gray neighbors, cancel, repeat preview, confirm, undo')
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
