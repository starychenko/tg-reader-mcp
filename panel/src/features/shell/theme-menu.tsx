// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { MonitorIcon, MoonIcon, SunIcon, type LucideIcon } from "lucide-react"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { SidebarMenuButton, SidebarMenuItem, useSidebar } from "@/components/ui/sidebar"
import { useTheme, type Theme } from "@/lib/theme"

const THEMES: Record<Theme, { name: string; icon: LucideIcon }> = {
  auto: { name: "Авто", icon: MonitorIcon }, light: { name: "Світла", icon: SunIcon }, dark: { name: "Темна", icon: MoonIcon },
}

export function ThemeMenu() {
  const [theme, setTheme] = useTheme()
  const { isMobile } = useSidebar()
  const { name, icon: Icon } = THEMES[theme]
  return (
    <SidebarMenuItem>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <SidebarMenuButton aria-label={`Тема: ${name}`} className="h-9 touch:h-11">
            <Icon /><span>Тема</span><span className="ml-auto text-muted-foreground">{name}</span>
          </SidebarMenuButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent side={isMobile ? "top" : "right"} align="end" className="min-w-40">
          <DropdownMenuRadioGroup value={theme} onValueChange={(t) => setTheme(t as Theme)}>
            {(Object.keys(THEMES) as Theme[]).map((t) => <DropdownMenuRadioItem key={t} value={t}>{THEMES[t].name}</DropdownMenuRadioItem>)}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </SidebarMenuItem>
  )
}
