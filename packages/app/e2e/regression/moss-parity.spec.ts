import {expect,test,type Page} from '@playwright/test'
import {base64Encode} from '@opencode-ai/core/util/encode'
import {mockOpenCodeServer} from '../utils/mock-server'
import {installSseTransport} from '../utils/sse-transport'
const directory='/moss/parity',id='ses_moss_parity',title='Moss live parity'
const now=1700000000000
const user={id:'msg_user',sessionID:id,role:'user',agent:'build',model:{providerID:'opencode',modelID:'test'},time:{created:now}}
const assistant={id:'msg_answer',sessionID:id,role:'assistant',parentID:user.id,agent:'build',mode:'build',modelID:'test',providerID:'opencode',path:{cwd:directory,root:directory},cost:0,tokens:{input:0,output:0,reasoning:0,cache:{read:0,write:0}},time:{created:now+1}}
const text=(messageID:string,partID:string,value:string)=>({id:partID,sessionID:id,messageID,type:'text',text:value})
type Envelope={directory:string;payload:{type:string;properties:Record<string,unknown>}}
async function setup(page:Page,options:{status?:()=>Record<string,unknown>;vcs?:unknown[];parts?:Record<string,unknown>[];sessionTitle?:string}={}){
 await mockOpenCodeServer(page,{directory,project:{id:'proj_moss_parity',worktree:directory,name:'Moss Parity',vcs:'git',time:{created:now,updated:now},sandboxes:[]},provider:{all:[{id:'opencode',name:'OpenCode',models:{test:{id:'test',name:'Test',limit:{context:200000}}}}],connected:['opencode'],default:{providerID:'opencode',modelID:'test'}},sessions:[{id,projectID:'proj_moss_parity',directory,title:options.sessionTitle??title,version:'dev',time:{created:now,updated:now}}],pageMessages:()=>({items:[{info:user,parts:[text(user.id,'prt_user','Show live tools and delegated work.')]},{info:assistant,parts:options.parts??[text(assistant.id,'prt_text','Ready to inspect live data.')]}]}),sessionStatus:options.status,vcsDiff:options.vcs,fileList:()=>[{name:'client.ts',path:'src/client.ts',type:'file',ignored:false}],fileContent:()=>({type:'text',content:'export const live = true',encoding:'utf-8'})})
 await page.route('**/pty/shells*',route=>route.fulfill({json:[],headers:{'access-control-allow-origin':'*'}}))
 await page.addInitScript(()=>localStorage.setItem('settings.v3',JSON.stringify({general:{newLayoutDesigns:true,mossDesign:true,showReasoningSummaries:true}})))
 const transport=await installSseTransport<Envelope>(page,{server:process.env.PLAYWRIGHT_BASE_URL||'http://127.0.0.1:3001'})
 await page.goto(`/${base64Encode(directory)}/session/${id}`)
 await expect(page.locator('#ses .hd h1')).toHaveText(options.sessionTitle??title);await expect(page.locator('#ses .tl')).toContainText('Show live tools')
 await transport.waitForConnection()
 const send=(type:string,properties:Record<string,unknown>)=>transport.send({directory,payload:{type,properties}})
 return {send,transport}
}
test('question answers belong to their request and old response errors cannot leak',async({page})=>{
 const {send}=await setup(page)
 const deferred=Promise.withResolvers<void>(),started=Promise.withResolvers<void>()
 await page.route(url=>url.pathname.includes('/question/')&&url.pathname.endsWith('/reply'),async route=>{started.resolve();await deferred.promise;await route.fulfill({status:500,json:{name:'Error',message:'old request failed'}})})
 const request=(requestID:string,question:string)=>({id:requestID,sessionID:id,questions:[{header:'Answer',question,options:[],custom:true}]})
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await send('question.asked',request('q_one','First request?'))
 await expect(page.locator('.moss-question canvas[data-orb="listening"]')).toHaveCount(1)
 await expect(page.locator('.moss-stream-status')).toBeHidden()
 const dock=page.locator('.moss-question'),input=dock.getByRole('textbox',{name:'First request?'})
 await input.fill('First answer');await dock.getByRole('button',{name:'Submit',exact:true}).click();await started.promise
 await send('question.rejected',{sessionID:id,requestID:'q_one'})
 await send('question.asked',request('q_two','Second request?'))
 await expect(dock.getByRole('textbox',{name:'Second request?'})).toHaveValue('')
 deferred.resolve()
 await expect(dock.getByRole('button',{name:'Submit',exact:true})).toBeDisabled()
 await expect(dock.getByRole('alert')).toHaveCount(0)
 await dock.getByRole('textbox',{name:'Second request?'}).fill('New answer')
 await expect(dock.getByRole('button',{name:'Submit',exact:true})).toBeEnabled()
})
test('Files uses real listing and file content; an authoritative empty diff clears old changes',async({page})=>{
 const {send}=await setup(page,{vcs:[{file:'src/client.ts',additions:2,deletions:0,patch:'+ export const live = true'}]})
 const side=page.locator('aside.side')
 await side.getByRole('button',{name:'Files',exact:true}).click()
 await side.getByRole('button',{name:'client.ts',exact:true}).click()
 await expect(page.getByRole('dialog').locator('.moss-reader-code')).toContainText('export const live = true')
 await page.keyboard.press('Escape');await expect(page.getByRole('dialog')).toHaveCount(0)
 await side.getByRole('button',{name:'Review',exact:true}).click()
 await side.getByRole('button',{name:'turn',exact:true}).click()
 await send('session.diff',{sessionID:id,diff:[{file:'old.ts',additions:1,deletions:0,patch:'+ old'}]})
 await expect(side).toContainText('old.ts')
 await send('session.diff',{sessionID:id,diff:[]})
 await expect(side).not.toContainText('old.ts');await expect(side).toContainText('No changes')
})
test('focus reconciles an offline-ended run instead of leaving historical thinking live',async({page})=>{
 let statuses:Record<string,unknown>={[id]:{type:'busy'}}
 const {send}=await setup(page,{status:()=>statuses,parts:[{...text(assistant.id,'prt_reasoning','Inspecting the current run'),type:'reasoning',time:{start:now+1}}]})
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await expect(page.locator('.moss-stream-status')).toBeVisible()
 statuses={}
 await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
 await expect(page.locator('.moss-stream-status')).toBeHidden()
 await expect(page.locator('[data-part-id="prt_reasoning"]')).not.toContainText('Thinking')
 await expect(page.locator('[data-part-id="prt_reasoning"] canvas')).toHaveCount(0)
})
test('prototype visual states use real disposition metadata and obey themes and narrow layout',async({page},info)=>{
 await page.clock.setFixedTime(now+33000)
 const disposition={id:'prt_002_disposition',sessionID:id,messageID:assistant.id,type:'tool',tool:'consultant_disposition',callID:'call_disposition',state:{status:'completed',input:{consultant_result_id:'result_one'},output:'Review reconciled',metadata:{consultantGate:{phase:'disposition',resultID:'result_one',dispositions:[{id:'F1',finding:'Add jitter',action:'ACCEPT',reason:'Prevents synchronized retries',evidence:['client.ts:88']},{id:'F2',finding:'Rewrite the queue',action:'REJECT',reason:'Outside scope',evidence:['queue.ts']}]}},title:'Review reconciliation',time:{start:now+2,end:now+3}}}
 const {send}=await setup(page,{parts:[{...text(assistant.id,'prt_001_reasoning','Checking cancellation before retrying.'),type:'reasoning',time:{start:now+1}},disposition,text(assistant.id,'prt_003_final','The changes are ready for review.')]})
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await page.locator('[data-part-id="prt_002_disposition"] > summary').click()
 await expect(page.locator('[data-part-id="prt_002_disposition"]')).toContainText('Prevents synchronized retries')
 for(const width of [1600,1440,390])for(const colorScheme of ['light','dark'] as const){
  await page.setViewportSize({width,height:width===390?844:1000});await page.emulateMedia({colorScheme})
  await expect(page.locator('html')).toHaveAttribute('data-color-scheme',colorScheme)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath(`moss-${width}-${colorScheme}.png`)})
 }
 await page.emulateMedia({reducedMotion:'reduce'})
 await send('session.status',{sessionID:id,status:{type:'idle'}})
 await expect(page.locator('.moss-stream-status')).toBeHidden()
})

