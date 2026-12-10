import { expect, test } from "bun:test"
import type { OpencodeClient, PermissionRequest, QuestionRequest } from "@opencode-ai/sdk/v2/client"
import { createServerSession } from "./server-session"
const create=()=>createServerSession({session:{get:async()=>({data:undefined})}} as unknown as OpencodeClient)
const permission=(id:string):PermissionRequest=>({id,sessionID:'s',permission:'bash',patterns:['*'],always:[],metadata:{}})
const question=(id:string):QuestionRequest=>({id,sessionID:'s',questions:[{header:'Choice',question:'Choose',options:[]}]})

test('a directory status snapshot cannot idle a run in another directory or an unresolved session',()=>{
 const s=create()
 for(const [id,directory] of [['a','/project-a'],['b','/project-b']]) {
  s.remember({id,directory,projectID:'project',title:id,slug:id,version:'1',time:{created:1,updated:1}})
  s.set('session_status',id,{type:'busy'})
 }
 s.set('session_status','unknown',{type:'busy'})
 s.reconcileActive({},s.checkpoint(),'/project-a')
 expect(s.data.session_status.a.type).toBe('idle')
 expect(s.data.session_status.b.type).toBe('busy')
 expect(s.data.session_status.unknown.type).toBe('busy')
})

test('active snapshot repairs stale busy status but cannot overwrite a newer event',()=>{
 const s=create();s.set('session_status','old',{type:'busy'});const checkpoint=s.checkpoint()
 s.apply({type:'session.status',properties:{sessionID:'new',status:{type:'busy'}}})
 s.reconcileActive({},checkpoint)
 expect(s.data.session_status.old.type).toBe('idle');expect(s.data.session_status.new.type).toBe('busy')
})
test('delayed permission snapshot cannot resurrect a replied request or remove a new request',()=>{
 const s=create();s.set('permission','s',[permission('one')]);const checkpoint=s.checkpoint()
 s.apply({type:'permission.replied',properties:{sessionID:'s',requestID:'one'}})
 s.apply({type:'permission.asked',properties:permission('two')})
 s.reconcileRequests('permission','/project',[permission('one')],checkpoint)
 expect(s.data.permission.s.map(x=>x.id)).toEqual(['two'])
})
test('question events win over delayed snapshots independently of permission events',()=>{
 const s=create();s.set('question','s',[question('one')]);const checkpoint=s.checkpoint()
 s.apply({type:'question.rejected',properties:{sessionID:'s',requestID:'one'}})
 s.apply({type:'question.asked',properties:question('two')})
 s.reconcileRequests('question','/project',[question('one')],checkpoint)
 expect(s.data.question.s.map(x=>x.id)).toEqual(['two'])
 s.reconcileRequests('permission','/project',[permission('one')],checkpoint)
 expect(s.data.permission.s.map(x=>x.id)).toEqual(['one'])
})

test('replayed and older execution events cannot resurrect a finished run',()=>{
 const s=create()
 const event=(id:string,type:string,created:number)=>({id,type,created,data:{sessionID:'s'}} as Parameters<typeof s.applyV2>[0])
 s.applyV2(event('start','session.execution.started',10))
 s.applyV2(event('end','session.execution.interrupted',20))
 s.applyV2(event('start','session.execution.started',10))
 s.applyV2(event('old','session.execution.started',5))
 expect(s.data.session_status.s.type).toBe('idle')
 expect(s.data.session_execution.s).toEqual({status:'interrupted',at:20})
})

test('V1 authoritative snapshots retain retry details and idle stale sessions',()=>{
 const s=create();s.set('session_status','old',{type:'busy'})
 const retry={type:'retry' as const,attempt:3,message:'rate limited',next:5000}
 s.reconcileActive({current:retry},s.checkpoint())
 expect(s.data.session_status.old.type).toBe('idle');expect(s.data.session_status.current).toEqual(retry)
})

test('turn diffs update the canonical session store and empty is authoritative',()=>{
 const s=create()
 s.apply({type:'session.diff',properties:{sessionID:'s',diff:[{file:'old.ts',patch:'+old',additions:1,deletions:0}]}})
 expect(s.data.session_diff.s).toHaveLength(1)
 s.apply({type:'session.diff',properties:{sessionID:'s',diff:[]}})
 expect(s.data.session_diff.s).toEqual([])
})
