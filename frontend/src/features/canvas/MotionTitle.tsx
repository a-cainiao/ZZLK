import { useEffect, useRef, useState } from "react"
import { Pause, Play } from "lucide-react"
import type { Preview, RunRequest } from "./model"

type Context = CanvasRenderingContext2D
const lerp = (from:number,to:number,t:number)=>from+(to-from)*t
const smooth = (value:number)=>{
  const x=Math.min(1,Math.max(0,value))
  return x*x*(3-2*x)
}
const noise = (i:number) => Math.abs(Math.sin(19.141*i+3.2)*9703.71)%1
function stars(ctx:Context,w:number,h:number,t:number) {
  for(let i=0;i<164;i++){
    const x=noise(i+1)*w, y=noise((i+1)*3)*h*.75
    const radius=.5+noise(i*11)*1.1
    ctx.fillStyle="rgba(248,247,255,"+(.38+.24*Math.sin(t*4+i))+")"
    ctx.beginPath()
    ctx.arc(x,y-t*noise(4*i)*12,radius,0,Math.PI*2)
    ctx.fill()
  }
}

function horizon(ctx:Context,w:number,h:number,t:number) {
  const sky=ctx.createLinearGradient(0,0,0,h)
  sky.addColorStop(0,"#182553")
  sky.addColorStop(.32,"#575798")
  sky.addColorStop(.56,"#d58690")
  sky.addColorStop(.71,"#ffc591")
  sky.addColorStop(1,"#596ba0")
  ctx.fillStyle=sky
  ctx.fillRect(0,0,w,h)
  stars(ctx,w,h,t)
  const x=w*.66, y=h*lerp(.668,.60,smooth(t)), r=Math.min(w,h)*.086
  const glow=ctx.createRadialGradient(x,y,r*.7,x,y,r*3.8)
  glow.addColorStop(0,"#fff4be")
  glow.addColorStop(.24,"#ffba8261")
  glow.addColorStop(1,"#ff896700")
  ctx.fillStyle=glow
  ctx.fillRect(0,0,w,h)
  ctx.fillStyle="#fff1cd"
  ctx.beginPath();ctx.arc(x,y,r,0,Math.PI*2);ctx.fill()
  const water=ctx.createLinearGradient(0,h*.714,0,h)
  water.addColorStop(0,"#ffbb98");water.addColorStop(.36,"#a677a2");water.addColorStop(1,"#3d4a79")
  ctx.fillStyle=water
  ctx.fillRect(0,h*.714,w,h)
  for(let i=0;i<125;i++) {
    const depth=noise(i+200)
    const dx=(noise(i*7)-.5)*(1.9+depth)*r
    ctx.fillStyle="rgba(255,232,183,"+(.29+.25*Math.sin(i+11*t))+")"
    ctx.fillRect(x+dx+8*Math.sin(t*4+i),h*(.714+depth*.285),2+noise(i+79)*r*.6,1+noise(i+38)*2)
  }
  // Independent ridges drift at different speeds to keep the foreground parallax readable.
  const colors=["#766090","#524b80","#333963","#202949","#111c35"]
  for(let j=0;j<colors.length;j++){
    const edge=h*(.731+.064*j)
    ctx.fillStyle=colors[j]
    for(const side of [0,1]){
      const span=w*(side ? .38:.62)*(1-j*.107)
      ctx.beginPath()
      ctx.moveTo(w*side,edge)
      for(let px=0;px<=span;px+=3){
        const u=px/span
        const phase=px/w*18+2.6*j+t*.11*(j+1)+side*13
        const ridge=.55+.25*Math.sin(phase)+.13*Math.sin(phase*2.7)+.025*Math.sin(phase*12.3)
        const height=h*(.33+j*.012)*ridge*Math.pow(1-u,.82)
        ctx.lineTo(side?w-px:px,edge-height)
      }
      ctx.lineTo(w*side,edge+.027*h)
      ctx.closePath();ctx.fill()
    }
  }
}

function waves(ctx:Context,w:number,h:number,t:number) {
  const g=ctx.createLinearGradient(0,0,w,h)
  g.addColorStop(0,"#0c2130");g.addColorStop(.55,"#171831");g.addColorStop(1,"#291d4d")
  ctx.fillStyle=g
  ctx.fillRect(0,0,w,h)
  stars(ctx,w,h,t)
  ctx.save()
  ctx.globalCompositeOperation="lighter"
  for(let i=0;i<76;i++){
    const f=i/75
    ctx.lineWidth=1.3+Math.cos(i*.27)*.35
    ctx.strokeStyle="hsla("+lerp(155,257,f)+",85%,65%,"+(.1+.2*Math.pow(Math.sin(f*8+3*t),2))+")"
    ctx.beginPath()
    for(let x=0;x<=w+5;x+=5) {
      const s=x/w
      const angle=s*5+f*1.6+t*2.4
      const y=.72+(f-.5)*.23+.14*Math.cos(angle)+.073*Math.sin(s*8+f*3.2-t*3.1)
      ctx.lineTo(x,h*y)
    }
    ctx.stroke()
  }
  ctx.restore()
}

