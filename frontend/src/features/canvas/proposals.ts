import {
  cardHeight, cardWidth, connect, insert, makeCard,
  type Asset, type Card, type Frame, type Kind, type Point, type Tools,
} from "./model"

// Planning is deliberately limited to additions. A step refers to the selected
// node or an earlier step, never to a task, authorization, or model endpoint.
export type Step = { card: Card; from?: string; enabled: boolean }
export type Proposal = { revision: number; sources: Card[]; steps: Step[] }

export const suggestions: Record<Kind | "empty", string[]> = {
  empty: ["晨雾漫过茶山，镜头沿山路推进", "做一个片头《午后光影》"],
  text: ["从文字到视频", "只生成图片", "做成代码片头"],
  image: ["固定和推进两种运镜", "环绕和拉远，各 6 秒", "裁剪成竖版和方形"],
  video: ["截取第 1 秒的画面", "截取前 3 秒", "提取首帧"],
}

export const cameraMoves = [
  { match: /固定|静止|定机位/, title:"固定镜头", prompt:"保持固定机位，画面中的细节自然运动。" },
  { match: /推进|推近|推镜/, title:"推进镜头", prompt:"镜头缓慢向前推进，保持主体稳定。" },
  { match: /环绕|绕拍/, title:"环绕镜头", prompt:"镜头沿小弧线环绕主体，保持主体在画面中央。" },
  { match: /拉远|拉开|后退|拉镜/, title:"拉远镜头", prompt:"镜头平稳后退，从主体细节逐渐展现周围环境。" },
  { match: /平移|横移/, title:"横移镜头", prompt:"机位向右平移，前景与背景形成自然视差。" },
]

export function planAdditions(frame: Frame, revision: number, tools: Tools, sources: Card[],
  assets: Asset[], instruction: string): Proposal {
  const text = instruction.trim()
  if (!text) throw new Error("请先填写创作想法")
  const steps: Step[] = []
  const titles = new Set(frame.document.nodes.map(n=>n.title))
  const add = (toolId:string, title:string, from?:Card, prompt="") => {
    const tool = tools[toolId]
    if (!tool || tool.unavailable) throw new Error(tool?.unavailable || "当前服务缺少所需工具")
    let name = title
    for (let i=2; titles.has(name); i++) name=title+" "+i
    titles.add(name)
    const card = makeCard(frame.document,tool,name)
    card.prompt = prompt
    card.ratio = assets.find(a=>a.id===from?.asset_id)?.ratio || from?.ratio || "16:9"
    steps.push({card,from:from?.id,enabled:true})
    return card
  }
  const moves = cameraMoves.filter(m=>m.match.test(text))
    .sort((a,b)=>text.search(a.match)-text.search(b.match))
  const videos = (source:Card) => {
    const seconds = text.match(/(\d+(?:\.\d+)?)\s*秒/)
    const duration = seconds ? Number(seconds[1]) : 5
    if (!Number.isInteger(duration) || duration<4 || duration>15)
      throw new Error("每个视频分支可设 4 至 15 秒的整数时长")
    const choices = moves.length ? moves : /两种|两个|对比/.test(text) ? cameraMoves.slice(0,2) : [cameraMoves[1]]
    for (const move of choices) add("video",move.title,source,move.prompt).duration = duration
  }
  const title = /片头|片名|标题动画/.test(text)
  const story = (source: Card) => {
    if (title) {
      if (source.prompt.trim().length>32) throw new Error("片头标题最多 32 字，请先精简标题")
      add("motion.title","代码片头",source)
    } else {
      const image = add("image","画面",source)
      if (!/只.*图|仅.*图|不要视频/.test(text)) videos(image)
    }
  }
  if (!sources.length) {
    const idea = title ? text.match(/《(.+?)》/)?.[1] || text.replace(/^.*?片头[：:，, ]*/,"") : text
    if (!idea.trim()) throw new Error("请在片头后写上片名")
    story(add("text",title?"片名":"创意",undefined,idea))
  }
  if (sources.length && /删掉|删除|移除|覆盖|替换|不要(固定|推进|环绕|横移|拉远)|不做/.test(text))
    throw new Error("提案只新增节点。请只写需要的步骤，或在预览里取消勾选不需要的分支。")
  for (const source of sources) {
    if (source.kind==="text") {
      if (!title && !/图|画面|视频|运镜|镜头/.test(text) && !moves.length)
        throw new Error("试试「从文字到视频」「只生成图片」或「做成代码片头」")
      story(source)
    } else if (source.kind==="image") {
      if (/裁剪|裁切|裁成/.test(text)) {
        if (moves.length) throw new Error("请先提案裁剪，再选中裁剪结果设计运镜")
        const crops = (["16:9","9:16","1:1"] as const).filter((ratio,i)=>
          text.includes(ratio) || [/横版|横屏/,/竖版|竖屏/,/方形|方图/][i].test(text))
        if (!crops.length) throw new Error("请写出要裁剪的画幅，如竖版、横版或方形")
        for (const aspect of crops) {
          const card = add("image.crop",aspect+" 裁剪",source)
          card.params.aspect = card.ratio = aspect
        }
      } else {
        if (!moves.length && !/视频|运镜|镜头|图生视频/.test(text)) throw new Error("试试固定、推进、横移、拉远、环绕或裁剪")
        videos(source)
      }
    } else {
      const seconds = text.match(/(-?\d+(?:\.\d+)?)\s*秒/)
      const duration = assets.find(a=>a.id===source.asset_id)?.duration ?? 1800
      if (/截图|截帧|画面|首帧|提帧/.test(text)) {
        const time = Number(seconds?.[1] || 0)
        if (time < 0 || time >= duration) throw new Error("截图时间应从 0 开始，小于「"+source.title+"」的时长 "+duration+" 秒")
        add("video.frame","片段截图",source).params.seconds = time
      } else if (/截取|裁切|片段|剪出/.test(text) && /前\s*\d/.test(text) && seconds) {
        const length = Number(seconds[1])
        if (length < .1 || length > duration) throw new Error("截取时长应在 0.1 至 "+duration+" 秒之间")
        add("video.trim","片段截取",source).params.length = length
      } else throw new Error("试试「提取首帧」「截取第 1 秒的画面」或「截取前 3 秒」")
    }
  }
  return {revision,sources,steps}
}

