import type { ReactNode } from "react";
import { LayoutGridIcon, ListChecksIcon, BarChart3Icon, MessageSquareTextIcon, UsersIcon, PlugIcon, SettingsIcon, Settings2Icon, HelpCircleIcon, ActivityIcon } from "lucide-react";

export type SidebarNavItem = {
	title: string;
	path?: string;
	icon?: ReactNode;
	subItems?: SidebarNavItem[];
};

export type SidebarNavGroup = {
	label?: string;
	items: SidebarNavItem[];
};

export const navGroups: SidebarNavGroup[] = [
 { items: [{title:"Обзор",path:"#/overview",icon:<LayoutGridIcon/>}] },
 { label:"Симуляция",items:[{title:"События",path:"#/events",icon:<ListChecksIcon/>},{title:"Настройки",path:"#/settings",icon:<Settings2Icon/>},{title:"Отчёты и журнал",path:"#/reports",icon:<BarChart3Icon/>}] }
];
export const footerNavLinks: SidebarNavItem[] = [];
export const navLinks=navGroups.flatMap(g=>g.items);
