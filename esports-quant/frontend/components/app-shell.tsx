import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { AppHeader } from "@/components/app-header";
import { AppSidebar } from "@/components/app-sidebar";

export function AppShell({
	children,
	pathname = "#/overview",
}: {
	children: React.ReactNode;
	pathname?: string;
}) {
	return (
		<div className="overflow-hidden">
			<SidebarProvider className="relative h-svh min-h-0 overflow-hidden">
				<AppSidebar pathname={pathname} />
				<SidebarInset className="min-w-0 min-h-0 overflow-hidden md:peer-data-[variant=inset]:ml-0">
					<AppHeader pathname={pathname} />
					<div data-testid="workspace-scroll" className="quant-workspace flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto overflow-x-hidden p-4 md:p-6">
						{children}
					</div>
				</SidebarInset>
			</SidebarProvider>
		</div>
	);
}