export function activeSteps(steps: Step[]) {
  const skipped = new Set<string>()
  return steps.filter(({card,enabled,from})=>{
    if (enabled && (!from || !skipped.has(from))) return true
    skipped.add(card.id)
    return false
  })
}

/** Reuse manual insertion and port validation. Build the whole change in memory
 * before one conditional save. Existing coordinates and media stay intact. */
export function applyProposal(frame:Frame, proposal:Proposal, tools:Tools, origin:Point) {
  const sources = new Map(proposal.sources.map(n=>[n.id,n]))
  const allowed = new Map(frame.document.nodes.filter(n=>sources.has(n.id)).map(n=>[n.id,n]))
  const steps = activeSteps(proposal.steps)
  if (!steps.length) throw new Error("请至少保留一个节点")
  const siblings = new Map<string,number>()
  for (const {from} of steps) if (from) siblings.set(from,(siblings.get(from)||0)+1)
  const rows = new Map<string,number>()
  for (const {card,from} of steps) {
    const input = from && allowed.get(from)
    if (from && (!input || input.asset_id !== (sources.get(from)?.asset_id ?? null)))
      throw new Error("提案输入已改变，请重新生成提案")
    if (tools[card.tool]?.version!==card.tool_version || tools[card.tool].unavailable)
      throw new Error("所需工具已改变，请重新生成提案")
    let point = origin
    if (input) {
      const current = frame.layout.positions[input.id]
      const row = rows.get(input.id) || 0
      point = {x:current.x+cardWidth+138,y:current.y+(row-(siblings.get(input.id)!-1)/2)*(cardHeight+98)}
      rows.set(input.id,row+1)
    }
    frame = insert(frame,card,point)
    if (input) frame = {...frame,document:connect(frame.document,tools,input,card)}
    allowed.set(card.id,card)
  }
  return frame
}
