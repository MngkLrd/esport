"use client";

import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { AppBreadcrumbs } from "@/components/app-breadcrumbs";
import { CustomSidebarTrigger } from "@/components/custom-sidebar-trigger";
import { navLinks } from "@/components/app-shared";
import { useTheme } from "next-themes";

export function AppHeader({ pathname }: { pathname?: string }) {
	const {theme,setTheme}=useTheme();
 const activeItem = navLinks.find((item) => item.path === pathname);
	return (
		<header
			className={cn(
				"sticky top-0 z-50 flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-2 border-b bg-background px-3 py-2 md:px-6"
			)}
		>
			<div className="flex min-w-0 items-center gap-2 sm:gap-3">
				<CustomSidebarTrigger />
				<Separator
					className="mr-2 h-4 data-[orientation=vertical]:self-center"
					orientation="vertical"
				/>
				<AppBreadcrumbs page={activeItem} />
			</div>
			<div className="flex items-center gap-3">
				<span className="hidden text-xs text-muted-foreground sm:inline">PAPER ONLY</span>
 <select aria-label="Цветовая тема" className="rounded-md border bg-background px-2 py-1 text-sm" value={theme || "dark"} onChange={e=>setTheme(e.target.value)}><option value="light">Белая</option><option value="dark">Чёрная</option><option value="color">Цветная</option></select>
 <Button asChild size="sm" variant="outline"><a href="#/launch">Запуск</a></Button>
 </div>
		</header>
	);
}
