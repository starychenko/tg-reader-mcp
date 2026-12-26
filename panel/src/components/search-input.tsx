// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { SearchIcon, XIcon } from "lucide-react"
import type { Ref } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { tr } from "@/lib/lang"

export function SearchInput({ ref, value, onChange, onClear, placeholder, label }: {
  ref: Ref<HTMLInputElement>; value: string; onChange: (value: string) => void
  /** empties the search and puts the cursor back into it: the button that was pressed goes away */
  onClear: () => void
  placeholder: string; label: string
}) {
  return (
    <div className="relative w-full @xl:ml-auto @xl:w-auto @xl:max-w-60 @xl:min-w-40 @xl:flex-1">
      <SearchIcon aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
      <Input ref={ref} type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={label} autoComplete="off" className="px-9 placeholder-shown:text-ellipsis" />
      {value && (
        <Button variant="ghost" size="icon-xs" className="touch-target absolute! top-1/2 right-1.5 -translate-y-1/2 text-muted-foreground" onClick={onClear} aria-label={tr("Clear the search", "Очистити пошук")}>
          <XIcon />
        </Button>
      )}
    </div>
  )
}
