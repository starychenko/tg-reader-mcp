import { cn } from "cn"
import { Loader2Icon } from "lucide-react"

import { tr } from "@/lib/lang"

function Spinner({ className, ...props }: React.ComponentProps<"svg">) {
  return (
    <Loader2Icon
      role="status"
      aria-label={tr("Loading", "Завантаження")}
      className={cn("size-4 animate-spin", className)}
      {...props}
    />
  )
}

export { Spinner }
