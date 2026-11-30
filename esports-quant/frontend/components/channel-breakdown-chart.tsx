"use client";

import { cn } from "@/lib/utils";
import type { ComponentProps } from "react";
import { LabelList, Pie, PieChart } from "recharts";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "@/components/ui/card";
import {
	type ChartConfig,
	ChartContainer,
	ChartLegend,
	ChartLegendContent, ChartTooltip, ChartTooltipContent,
} from "@/components/ui/chart";

type ChannelDatum = { channel: string; share: number; fill: string };
export function ChannelBreakdownChart({
	className, rows,
	...props
}: ComponentProps<typeof Card> & { rows: { channel: string; share: number }[] }) {
 const chartData: ChannelDatum[] = rows.map((r,i)=>({...r,channel:`sport${i}`,fill:`var(--chart-${i%5+1})`}));
 const chartConfig = Object.fromEntries(rows.map((r,i)=>[`sport${i}`,{label:r.channel,color:`var(--chart-${i%5+1})`}])) satisfies ChartConfig;
	return (
		<Card
			className={cn("flex flex-col shadow-none dark:ring-0", className)}
			{...props}
		>
			<CardHeader className="items-center space-y-1 pb-0 sm:items-start">
				<div className="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
					<CardTitle >Распределение рынков</CardTitle>
				</div>
				<CardDescription>
					Доля уникальных наблюдаемых рынков по дисциплинам
				</CardDescription>
			</CardHeader>
			<CardContent className="my-auto">{!rows.length && <p className="text-muted-foreground text-sm">Нет активных рынков.</p>}
				<ChartContainer
					className="mx-auto aspect-square max-h-72 w-full"
					config={chartConfig}
				>
					<PieChart accessibilityLayer><ChartTooltip content={<ChartTooltipContent />} />
						<Pie
							cornerRadius={8}
							data={chartData}
							dataKey="share"
							innerRadius={36}
							nameKey="channel"
							outerRadius="88%"
							stroke="var(--card)"
							strokeWidth={4}
						>
							<LabelList
								className="fill-background font-medium"
								dataKey="share"
								fill="currentColor"
								fontWeight={500}
								formatter={(label) => {
									const n = Number(label);
									return Number.isFinite(n) ? `${n.toFixed(1)}%` : String(label ?? "");
								}}
								position="inside"
								stroke="none"
							/>
						</Pie>
						<ChartLegend content={<ChartLegendContent nameKey="channel" />} />
					</PieChart>
				</ChartContainer>
			</CardContent>
		</Card>
	);
}