// The preview and export share the same pure frame function. No wall-clock,
// script input or external images are used when evaluating a frame.
export function drawFrame(ctx:Context, quote:Preview, frame:number) {
  const {width:w,height:h}=ctx.canvas
  const short=Math.min(w,h)
  const count=quote.fps!*quote.duration!
  const t=frame/(count-1)
  ctx.save()
  const sunset=quote.params.theme==="暮色山海"
  if(sunset)horizon(ctx,w,h,t)
  else waves(ctx,w,h,t)
  const scale=Math.min(1.05,w/h)
  const progress=smooth(t/.29)*(1-smooth((t-.84)/.16))
  const mid=h*(scale<.9?.37:.385)
  const main=Array.from(quote.prompt)
  const split=main.length>(scale<.9?9:16)?Math.ceil(main.length/2):main.length
  const lines=[main.slice(0,split),main.slice(split)].filter(a=>a.length).map(a=>a.join(""))
  ctx.textAlign="center"
  ctx.textBaseline="middle"
  ctx.globalAlpha=progress
  const family='"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif'
  const fontSize=Math.round(Math.min(short*.118,w*.77/(split*1.1)))
  ctx.font="600 "+fontSize+"px "+family
  ctx.letterSpacing=Math.round(fontSize*.1)+"px"
  ctx.fillStyle="#fffaf0"
  ctx.shadowColor="rgba(11,15,48,.32)"
  ctx.shadowBlur=18
  const y=mid+(1-progress)*28
  lines.forEach((line,i)=>ctx.fillText(line,w/2,y+fontSize*1.28*(i-(lines.length-1)/2),w*.86))
  ctx.shadowBlur=0
  const lineY=mid+fontSize*(lines.length===1?.81:1.42)
  const lineWidth=(.028+.043*progress)*short
  ctx.fillRect(w/2-lineWidth/2,lineY,lineWidth,2)
  if(quote.params.subtitle){
    ctx.globalAlpha=.85*smooth((t-.12)/.22)*(1-smooth((t-.82)/.15))
    ctx.font="400 "+Math.round(short*.031)+"px "+family
    ctx.letterSpacing=Math.round(short*.006)+"px"
    ctx.fillText(String(quote.params.subtitle),w/2,lineY+short*.052,w*.83)
  }
  ctx.restore()
}

function surface(canvas:HTMLCanvasElement,quote:Preview) {
  const [width,height]=quote.resolution.split("×").map(Number)
  canvas.width=width
  canvas.height=height
  const ctx=canvas.getContext("2d",{alpha:false})
  if(!ctx)throw new Error("此浏览器无法使用 Canvas 2D")
  return ctx
}

export function MotionPreview({quote}: {quote:Preview}) {
  const canvas=useRef<HTMLCanvasElement>(null)
  const [playing,play]=useState(false)
  const [frame,seek]=useState(56)
  const count=quote.fps!*quote.duration!
  useEffect(()=>{
    const ctx=surface(canvas.current!,quote)
    if (!playing)drawFrame(ctx,quote,0)
    if(!playing)return
    const start=performance.now()
    let animation=0
    const first=frame
    let previous=-1
    function tick(time:number){
      const next=(first+Math.max(0,Math.floor((time-start)*quote.fps!/1000)))%count
      if(next!==previous){
        previous=next
        drawFrame(ctx,quote,next)
        seek(next)
      }
      animation=requestAnimationFrame(tick)
    }
    animation=requestAnimationFrame(tick)
    return ()=>cancelAnimationFrame(animation)
  },[quote,playing,count])
  useEffect(()=>{
    if(!playing){
      const ctx=canvas.current?.getContext("2d")
      if(ctx)drawFrame(ctx,quote,frame)
    }
  },[quote,playing,frame])
  return <>
    <canvas className="fc-motion-preview" aria-label="动态片头预览" ref={canvas}/>
    <div className="fc-motion-transport">
      <button title={playing?"暂停":"播放"} onClick={()=>play(!playing)}>{playing?<Pause/>:<Play/>}</button>
      <input type="range" aria-label="查看指定帧" min="0" max={count-1} value={frame}
        onChange={e=>{play(false);seek(+e.target.value)}}/>
      <small>{playing?"循环预览":(frame+1)+" / "+count}</small>
    </div>
  </>
}

export async function titleFrames(quote:Preview,request:RunRequest,progress:(n:number)=>void,signal:AbortSignal) {
  const canvas=document.createElement("canvas")
  const ctx=surface(canvas,quote)
  const body=new FormData()
  const count=quote.duration!*quote.fps!
  body.set("request",JSON.stringify(request))
  await document.fonts.ready
  for(let i=0;i<count;i++){
    signal.throwIfAborted()
    drawFrame(ctx,quote,i)
    const blob=await new Promise<Blob|null>(resolve=>canvas.toBlob(resolve,"image/jpeg",.93))
    if(!blob) throw new Error("浏览器无法编码渲染帧")
    body.append("frame",blob,i+".jpg")
    if((i+1)%6===0)progress((i+1)/count)
  }
  signal.throwIfAborted()
  return body
}
