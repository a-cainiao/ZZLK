import type { ReactNode } from "react"
import * as Dialog from "@radix-ui/react-dialog"
import { X } from "lucide-react"

export function Modal({title, children, close, wide=false}: {
  title: string; children: ReactNode; close: () => void; wide?: boolean
}) {
  const light = document.querySelector(".fc-root")?.classList.contains("light")
  return <Dialog.Root open onOpenChange={open=>{if(!open)close()}}>
    <Dialog.Portal>
      <Dialog.Overlay className="fc-shade"/>
      <Dialog.Content className={"fc-modal fc-ui" + (wide ? " wide" : "") + (light ? " light" : "")}
        aria-describedby={undefined} onPointerDown={e=>e.stopPropagation()} onWheel={e=>e.stopPropagation()}>
        <div className="fc-heading"><Dialog.Title>{title}</Dialog.Title>
          <Dialog.Close aria-label="关闭"><X size={18}/></Dialog.Close></div>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}