test('permission listening state clears on reply and Continue prepares an unsent scoped draft',async({page})=>{
 const {send,transport}=await setup(page)
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await send('permission.asked',{id:'per_one',sessionID:id,permission:'bash',patterns:['bun test'],always:[],metadata:{}})
 await expect(page.locator('.moss-permission canvas[data-orb="listening"]')).toHaveCount(1)
 await expect(page.locator('.moss-stream-status')).toBeHidden()
 await send('permission.replied',{sessionID:id,requestID:'per_one',response:'once'})
 await expect(page.locator('.moss-permission')).toHaveCount(0)
 const interrupted={id:'evt_interrupted',type:'session.execution.interrupted',created:now+50,data:{sessionID:id}}
 await transport.send({directory,payload:{type:'session.status',properties:{sessionID:id,status:{type:'idle'}},current:interrupted}} as Parameters<typeof transport.send>[0])
 const button=page.getByRole('button',{name:'Continue run',exact:true})
 await expect(button).toBeVisible();await button.click()
 const editor=page.locator('.sess-comp [contenteditable="true"]')
 await expect(editor).toContainText('Continue the interrupted task.')
 await expect(editor).toBeFocused()
 await expect(page.locator('.tl .user')).toHaveCount(1)
 await editor.fill('Keep my existing draft');await button.click()
 await expect(editor).toContainText('Keep my existing draft')
})

