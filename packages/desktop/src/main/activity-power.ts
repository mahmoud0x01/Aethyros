type Blocker = { start: (type:"prevent-app-suspension") => number; stop:(id:number)=>void }

// Each renderer/provider owns a lease. Losing focus never releases it; only
// confirmed idle state or destruction of its owning renderer does.
// Release is debounced so brief status blips (SSE reconnect, reconcile gaps)
// cannot drop the blocker and let App Nap suspend mid-generation.
const RELEASE_DELAY_MS = 30_000

export function createActivityPowerGuard(blocker:Blocker,releaseDelayMs=RELEASE_DELAY_MS) {
 const owners=new Set<string>()
 let id:number|undefined
 let releaseTimer:ReturnType<typeof setTimeout>|undefined
 const update=()=>{
  if(owners.size) {
   if(releaseTimer){clearTimeout(releaseTimer);releaseTimer=undefined}
   if(id===undefined)id=blocker.start("prevent-app-suspension")
   return
  }
  if(id===undefined)return
  if(releaseTimer)return
  if(releaseDelayMs<=0){blocker.stop(id);id=undefined;return}
  releaseTimer=setTimeout(()=>{
   releaseTimer=undefined
   if(!owners.size&&id!==undefined){blocker.stop(id);id=undefined}
  },releaseDelayMs)
 }
 return {
  set(owner:string,active:boolean){if(active)owners.add(owner);if(!active)owners.delete(owner);update()},
  releaseRenderer(prefix:string){for(const owner of owners)if(owner.startsWith(prefix))owners.delete(owner);update()},
  clear(){if(releaseTimer){clearTimeout(releaseTimer);releaseTimer=undefined};owners.clear();if(id!==undefined){blocker.stop(id);id=undefined}},
 }
}
