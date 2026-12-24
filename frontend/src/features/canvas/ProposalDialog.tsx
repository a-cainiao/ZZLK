import { useState } from "react"
import { ArrowRight, Check, CornerDownRight, GitBranch, LoaderCircle, WandSparkles } from "lucide-react"
import { cardIcons, Media } from "./CanvasCard"
import { Modal } from "./Modal"
import { errorMessage, labels, versionsOf, type Asset, type Card, type Point, type Tools } from "./model"
import { activeSteps, applyProposal, planAdditions, suggestions, type Proposal, type Step } from "./proposals"
import { toolIcon } from "./toolEditors"
import type { CanvasDocument } from "./useDocument"
import "./proposals.css"

type Props = {
  sources: Card[]; store: CanvasDocument; project: string; tools: Tools; assets: Asset[]
  origin: () => Point; close: () => void; applied: (nodes:Card[]) => void
}

function sourceLabel(card:Card, assets:Asset[]) {
  if (card.kind==="text") return card.prompt.trim() ? "实时文字" : "待填写"
  if (!card.asset_id) return "待输入"
  const index = versionsOf(card,assets).findIndex(a=>a.id===card.asset_id)
  return index<0 ? "待核对" : "v"+(index+1)
}

function StepEditor({step, input, blocked, tools, edit}: {
  step:Step; input:string; blocked:boolean; tools:Tools; edit:(step:Step)=>void
}) {
  const {card,enabled} = step
  const tool = tools[card.tool]
  const Icon = toolIcon(tool)
  const change = (patch:Partial<Card>)=>edit({...step,card:{...card,...patch}})
  return <div className="fc-proposal-step" data-active={!blocked && enabled}>
    <label><input type="checkbox" aria-label={"保留 "+card.title} checked={enabled && !blocked}
      disabled={blocked} onChange={()=>edit({...step,enabled:!enabled})}/>
      <Icon size={16}/><strong>{card.title}</strong><small>{tool.label}</small></label>
    {input && <small><CornerDownRight size={13}/>{input} {blocked && " · 上一步未选"}</small>}
    {!blocked && enabled && <>
      {(tool.executor==="media" || card.kind==="text") && <textarea rows={2} maxLength={6000}
        aria-label={card.title+" 提案内容"} value={card.prompt}
        placeholder={card.kind==="text"?"创意内容":"补充提示词（可选）"} onChange={e=>change({prompt:e.target.value})}/>}
      <div className="fc-proposal-settings">
        {card.tool==="video" && <select aria-label={card.title+" 时长"} value={card.duration}
          onChange={e=>change({duration:Number(e.target.value)})}>
          {Array.from({length:12},(_,i)=><option key={i} value={i+4}>{i+4} 秒</option>)}
        </select>}
        {(tool.executor==="media" || card.tool==="motion.title") &&
          <select aria-label={card.title+" 画幅"} value={card.ratio} onChange={e=>change({ratio:e.target.value as Card["ratio"]})}>
            {["16:9","9:16","1:1"].map(r=><option key={r}>{r}</option>)}
          </select>}
        {tool.executor!=="media" && Object.entries(card.params).map(([key,value])=>
          value!=="" && <small key={key}>{tool.parameters[key]?.title} {value}</small>)}
      </div>
    </>}
  </div>
}

