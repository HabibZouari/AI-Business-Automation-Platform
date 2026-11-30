import { ArrowDownRight, ArrowUpRight, Info } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { cn } from "@/lib/utils";
import { Tooltip } from "./misc";

export function StatTile({
  label,
  value,
  sub,
  icon,
  to,
  hint,
  change,
  goodWhenUp = true,
  children,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  icon?: ReactNode;
  to?: string;
  hint?: string;
  change?: number | null;
  goodWhenUp?: boolean;
  children?: ReactNode;
}) {
  const body = (
    <div className={cn("flex h-full flex-col rounded-xl border border-border bg-surface p-4 shadow-[0_1px_2px_rgba(0,0,0,0.03)]", to && "transition-colors hover:border-border-strong")}>
      <div className="flex items-center justify-between gap-2 text-[13px] text-muted">
        <span className="flex items-center gap-1.5">
          {label}
          {hint && (
            <Tooltip content={hint}>
              <Info className="h-3.5 w-3.5 text-subtle" aria-label={hint} />
            </Tooltip>
          )}
        </span>
        {icon && <span className="text-subtle">{icon}</span>}
      </div>
      <div className="mt-2 flex items-baseline gap-2">
        <span className="text-2xl font-semibold tracking-tight text-fg">{value}</span>
        {change !== undefined && change !== null && <Delta value={change} goodWhenUp={goodWhenUp} />}
      </div>
      {sub && <div className="mt-1 text-xs text-muted">{sub}</div>}
      {children && <div className="mt-auto pt-2">{children}</div>}
    </div>
  );
  return to ? (
    <Link to={to} className="block h-full focus-visible:outline-2 focus-visible:outline-accent rounded-xl">
      {body}
    </Link>
  ) : (
    body
  );
}

export function Delta({ value, goodWhenUp = true }: { value: number; goodWhenUp?: boolean }) {
  const up = value >= 0;
  const good = up === goodWhenUp;
  const Icon = up ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={cn("inline-flex items-center text-xs font-medium tabular", value === 0 ? "text-muted" : good ? "text-good" : "text-bad")}>
      <Icon className="h-3.5 w-3.5" aria-hidden />
      {Math.abs(value).toFixed(1)}%<span className="sr-only">{up ? " increase" : " decrease"}</span>
    </span>
  );
}