test('context tools collapse together without losing outputs, errors, or chronological boundaries',async({page})=>{
 const tool=(partID:string,name:string,status='completed')=>({id:partID,sessionID:id,messageID:assistant.id,type:'tool',tool:name,callID:partID,state:{status,input:{filePath:'client.ts',pattern:'retry'},metadata:{},...(status==='error'?{error:'Search failed',output:'partial output'}:{output:'Complete original output'}),title:name,time:{start:now+2,end:now+3}}})
 const {send}=await setup(page,{parts:[tool('prt_001','read'),tool('prt_002','grep'),text(assistant.id,'prt_003','After gathered context')]})
 const group=page.locator('.activity-group')
 await expect(group).toHaveCount(1);await expect(group.locator('summary.group-heading')).toContainText('2 tool calls')
 await expect(group).not.toHaveAttribute('open','')
 await group.locator('summary.group-heading').click()
 await group.locator('[data-part-id="prt_001"] summary.tool-head').click()
 await expect(group).toContainText('Complete original output')
 await send('message.part.updated',{part:tool('prt_002','grep','error')})
 await expect(group).toHaveAttribute('open','')
 await expect(group.locator('[data-part-id="prt_002"]')).toHaveAttribute('open','')
 await expect(group).toContainText('Search failed')
 await expect.poll(()=>page.locator('.moss-feed-content [data-part-id]').evaluateAll(nodes=>nodes.map(n=>n.getAttribute('data-part-id')))).toEqual(['prt_001','prt_002','prt_003'])
})

test('a missing persisted conversation stays scoped and leaves navigation usable',async({page})=>{
 await setup(page)
 await page.route(url=>url.pathname==='/session/ses_missing_history',route=>route.fulfill({status:404,json:{_tag:'SessionNotFoundError',sessionID:'ses_missing_history',message:'Session not found'}}))
 await page.goto(`/${base64Encode(directory)}/session/ses_missing_history`)
 await expect(page.locator('header.bar')).toBeVisible()
 await expect(page.getByText('This session cannot be found',{exact:true})).toBeVisible()
 await expect(page.getByRole('button',{name:'Home',exact:true})).toBeVisible()
 const tab=page.locator('.tabs .tab').filter({hasText:new RegExp(`^(${title}|${id})$`)})
 await tab.click()
 await expect(page.locator('#ses .hd h1')).toHaveText(title)
 await expect(page.locator('#ses .tl')).toContainText('Show live tools')
})

test('View all sessions opens the real server index including sessions outside the open rail',async({page})=>{
 await setup(page)
 await page.getByRole('button',{name:'View all sessions',exact:true}).click()
 await expect(page.locator('[data-name="home-board"]')).toBeVisible()
 await expect(page.locator('[data-name="home-board"]')).toContainText(title)
 await page.locator('[data-name="home-board"]').getByRole('button',{name:new RegExp(title)}).click()
 await expect(page.locator('#ses .hd h1')).toHaveText(title)
})

