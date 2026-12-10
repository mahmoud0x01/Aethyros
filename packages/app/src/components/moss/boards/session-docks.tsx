// wave-2 owner: session-board — dockstack (#dockstk) cards: permission, open
// questions, todos and queued follow-up messages. All data comes from real
// sources: createSessionComposerController (permission/question/todo stores)
// and the follow-up queue owned by session-board.tsx. "review"/"context" panel
// switching stays in the header; this file only renders dock cards.
//
// Anti-fake omissions:
//   - no file diff summary pills: the dock vocabulary has no real diff card and
//     the server-session FileDiffInfo store is exercised by the review panel,
//     not here
//   - no usage meter inside docks: the only real limit source is the header
//     chip (getSessionContext), no dock-level meter is inventable
//   - question choices and custom answers come from the active request payload
//   - localhost web build ignores lsp/project info, so no lsp/project cards are
//     rendered

import { createEffect, For, Show } from "solid-js"
import { createStore, reconcile } from "solid-js/store"
import { useParams } from "@solidjs/router"
import type { PermissionRequest } from "@opencode-ai/sdk/v2"
import { useLanguage } from "@/context/language"
import { useSDK } from "@/context/sdk"
import { useServerSDK } from "@/context/server-sdk"
import { useServerSync } from "@/context/server-sync"
import { useSync } from "@/context/sync"
import { questionAnswers } from "./question-answers"
import { showToast } from "@/utils/toast"
import { createSessionComposerController, type SessionComposerController } from "@/pages/session/composer/session-composer-state"
import { ActionOrb } from "../orb"
import { MossIcon } from "../icon"
import { type FollowupQueueApi } from "./session-board"

export function SessionDocks(props: { composer?: SessionComposerController; followup: FollowupQueueApi }) {
  const composer = props.composer ?? createSessionComposerController()
  return (
    <>
      <PermissionDock composer={composer} />
      <FollowupDock followup={props.followup} />
      <TodoDock composer={composer} />
    </>
  )
}

function PermissionDock(props: { composer: SessionComposerController }) {
  const request = () => props.composer.permissionRequest()
  return (
    <Show when={request()}>
      {(request) => <PermissionCard request={request()} responding={props.composer.permissionResponding()} decide={props.composer.decide} />}
    </Show>
  )
}

function PermissionCard(props: {
  request: PermissionRequest
  responding: boolean
  decide: (response: "once" | "always" | "reject") => void
}) {
  const language = useLanguage()
  return (
    <div class="dock moss-permission">
      <ActionOrb state="listening" label={language.t("notification.permission.title")} />
      <strong>{language.t("notification.permission.title")}</strong>
      <div class="patterns">
        <For each={props.request.patterns}>{(pattern) => <span class="pill">{pattern}</span>}</For>
      </div>
      <div class="acts">
        <button class="chip" disabled={props.responding} onClick={() => props.decide("once")}>
          {language.t("ui.permission.allowOnce")}
        </button>
        <button class="chip" disabled={props.responding} onClick={() => props.decide("always")}>
          {language.t("ui.permission.allowAlways")}
        </button>
        <button class="chip" disabled={props.responding} onClick={() => props.decide("reject")}>
          {language.t("ui.permission.deny")}
        </button>
      </div>
    </div>
  )
}

