import { expect, test, type Page } from "@playwright/test"
import { appendFileSync } from "node:fs"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../utils/mock-server"
import { installSseTransport } from "../../utils/sse-transport"
import { layoutAdapter } from "../utils/layout-adapter"
const directory='/moss/performance', source='ses_moss_perf_source', target='ses_moss_perf_target'
const origin=process.env.PLAYWRIGHT_BASE_URL||'http://127.0.0.1:3001'
const href=(id:string)=>`/server/${base64Encode(origin)}/session/${id}`
const history=Number(process.env.MOSS_BENCH_HISTORY||60)
const make=(sessionID:string)=>Array.from({length:history},(_,n)=>{
 const id=`${sessionID}_${String(n).padStart(4,'0')}`, created=1700000000000+n*2
 return [
  {info:{id:id+'_u',sessionID,role:'user',time:{created},agent:'build',model:{providerID:'opencode',modelID:'test'}},parts:[{id:id+'_up',sessionID,messageID:id+'_u',type:'text',text:`Question ${n}`} ]},
  {info:{id:id+'_a',sessionID,role:'assistant',parentID:id+'_u',time:{created:created+1,completed:created+2},agent:'build',mode:'build',modelID:'test',providerID:'opencode',path:{cwd:directory,root:directory},cost:0,tokens:{input:0,output:0,reasoning:0,cache:{read:0,write:0}}},parts:[{id:id+'_ap',sessionID,messageID:id+'_a',type:'text',text:`Answer ${n}: a short response with useful details.`}]}
 ]
}).flat()
type Envelope={directory:string;payload:{type:string;properties:Record<string,unknown>}}
async function setup(page:Page){
 await mockOpenCodeServer(page,{directory,project:{id:'proj_moss_perf',worktree:directory,name:'Moss Performance',vcs:'git',time:{created:1,updated:1},sandboxes:[]},provider:{all:[{id:'opencode',name:'OpenCode',models:{test:{id:'test',name:'Test',limit:{context:200000}}}}],connected:['opencode'],default:{providerID:'opencode',modelID:'test'}},sessions:[source,target].map((id,n)=>({id,projectID:'proj_moss_perf',directory,title:n?'Benchmark target':'Benchmark source',version:'dev',time:{created:1,updated:1}})),pageMessages:id=>({items:make(id)})})
 await page.addInitScript(({directory,origin,source,target,dirBase64})=>{
  localStorage.setItem('settings.v3',JSON.stringify({general:{newLayoutDesigns:true,mossDesign:true,showReasoningSummaries:true}}))
  localStorage.setItem('opencode.global.dat:server',JSON.stringify({projects:{local:[{worktree:directory,expanded:true}]},lastProject:{local:directory}}))
  localStorage.setItem('opencode.window.browser.dat:tabs',JSON.stringify([source,target].map(sessionId=>({type:'session',server:origin,dirBase64,sessionId}))))
 },{directory,origin,source,target,dirBase64:base64Encode(directory)})
 const transport=await installSseTransport<Envelope>(page,{server:origin})
 await page.goto(href(source)); const ui=layoutAdapter(page,'moss')
 await ui.ready('Benchmark source',`${source}_${String(history-1).padStart(4,'0')}_a`)
 await ui.settled();await transport.waitForConnection()
 return {ui,transport}
}
function report(name:string,metrics:Record<string,unknown>){
 const row={name,layout:'moss',historyTurns:history,build:process.env.MOSS_BENCH_BUILD,metrics}
 console.log('MOSS_BENCHMARK '+JSON.stringify(row));if(process.env.MOSS_BENCH_REPORT)appendFileSync(process.env.MOSS_BENCH_REPORT,JSON.stringify(row)+'\n')
}
test('Moss cold and hot navigation',async({page})=>{
 const {ui}=await setup(page); const samples=[]

 for(let n=0;n<6;n++){
  const id=n%2?source:target,title=n%2?'Benchmark source':'Benchmark target',start=performance.now()
  await ui.tab(title,href(id));await ui.ready(title,`${id}_${String(history-1).padStart(4,'0')}_a`,make(id===source?target:source).map(row=>row.info.id));await ui.settled()
  samples.push({kind:n===0?'cold':'hot',endToEndMs:performance.now()-start})
 }
 report('navigation',{samples})
})
for(const count of [160,1600])test(`Moss streaming ${count} deltas`,async({page})=>{
 test.setTimeout(120000)
 const {ui,transport}=await setup(page),messageID=`${source}_${String(history-1).padStart(4,'0')}_a`,partID=messageID+'p'
 const content=ui.part(partID).locator('[data-component="markdown"]').first()
 const before=await content.innerText()
 await page.evaluate(()=>{const p={frames:[] as number[],previous:undefined as number|undefined,running:true};Object.assign(window,{mossPerf:p});const tick=(now:number)=>{if(p.previous!==undefined)p.frames.push(now-p.previous);p.previous=now;if(p.running)requestAnimationFrame(tick)};requestAnimationFrame(tick)})
 const start=performance.now()
 for(let n=0;n<count;n+=8)await transport.burst(Array.from({length:Math.min(8,count-n)},()=>({directory,payload:{type:'message.part.delta',properties:{sessionID:source,messageID,partID,field:'text',delta:' x'}}})))
 await expect(content).toHaveText(before+' x'.repeat(count),{timeout:90000})
 const bottomGapPx=await ui.viewport.evaluate(root=>root.scrollHeight-root.clientHeight-root.scrollTop)
 const frames=await page.evaluate(()=>{const p=(window as unknown as {mossPerf:{frames:number[];running:boolean}}).mossPerf;p.running=false;return p.frames})
 report('streaming',{deltas:count,batch:8,bottomGapPx,endToEndMs:performance.now()-start,frames,virtualization:null})
})