test('panel toggles resize the chat and tab close never deletes or interrupts a session',async({page},info)=>{
 await setup(page)
 const destructive:string[]=[]
 page.on('request',r=>{if(r.method()==='DELETE'||/\/(abort|interrupt)$/.test(new URL(r.url()).pathname))destructive.push(r.url())})
 const chat=page.locator('#ses'),width=()=>chat.evaluate(el=>el.getBoundingClientRect().width)
 const before=await width()
 await page.getByRole('button',{name:'Collapse projects and sessions',exact:true}).click()
 await expect(page.locator('#moss-rail')).toBeHidden()
 await expect.poll(width).toBeGreaterThan(before+200)
 await page.getByRole('button',{name:'Collapse inspector',exact:true}).click()
 await expect(page.locator('aside.side')).toBeHidden()
 await expect.poll(width).toBeGreaterThan(before+450)
 await page.getByRole('button',{name:'Expand inspector',exact:true}).click()
 await expect(page.locator('aside.side')).toBeVisible()
 await page.getByRole('button',{name:'Expand projects and sessions',exact:true}).click()
 await expect.poll(width).toBe(before)
 await page.screenshot({path:info.outputPath('panels-expanded.png')})
 const close=page.getByRole('button',{name:new RegExp(`^Close tab: (${title}|${id})$`)})
 await close.click()
 await expect(close).toHaveCount(0)
 expect(destructive).toEqual([])
})

test('background visibility and a failed focus refresh do not stop the live UI',async({page})=>{
 const {send}=await setup(page,{status:()=>({[id]:{type:'busy'}})})
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await expect(page.locator('.moss-stream-status')).toBeVisible()
 let interruptions=0
 page.on('request',r=>{if(/\/(abort|interrupt)$/.test(new URL(r.url()).pathname))interruptions++})
 await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'));window.dispatchEvent(new Event('blur'))})
 await send('message.part.delta',{sessionID:id,messageID:assistant.id,partID:'prt_text',field:'text',delta:' Still running in background.'})
 await expect(page.locator('[data-part-id="prt_text"]')).toContainText('Still running in background.')
 await page.route(url=>url.pathname==='/session/status',route=>route.fulfill({status:503,json:{message:'Transient failure'}}))
 const failed=page.waitForResponse(r=>new URL(r.url()).pathname==='/session/status'&&r.status()===503)
 await page.evaluate(()=>{Object.defineProperty(document,'hidden',{configurable:true,value:false});window.dispatchEvent(new Event('focus'))})
 await failed
 await expect(page.locator('.moss-stream-status')).toBeVisible()
 expect(interruptions).toBe(0)
})

test('restoring a project chat cannot replace busy status with an unrelated empty snapshot',async({page})=>{
 const {send}=await setup(page,{status:()=>({[id]:{type:'busy'}})})
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 await expect(page.locator('.moss-stream-status')).toBeVisible()
 await page.route(url=>url.pathname==='/session/status',route=>{
  const scoped=new URL(route.request().url()).searchParams.get('directory')===directory
  return route.fulfill({json:scoped?{[id]:{type:'busy'}}:{}})
 })
 const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/session/status')
 await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
 await response
 await expect(page.locator('.moss-stream-status')).toBeVisible()
 await expect(page.locator('#ses .hd .pill')).toHaveAttribute('data-code','working')
 await send('message.part.delta',{sessionID:id,messageID:assistant.id,partID:'prt_text',field:'text',delta:' Still running after restore.'})
 await expect(page.locator('[data-part-id="prt_text"]')).toContainText('Still running after restore.')
})

