import {test,expect} from "bun:test"
import {createActivityPowerGuard} from "./activity-power"
test("active tasks retain power protection across other providers closing and release at idle",()=>{
 const started:string[]=[],stopped:number[]=[]
 const guard=createActivityPowerGuard({start:type=>{started.push(type);return 7},stop:id=>{stopped.push(id)}},0)
 guard.set('1:a',true);guard.set('1:a',true);guard.set('1:b',true);guard.set('2:c',true)
 expect(started).toEqual(['prevent-app-suspension'])
 guard.set('1:a',false);guard.releaseRenderer('1:')
 expect(stopped).toEqual([])
 guard.set('2:c',false)
 expect(stopped).toEqual([7])
 guard.set('1:d',true);guard.clear()
 expect(started).toHaveLength(2);expect(stopped).toEqual([7,7])
})
test("release is debounced so brief idle blips keep the blocker",async()=>{
 const started:string[]=[],stopped:number[]=[]
 const guard=createActivityPowerGuard({start:type=>{started.push(type);return 3},stop:id=>{stopped.push(id)}},20)
 guard.set('1:a',true)
 expect(started).toEqual(['prevent-app-suspension'])
 guard.set('1:a',false)
 expect(stopped).toEqual([])
 guard.set('1:a',true)
 await new Promise(r=>setTimeout(r,30))
 expect(stopped).toEqual([])
 guard.set('1:a',false)
 await new Promise(r=>setTimeout(r,30))
 expect(stopped).toEqual([3])
})
