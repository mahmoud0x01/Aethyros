import {test,expect} from "bun:test"
import {loadLegacyActiveStatuses} from "./server-sync"

test("a failed status read cannot become an empty snapshot that stops the UI",async()=>{
 const status=async()=>({data:undefined,error:{message:"temporary network failure"}})
 await expect(loadLegacyActiveStatuses({status} as Parameters<typeof loadLegacyActiveStatuses>[0])).rejects.toThrow("snapshot unavailable")
})
test("a successful empty active snapshot remains authoritative",async()=>{
 const status=async()=>({data:{}})
 expect(await loadLegacyActiveStatuses({status} as Parameters<typeof loadLegacyActiveStatuses>[0])).toEqual({})
})
test("legacy status requests carry their directory explicitly",async()=>{
 let requested:unknown
 const status=async(input:unknown)=>{requested=input;return {data:{}}}
 await loadLegacyActiveStatuses({status} as Parameters<typeof loadLegacyActiveStatuses>[0],'/project-b')
 expect(requested).toEqual({directory:'/project-b'})
})
