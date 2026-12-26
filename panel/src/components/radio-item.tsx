// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { RadioGroup as Radio } from "radix-ui"
import type { ComponentProps } from "react"
import { cn } from "@/lib/utils"

/** One of the answers of a Radio.Root of radix-ui. */
export const RadioItem = ({ className, ...props }: ComponentProps<typeof Radio.Item>) => (
  <Radio.Item {...props} className={cn("flex size-4 shrink-0 items-center justify-center rounded-full border border-control shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring data-[state=checked]:border-primary data-[state=checked]:bg-primary dark:bg-input/30 dark:data-[state=checked]:bg-primary", className)}>
    <Radio.Indicator className="size-1.5 rounded-full bg-primary-foreground" />
  </Radio.Item>
)
