import { createEffect, For, on, onCleanup, Show } from "solid-js"
import { createStore, unwrap } from "solid-js/store"
import type { Prompt } from "@/context/prompt"
import { isPromptEqual, usePrompt } from "@/context/prompt"
import { useSDK } from "@/context/sdk"
import { useServerSDK } from "@/context/server-sdk"
import { useSync } from "@/context/sync"
import { useLanguage } from "@/context/language"
import { Persist, persisted } from "@/utils/persist"
import type { PromptInputV2ComposerController } from "@/components/prompt-input-v2"
import type { PromptInputControls } from "@/components/prompt-input"
import { plain, PromptRewriteError, rewriteDraft } from "./prompt-rewrite"
import { MossIcon } from "../icon"
import { ActionOrb } from "../orb"

type Draft = { id:string; original:string; prompt:Prompt; proposed:string; edited:string; stage:"pending"|"review"|"failed"; error:string; agent:string; providerID:string; modelID:string; fallback?:boolean }
type Candidate = { id:string; sessionID:string; directory:string; original:string; proposed:string; approved:string; text:string; scope:"session"|"project"; status:"pending"|"kept"|"dismissed"; created:number; generating:boolean }

export function createPromptEnhancement(controls:()=>PromptInputControls, sessionID:()=>string|undefined) {
  const prompt=usePrompt(), sdk=useSDK(), server=useServerSDK(), sync=useSync(), language=useLanguage()
  const [store,setStore,,ready]=persisted(Persist.serverWorkspace(server().scope,sdk().directory,"moss.enhancement.v1"),createStore<{
    enabled:Record<string,boolean>; drafts:Record<string,Draft|undefined>; candidates:Candidate[]
  }>({enabled:{},drafts:{},candidates:[]}))
  const [view,setView]=createStore({inbox:false,original:false,changes:false})
  const key=()=>`${server().scope}:${sdk().directory}:${sessionID()??""}`
  const draft=()=>sessionID()?store.drafts[sessionID()!]:undefined
  const enabled=()=>!!sessionID()&&!!store.enabled[sessionID()!]
  let abort:AbortController|undefined
  let bypass=false
  let metadata:{text:string;value:Record<string,unknown>}|undefined
  let recent:{text:string;at:number}|undefined
  // Runs once when local state is rehydrated: a previous page lifetime may have
  // ended before the preference call returned; its result is lost, so stop
  // showing the in-flight placeholder.
  createEffect(on(ready, () => setStore("candidates", item => item.generating === true, "generating", false), { defer: true }))
  createEffect(()=>{
    if(!ready())return
    const id=sessionID(), current=id?store.drafts[id]:undefined
    if(id&&current?.stage==="pending"&&!abort)setStore("drafts",id,{...current,stage:"failed",error:language.t("moss.enhance.interrupted")})
  })
  createEffect(()=>{
    key(); abort?.abort();abort=undefined;bypass=false;metadata=undefined;setView({original:false,changes:false,inbox:false})
  })
  onCleanup(()=>abort?.abort())
  // The gateway answers secondary calls in raw provider copy (usage limits,
  // transport hiccups); map the known recurring classes to local friendly
  // wording instead of showing their internals in the review card.
  const fail=(error:unknown)=>{
    if(error instanceof PromptRewriteError)return language.t(error.key)
    const message=error instanceof Error?error.message:String(error)
    if(/usage limit|free usage|quota|rate limit|exceeded/i.test(message))return language.t("moss.enhance.limitReached")
    if(/transport/i.test(message))return language.t("moss.enhance.transportFailed")
    return message||language.t("moss.enhance.failed")
  }
  const cancel=()=>{abort?.abort();abort=undefined;if(sessionID())setStore("drafts",sessionID()!,undefined)}
  createEffect(()=>{
    if(!draft())return
    const escape=(event:KeyboardEvent)=>{if(event.key!=="Escape")return;event.preventDefault();event.stopImmediatePropagation();cancel()}
    window.addEventListener("keydown",escape,true)
    onCleanup(()=>window.removeEventListener("keydown",escape,true))
  })
  const run=async(current:Draft)=>{
    const id=sessionID()!, owner=key(), client=server().createClient({directory:sdk().directory,throwOnError:true})
    abort?.abort();const request=new AbortController();abort=request
    setStore("drafts",id,{...current,stage:"pending",error:""})
    try{
      if(await server().protocol!=="v1")throw new Error(language.t("moss.enhance.unavailable"))
      const result=await client.session.enhance({sessionID:id,text:current.original,agent:current.agent,providerID:current.providerID,modelID:current.modelID,
        literals:current.prompt.flatMap(part=>part.type==="file"||part.type==="agent"?[part.content]:[])},{signal:request.signal,throwOnError:true})
      if(request.signal.aborted||key()!==owner||store.drafts[id]?.id!==current.id)return
      const text=result.data?.text
      if(!text?.trim())throw new Error(language.t("moss.enhance.failed"))
      rewriteDraft(current.prompt,text)
      setStore("drafts",id,{...current,stage:"review",proposed:text,edited:text,error:""})
    }catch(error){
      if(key()===owner&&store.drafts[id]?.id===current.id&&!request.signal.aborted)setStore("drafts",id,{...current,stage:"failed",error:fail(error)})
    }finally{if(abort===request)abort=undefined}
  }
  const intercept=(controller:PromptInputV2ComposerController)=>{
    if(bypass){bypass=false;return true}
    metadata=undefined
    if(draft())return false
    const id=sessionID(), original=plain(prompt.current())
    // Swallow a duplicate submit fired right after an approved send while the
    // composer has re-enabled but the message has not been admitted yet.
    if(recent&&Date.now()-recent.at<800&&recent.text===original)return false
    if(!enabled()||!id||controller.state.mode==="shell"||original.trimStart().startsWith("/")||!original.trim()||sync().session.get(id)?.revert)return true
    const model=controls().model.selection.current()
    if(!model)return true
    const next:Draft={id:crypto.randomUUID(),original,prompt:structuredClone(unwrap(prompt.current())),proposed:"",edited:"",stage:"pending",error:"",agent:controls().agents.current,providerID:model.provider.id,modelID:model.id}
    void run(next);return false
  }
  const send=(controller:PromptInputV2ComposerController,original=false)=>{
    const current=draft(),id=sessionID()
    if(!current||!id||current.stage==="pending"&&!original)return
    if(!isPromptEqual(prompt.current(),current.prompt)){setStore("drafts",id,"error",language.t("moss.enhance.draftChanged"));return}
    const text=original?current.original:current.edited
    if(!text.trim())return
    let next:Prompt
    try{next=rewriteDraft(current.prompt,text)}catch(error){setStore("drafts",id,"error",fail(error));return}
    if(!original)metadata={text,value:{"moss.enhancement":{original:current.original,proposed:current.proposed,providerID:current.providerID,modelID:current.modelID}}}
    recent={text,at:Date.now()}
    if(!original && current.edited.trim()!==current.proposed.trim()) {
      const candidate:Candidate={id:crypto.randomUUID(),sessionID:id,directory:sdk().directory,original:current.original,proposed:current.proposed,approved:text,text:"",scope:"session",status:"pending",created:Date.now(),generating:true}
      setStore("candidates",items=>[candidate,...items])
      const client=server().createClient({directory:sdk().directory,throwOnError:true})
      // A correction is retained immediately; interpretation is optional and
      // never delays sending or turns it into an active/global instruction.
      void client.session.enhance({sessionID:id,text:current.original,agent:current.agent,providerID:current.providerID,modelID:current.modelID,
        feedback:{proposed:current.proposed,approved:text}},{throwOnError:true}).then(result=>{
          setStore("candidates",item=>item.id===candidate.id&&item.generating&&item.text==="",{text:result.data?.text??"",generating:false})
          setStore("candidates",item=>item.id===candidate.id,"generating",false)
        },()=>setStore("candidates",item=>item.id===candidate.id,"generating",false))
    }
    abort?.abort();abort=undefined;setStore("drafts",id,undefined)
    prompt.set(next,text.length);bypass=true;controller.submit()
  }
  return {store,setStore,view,setView,draft,enabled,cancel,intercept,send,
    retry:()=>{const current=draft();if(current)void run(current)},
    toggle:()=>{const id=sessionID();if(id)setStore("enabled",id,!enabled())},
    textMetadata:()=>metadata?.text===plain(prompt.current())?metadata.value:undefined,
  }
}