export function QuestionDock(props: { composer: SessionComposerController }) {
  const language=useLanguage(), sdk=useSDK(), serverSDK=useServerSDK(), sync=useServerSync()
  const request=()=>props.composer.questionRequest()
  const owner=()=>{const current=request();return current?`${serverSDK().scope}:${sdk().directory}:${current.sessionID}:${current.id}`:""}
  const [state,setState]=createStore<{owner:string;picks:Record<number,string[]>;custom:Record<number,string>;pending:boolean;active:number;error?:string}>({owner:"",picks:{},custom:{},pending:false,active:0})
  createEffect(()=>{
    const next=owner()
    if(next===state.owner)return
    setState("owner",next);setState("picks",reconcile({}));setState("custom",reconcile({}));setState("pending",false);setState("active",0);setState("error",undefined)
  })
  const questions=()=>request()?.questions??[]
  const answers=()=>questionAnswers(questions(),state.picks,state.custom)
  const answered=()=>answers().filter(value=>value.length>0).length
  const complete=()=>questions().length>0&&answered()===questions().length
  const choose=(index:number,label:string,multiple?:boolean)=>{
    if(state.pending)return
    const current=state.picks[index]??[]
    setState("picks",index,multiple?(current.includes(label)?current.filter(value=>value!==label):[...current,label]):[label])
    if(!multiple)setState("custom",index,"")
  }
  const respond=async(reject=false)=>{
    const current=request(), key=owner()
    if(!current||state.pending||(!reject&&!complete()))return
    const client=sdk().api.question, store=sync().session, captured=answers()
    setState("pending",true);setState("error",undefined)
    try{
      if(reject)await client.reject({sessionID:current.sessionID,requestID:current.id})
      if(!reject)await client.reply({sessionID:current.sessionID,requestID:current.id,answers:captured})
      if(owner()!==key)return
      store.apply({type:reject?"question.rejected":"question.replied",properties:{sessionID:current.sessionID,requestID:current.id,answers:captured}})
    }catch(error){
      if(owner()===key)setState("error",error instanceof Error?error.message:String(error))
    }finally{if(owner()===key)setState("pending",false)}
  }
  return <Show when={request()}>
    <section class="docksoft moss-question" aria-busy={state.pending} aria-label={language.t("moss.question.title")}>
      <header class="question-heading"><span class="question-emblem"><MossIcon name="brain" /></span><strong>{language.t("moss.question.title")}</strong><span class="question-progress" role="status">{language.t("moss.question.answered",{done:answered(),total:questions().length})}</span></header>
      <Show when={questions().length>1}><nav class="question-tabs" aria-label={language.t("moss.question.navigation")}>
        <For each={questions()}>{(question,index)=><button type="button" disabled={state.pending} classList={{"question-tab":true,selected:state.active===index(),answered:answers()[index()]?.length>0}} aria-current={state.active===index()?"step":undefined} aria-controls={`question-${request()!.id}-${index()}`} onClick={()=>setState("active",index())}>
          <span class="question-index"><Show when={answers()[index()]?.length>0} fallback={index()+1}><MossIcon name="check" /></Show></span><span>{question.header}</span>
        </button>}</For>
      </nav></Show>
      <For each={questions()}>{(question,index)=><fieldset id={`question-${request()!.id}-${index()}`} disabled={state.pending} hidden={state.active!==index()}>
        <legend>{question.header}</legend>
        <p>{question.question}</p>
        <span class="question-selection-hint">{language.t(question.multiple?"moss.question.chooseMany":"moss.question.chooseOne")}</span>
        <div class="question-options"><For each={question.options}>{option=><label classList={{"question-choice":true,selected:(state.picks[index()]??[]).includes(option.label)}}>
          <input type={question.multiple?"checkbox":"radio"} name={`question-choice-${request()!.id}-${index()}`} checked={(state.picks[index()]??[]).includes(option.label)} onChange={()=>choose(index(),option.label,question.multiple)} />
          <span><span class="question-choice-label">{option.label}</span><Show when={option.description}><small>{option.description}</small></Show></span>
        </label>}</For></div>
        <Show when={question.custom!==false}><textarea class="question-custom" rows={2} aria-label={question.question} placeholder={language.t("ui.question.custom.placeholder")} value={state.custom[index()]??""} onInput={event=>{
          setState("custom",index(),event.currentTarget.value)
          if(!question.multiple)setState("picks",index(),[])
        }}/></Show>
      </fieldset>}</For>
      <Show when={state.error}><p role="alert">{state.error}</p></Show>
      <footer class="question-actions">
        <button type="button" class="chip" disabled={state.pending} onClick={()=>void respond(true)}>{language.t("ui.common.dismiss")}</button>
        <span class="sp" />
        <Show when={state.active>0}><button type="button" class="chip" disabled={state.pending} onClick={()=>setState("active",state.active-1)}>{language.t("moss.question.back")}</button></Show>
        <Show when={state.active<questions().length-1} fallback={<button type="button" class="chip question-submit" disabled={state.pending||!complete()} onClick={()=>void respond()}>{language.t(state.pending?"common.loading":"ui.common.submit")}</button>}>
          <button type="button" class="chip question-submit" disabled={state.pending||!answers()[state.active]?.length} onClick={()=>setState("active",state.active+1)}>{language.t("ui.common.next")}</button>
        </Show>
      </footer>
    </section>
  </Show>
}

