import {createEffect,Show} from "solid-js"
import {createStore} from "solid-js/store"
import {useServerSync} from "@/context/server-sync"
import {useServerSDK} from "@/context/server-sdk"
import {useLanguage} from "@/context/language"
import {MossIcon} from "../icon"

export function ProviderIdentityControl(props:{sessionID:string}) {
 const sync=useServerSync(),sdk=useServerSDK(),language=useLanguage()
 const [state,setState]=createStore({owner:"",pending:false,error:"",ready:false})
 const owner=()=>`${sdk().scope}:${props.sessionID}`
 createEffect(()=>{const key=owner();if(key!==state.owner)setState({owner:key,pending:false,error:"",ready:false})})
 const busy=()=>Object.entries(sync().session.data.session_status).some(([id,status])=>{
  if(status.type==="idle")return false
  const seen=new Set<string>()
  for(let current:string|undefined=id;current&&!seen.has(current);current=sync().session.data.info[current]?.parentID){if(current===props.sessionID)return true;seen.add(current)}
  return false
 })
 const rotate=async()=>{
  if(state.pending||busy())return
  const key=owner(),sessionID=props.sessionID,server=sdk(),store=sync().session
  setState({pending:true,error:"",ready:false})
  try{
   if(await server.protocol!=="v1")throw new Error(language.t("moss.identity.unavailable"))
   const current=await server.client.session.get({sessionID})
   if(!current.data)throw new Error(language.t("moss.identity.failed"))
   if(owner()!==key||busy())return
   const metadata=current.data.metadata??{}
   const boundary=(store.data.message[sessionID]??[]).findLast(message=>message.role==="user")?.id??""
   const previous=metadata["moss.providerIdentity.after"]===boundary?metadata["moss.providerIdentity.previous"]:metadata["moss.providerIdentity"]
   const result=await server.client.session.update({sessionID,metadata:{...metadata,"moss.providerIdentity":crypto.randomUUID(),"moss.providerIdentity.after":boundary,"moss.providerIdentity.previous":typeof previous==="string"?previous:""}})
   if(!result.data)throw new Error(language.t("moss.identity.failed"))
   store.remember(result.data)
   if(owner()===key)setState("ready",true)
  }catch(error){if(owner()===key)setState("error",error instanceof Error?error.message:String(error))}
  finally{if(owner()===key)setState("pending",false)}
 }
 return <div class="moss-identity">
  <button type="button" class="chip" disabled={state.pending||busy()} onClick={()=>void rotate()} title={language.t(busy()?"moss.identity.idleOnly":"moss.identity.description")}><MossIcon name="replay" />{language.t(state.pending?"common.loading":"moss.identity.refresh")}</button>
  <p class="mut">{language.t(state.ready?"moss.identity.ready":"moss.identity.description")}</p>
  <Show when={state.error}><p role="alert">{state.error}</p></Show>
 </div>
}