export function EnhancementToggle(props:{enhancement:ReturnType<typeof createPromptEnhancement>}) {
  const language=useLanguage(), e=props.enhancement
  return <><button type="button" class="chip moss-enhance-toggle" aria-pressed={e.enabled()} disabled={!!e.draft()} title={language.t("moss.enhance.description")} onClick={e.toggle}><MossIcon name="spark" />{language.t("moss.enhance.toggle")}</button>
    <Show when={e.store.candidates.some(item=>item.status!=="dismissed")}><button type="button" class="chip" aria-expanded={e.view.inbox} onClick={()=>e.setView("inbox",!e.view.inbox)}>{language.t("moss.enhance.candidates")}</button></Show></>
}

export function EnhancementReview(props:{enhancement:ReturnType<typeof createPromptEnhancement>;controller:PromptInputV2ComposerController}) {
  const language=useLanguage(),e=props.enhancement
  return <>
    <Show when={e.draft()}>{draft=><section class="moss-enhancement" aria-label={language.t("moss.enhance.review")}>
      <header><Show when={draft().stage==="pending"} fallback={<MossIcon name="spark" />}><ActionOrb state="shaping" label={language.t("moss.enhance.enhancing")} /></Show><strong>{language.t(draft().stage==="pending"?"moss.enhance.enhancing":"moss.enhance.review")}</strong><button type="button" class="icon-btn" aria-label={language.t("common.cancel")} onClick={e.cancel}><MossIcon name="x" /></button></header>
      <Show when={draft().stage==="pending"}><p class="mut" role="status">{language.t("moss.enhance.pending")}</p></Show>
      <Show when={draft().stage==="review"}><textarea aria-label={language.t("moss.enhance.preview")} value={draft().edited} onInput={event=>{const id=props.controller.sessionID;if(id)e.setStore("drafts",id,"edited",event.currentTarget.value)}} />
        <button type="button" class="moss-enhance-disclosure" aria-expanded={e.view.original} onClick={()=>e.setView("original",!e.view.original)}>{language.t("moss.enhance.showOriginal")}</button>
        <Show when={e.view.original}><pre class="moss-enhance-original">{draft().original}</pre></Show>
      </Show>
      <Show when={draft().error}><p role="alert" class="danger">{draft().error}</p></Show>
      <footer><Show when={draft().stage==="review"}><button type="button" class="btn primary" disabled={!draft().edited.trim()} onClick={()=>e.send(props.controller)}>{language.t("moss.enhance.approve")}</button></Show><Show when={draft().stage==="failed"}><button type="button" class="chip" onClick={e.retry}>{language.t("moss.enhance.retry")}</button></Show><button type="button" class="chip" onClick={()=>e.send(props.controller,true)}>{language.t("moss.enhance.useOriginal")}</button><button type="button" class="chip" onClick={e.cancel}>{language.t("common.cancel")}</button></footer>
    </section>}</Show>
    <Show when={e.view.inbox}><section class="moss-enhancement moss-preference-inbox" aria-label={language.t("moss.enhance.candidates")}><header><MossIcon name="brain" /><strong>{language.t("moss.enhance.candidates")}</strong></header><p class="mut">{language.t("moss.enhance.candidateNotice")}</p>
      <For each={e.store.candidates.filter(item=>item.status!=="dismissed")}>{candidate=><article><p class="mut">{candidate.directory} · {candidate.sessionID}</p><textarea aria-label={language.t("moss.enhance.candidateText")} value={candidate.text} placeholder={language.t(candidate.generating?"moss.enhance.enhancing":"moss.enhance.noInference")} onInput={event=>e.setStore("candidates",item=>item.id===candidate.id,"text",event.currentTarget.value)} /><details><summary>{language.t("moss.enhance.correction")}</summary><pre>{candidate.proposed}</pre><pre>{candidate.approved}</pre></details><footer><select aria-label={language.t("moss.enhance.scope")} value={candidate.scope} onChange={event=>e.setStore("candidates",item=>item.id===candidate.id,"scope",event.currentTarget.value as "session"|"project")}><option value="session">{language.t("moss.enhance.thisChat")}</option><option value="project">{language.t("moss.enhance.thisProject")}</option></select><button type="button" class="chip" onClick={()=>e.setStore("candidates",item=>item.id===candidate.id,"status","kept")}>{language.t(candidate.status==="kept"?"moss.enhance.kept":"moss.enhance.keep")}</button><button type="button" class="chip" onClick={()=>e.setStore("candidates",item=>item.id===candidate.id,"status","dismissed")}>{language.t("moss.enhance.dismiss")}</button></footer></article>}</For>
    </section></Show>
  </>
}