export function ProposalDialog({sources,store,project,tools,assets,origin,close,applied}:Props) {
  const [text,setText] = useState("")
  const [proposal,setProposal] = useState<Proposal>()
  const [issue,setIssue] = useState("")
  const [busy,setBusy] = useState(false)
  const kind = sources[0]?.kind || "empty"
  const examples = suggestions[kind]
  const active = activeSteps(proposal?.steps || [])
  const added = new Map(active.map(s=>[s.card.id,s.card]))
  const inputs = new Map(sources.map(s=>[s.id,s.title+" · "+sourceLabel(s,assets)]))
  const edges = active.filter(s=>s.from).length
  function revise(value:string) {
    setText(value)
    setIssue("")
    setProposal(undefined)
  }
  async function preview() {
    if (busy || !text.trim()) return
    setIssue("")
    setBusy(true)
    try {
      const {revision} = await store.flush()
      const frame = store.live.current
      if (sources.some(s=>!frame.document.nodes.includes(s)))
        throw new Error("选中的输入已更改，请关闭后重新选择")
      setProposal(planAdditions(frame,revision,tools,sources,assets,text))
    } catch (e) {setIssue(errorMessage(e))}
    finally {setBusy(false)}
  }
  async function apply() {
    if (!proposal || !active.length || busy) return
    setBusy(true)
    setIssue("")
    try {
      await store.commit(proposal.revision,frame=>applyProposal(frame,proposal,tools,origin()))
      applied(active.map(s=>s.card))
    } catch (e) {setIssue(errorMessage(e))}
    finally {setBusy(false)}
  }
  const stale = proposal && !store.atRevision(proposal.revision) && !busy
  return <Modal title="导演提案" wide={!!proposal} close={()=>{if(!busy)close()}}>
    <div className={"fc-proposal"+(proposal?" review":"")}>
      <div>
        <div className="fc-proposal-heading"><GitBranch size={16}/>
          {sources.length ? "从 "+sources.length+" 个"+labels[sources[0].kind]+"节点开始" : "从一句话开始"}
          <small>本地规则</small>
        </div>
        {sources.length>0 && <div className="fc-proposal-sources">{sources.map(s=>{
          const asset = assets.find(a=>a.id===s.asset_id)
          const Icon = cardIcons[s.kind]
          return <div key={s.id}>
            <i>{asset ? <Media asset={asset} project={project}/> : <Icon size={15}/>}</i>
            <span>{s.title}</span><small>{sourceLabel(s,assets)}{asset?.origin==="mock" && " · 模拟"}</small>
          </div>
        })}</div>}
        <textarea className="fc-idea" autoFocus aria-label="创作要求" placeholder={examples[0]} maxLength={800}
          value={text} disabled={busy} onChange={e=>revise(e.target.value)}
          onKeyDown={e=>{if (e.key==="Enter" && (e.ctrlKey||e.metaKey) && !e.nativeEvent.isComposing) {
            e.preventDefault();void preview()
          }}}/>
        <div className="fc-proposal-choices">{examples.map(v=>
          <button key={v} disabled={busy} onClick={()=>revise(v)}>{v}</button>)}</div>
        <p>只会新增节点和连线。应用后可整体撤销，生成媒体需在节点上另行确认。</p>
        <div className="fc-actions">
          {!proposal && <button disabled={busy} onClick={close}>取消</button>}
          <button className={proposal?"fc-secondary":"fc-primary"} onClick={preview} disabled={busy || !text.trim()}>
            <WandSparkles/>{proposal?"重新生成提案":"生成提案"}</button>
        </div>
      </div>
      {proposal && <section>
        <div className="fc-proposal-heading">核对更改<small>画布版本 {proposal.revision}</small></div>
        <div className="fc-proposal-steps">
          {proposal.steps.map(step=>{
            const from = step.from
            const input = from ? inputs.get(from) || proposal.steps.find(s=>s.card.id===from)?.card.title : undefined
            return <StepEditor key={step.card.id} step={step} tools={tools} input={input||""}
              blocked={!!from && !inputs.has(from) && !added.has(from)}
              edit={next=>{if (!busy) setProposal({...proposal,steps:proposal.steps.map(s=>s===step?next:s)})}}/>
          })}
        </div>
        <div className="fc-actions">
          <small><Check size={14}/>{active.length} 个节点 <ArrowRight size={13}/> {edges} 条连线</small>
          <button className="fc-primary" disabled={busy || !!stale || !active.length} onClick={apply}>
            {busy && <LoaderCircle className="animate-spin"/>}应用到画布</button>
        </div>
      </section>}
    </div>
    {(issue || stale) && <p className="fc-warning" role="alert">{issue || "画布已更改，请重新生成提案"}</p>}
  </Modal>
}