function TodoDock(props: { composer: SessionComposerController }) {
  const language = useLanguage()
  const params = useParams()
  const sdk = useSDK()
  const server = useServerSDK()
  const sync = useSync()
  const [state, setState] = createStore({ expanded: false })
  createEffect(() => {
    server().scope
    sdk().directory
    params.id
    setState("expanded", false)
  })
  const todos = () => props.composer.todos()
  const done = () => todos().filter((todo) => todo.status === "completed").length
  const cancelled = () => todos().filter((todo) => todo.status === "cancelled").length
  const total = () => todos().length
  const current = () => todos().find((todo) => todo.status === "in_progress") ?? todos().find((todo) => todo.status === "pending")
  const next = () => {
    const index = todos().indexOf(current()!)
    return todos().slice(index + 1).find((todo) => todo.status === "pending" || todo.status === "in_progress")
  }
  const running = () => sync().data.session_working(params.id ?? "") && !props.composer.blocked()
  const status = (value: string) => {
    if (value === "completed") return language.t("moss.todo.completed")
    if (value === "cancelled") return language.t("moss.todo.cancelled")
    if (value === "pending") return language.t("moss.todo.pending")
    if (value === "in_progress") return language.t("moss.todo.inProgress")
    return value
  }
  return (
    <Show when={props.composer.dock() && total() > 0}>
      <section class="moss-plan" aria-label={language.t("moss.todo.plan")}>
        <header class="moss-plan-head">
          <MossIcon name="layers" />
          <strong>{language.t("moss.todo.plan")}</strong>
          <span class="moss-plan-count" role="status">{language.t("moss.todo.progress", { done: done(), total: total() })}</span>
          <button type="button" class="moss-plan-toggle" aria-expanded={state.expanded} aria-label={language.t(state.expanded ? "session.todo.collapse" : "session.todo.expand")} onClick={() => setState("expanded", !state.expanded)}>
            <MossIcon name="chev" />
          </button>
        </header>
        <div class="moss-plan-track" aria-hidden="true">
          <For each={todos()}>{todo => <span data-state={todo.status} />}</For>
        </div>
        <Show when={!state.expanded}>
          <div class="moss-plan-focus">
            <span class="moss-plan-mark" aria-hidden="true">
              <Show when={current()} fallback={<MossIcon name="check" />}>
                <Show when={running() && current()?.status === "in_progress"} fallback={<span class="moss-plan-pending" />}>
                  <ActionOrb state="working" label={language.t("moss.todo.inProgress")} />
                </Show>
              </Show>
            </span>
            <div class="moss-plan-copy">
              <small>{current() ? status(current()!.status) : language.t("moss.todo.finished")}</small>
              <p>{current()?.content ?? language.t("moss.todo.finished")}</p>
            </div>
          </div>
          <Show when={next()}>{todo => <div class="moss-plan-next"><small>{language.t("moss.todo.next")}</small><span>{todo().content}</span></div>}</Show>
        </Show>
        <Show when={state.expanded}>
          <ol class="moss-plan-list">
            <For each={todos()}>{todo => <li class="moss-plan-row" data-state={todo.status}>
              <span class="moss-plan-mark" aria-hidden="true">
                <Show when={todo.status === "completed" || todo.status === "cancelled"} fallback={
                  <Show when={todo.status === "in_progress" && running()} fallback={<span class="moss-plan-pending" />}>
                    <ActionOrb state="working" label={language.t("moss.todo.inProgress")} />
                  </Show>
                }><MossIcon name={todo.status === "completed" ? "check" : "x"} /></Show>
              </span>
              <div class="moss-plan-copy"><p>{todo.content}</p><small>{status(todo.status)}</small></div>
            </li>}</For>
          </ol>
        </Show>
        <Show when={cancelled() > 0}><footer class="moss-plan-footer">{language.t("moss.todo.cancelledCount", { count: cancelled() })}</footer></Show>
      </section>
    </Show>
  )
}

function FollowupDock(props: { followup: FollowupQueueApi }) {
  const language = useLanguage()
  const queued = () => props.followup.queued()
  return (
    <Show when={queued().length > 0}>
      <div class="docksoft">
        <strong>{language.plural("session.followupDock.summary", queued().length, { count: queued().length })}</strong>
        <For each={queued()}>
          {(item) => (
            <div class="qrow">
              <span class="num">{item.text}</span>
            </div>
          )}
        </For>
        <div class="acts">
          <button class="chip" onClick={() => props.followup.sendNow(queued()[0]?.id)}>
            {language.t("moss.session.queue.sendNow")}
          </button>
          <button class="chip" onClick={() => props.followup.queued()[0] && props.followup.editItem(queued()[0].id)}>
            {language.t("moss.session.queue.edit")}
          </button>
        </div>
      </div>
    </Show>
  )
}