test('provider ID refresh preserves local identity, metadata, and current-input boundary',async({page})=>{
 await setup(page)
 let metadata:Record<string,string>={custom:'keep'}
 await page.route(url=>url.pathname===`/session/${id}`,async route=>{
  if(route.request().method()!=='PATCH')return route.fallback()
  metadata=route.request().postDataJSON().metadata
  await route.fulfill({json:{id,projectID:'proj_moss_parity',directory,title,version:'dev',metadata,time:{created:now,updated:now}}})
 })
 // Server GET is authoritative and may contain unrelated user metadata.
 await page.route(url=>url.pathname===`/session/${id}`&&url.search==='',async route=>{
  if(route.request().method()!=='GET')return route.fallback()
  await route.fulfill({json:{id,projectID:'proj_moss_parity',directory,title,version:'dev',metadata,time:{created:now,updated:now}}})
 })
 const button=page.getByRole('button',{name:'Refresh provider IDs',exact:true})
 await button.click()
 await expect(page.locator('.moss-identity')).toContainText('New conversation IDs are ready for your next message. Provider usage limits still apply.')
 expect(metadata.custom).toBe('keep')
 expect(metadata['moss.providerIdentity']).toMatch(/^[0-9a-f-]{36}$/i)
 expect(metadata['moss.providerIdentity.after']).toBe(user.id)
 expect(metadata['moss.providerIdentity.previous']).toBe('')
 await expect(page.locator('#ses .hd h1')).toHaveText(title)
 await expect(page.locator('.tl .user')).toHaveCount(1)
 await expect(page.locator('.tl')).toContainText('Show live tools and delegated work.')
})

test('session timer catches up from wall time and stops at the confirmed completion',async({page})=>{
 await page.clock.setFixedTime(now)
 const {send}=await setup(page)
 await send('session.status',{sessionID:id,status:{type:'busy'}})
 const timer=page.getByLabel('Session elapsed time',{exact:true})
 await expect(timer).toHaveText('00:00')
 await page.clock.setFixedTime(now+9000)
 await expect(timer).toHaveText('00:09')
 await send('message.updated',{info:{...assistant,time:{created:now+1,completed:now+10000}}})
 await send('session.status',{sessionID:id,status:{type:'idle'}})
 await expect(timer).toHaveText('00:10')
 await page.clock.setFixedTime(now+50000)
 await expect(timer).toHaveText('00:10')
})

test('cold server-scoped navigation escapes a missing tab without suspending the shell',async({page})=>{
 await setup(page)
 const href=`/server/${base64Encode('http://127.0.0.1:3001')}/session/${id}`
 await page.locator('.tabs .tab-close').first().click()
 await page.route(url=>url.pathname==='/session/ses_missing_cold',route=>route.fulfill({status:404,json:{_tag:'SessionNotFoundError',sessionID:'ses_missing_cold',message:'Session not found'}}))
 await page.goto(href!.replace(id,'ses_missing_cold'))
 await expect(page.getByText('This session cannot be found',{exact:true})).toBeVisible()
 await page.getByRole('button',{name:'View all sessions',exact:true}).click()
 await page.locator('[data-name="home-board"]').getByRole('button',{name:new RegExp(title)}).click()
 await expect(page.locator('#ses .hd h1')).toHaveText(title)
 await expect(page.locator('#ses .tl')).toContainText('Show live tools')
})

test('long tab titles ellipsize inside the selector and leave the close button clear',async({page},info)=>{
 const longTitle='VeryLongSessionTitleWithoutBreaks'.repeat(15)
 await setup(page,{sessionTitle:longTitle})
 const tab=page.locator('.tabs .tab').filter({hasText:longTitle})
 await expect(tab.locator('.tab-title')).toHaveText(longTitle)
 for(const width of [1440,390]){
  await page.setViewportSize({width,height:1000})
  const geometry=await tab.evaluate(node=>{const title=node.querySelector('.tab-title')!,close=node.querySelector('.tab-close')!,r=node.getBoundingClientRect(),t=title.getBoundingClientRect(),c=close.getBoundingClientRect();return{width:r.width,titleRight:t.right,closeLeft:c.left,closeRight:c.right,tabRight:r.right,truncated:title.scrollWidth>title.clientWidth,tooltip:node.querySelector('.tab-select')!.getAttribute('title')}})
  expect(geometry.width).toBeLessThanOrEqual(260)
  expect(geometry.titleRight).toBeLessThanOrEqual(geometry.closeLeft)
  expect(geometry.closeRight).toBeLessThanOrEqual(geometry.tabRight+1)
  expect(geometry.truncated).toBe(true)
  expect(geometry.tooltip).toBe(longTitle)
 }
 await page.screenshot({path:info.outputPath('long-tab-mobile.png')})
})
