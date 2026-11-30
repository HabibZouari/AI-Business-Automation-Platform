import { AlertTriangle, Ban, CheckCircle2, CircleDashed, Clock, Loader2, PauseCircle, XCircle } from "lucide-react";
import type { ReactNode } from "react";
import { cn, titleCase } from "@/lib/utils";

const tones = {
  neutral: "bg-surface-2 text-muted border-border",
  accent: "bg-accent-soft text-accent border-transparent",
  good: "bg-good-soft text-good border-transparent",
  warn: "bg-warn-soft text-warn border-transparent",
  bad: "bg-bad-soft text-bad border-transparent",
} as const;

export type Tone = keyof typeof tones;

export function Badge({ tone = "neutral", children, className, icon }: { tone?: Tone; children: ReactNode; className?: string; icon?: ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11.5px] font-medium leading-4 whitespace-nowrap", tones[tone], className)}>
      {icon}
      {children}
    </span>
  );
}

/** Status is never color-only: every state carries an icon and a label. */
const STATUS: Record<string, { tone: Tone; icon: typeof CheckCircle2; spin?: boolean }> = {
  completed: { tone: "good", icon: CheckCircle2 },
  success: { tone: "good", icon: CheckCircle2 },
  approved: { tone: "good", icon: CheckCircle2 },
  validated: { tone: "good", icon: CheckCircle2 },
  analyzed: { tone: "good", icon: CheckCircle2 },
  actioned: { tone: "good", icon: CheckCircle2 },
  connected: { tone: "good", icon: CheckCircle2 },
  ready: { tone: "good", icon: CheckCircle2 },
  done: { tone: "good", icon: CheckCircle2 },
  executed: { tone: "good", icon: CheckCircle2 },
  active: { tone: "good", icon: CheckCircle2 },
  failed: { tone: "bad", icon: XCircle },
  error: { tone: "bad", icon: XCircle },
  crashed: { tone: "bad", icon: XCircle },
  rejected: { tone: "bad", icon: XCircle },
  pending: { tone: "warn", icon: Clock },
  awaiting_approval: { tone: "warn", icon: PauseCircle },
  needs_review: { tone: "warn", icon: AlertTriangle },
  partial: { tone: "warn", icon: AlertTriangle },
  waiting: { tone: "accent", icon: PauseCircle },
  running: { tone: "accent", icon: Loader2, spin: true },
  processing: { tone: "accent", icon: Loader2, spin: true },
  queued: { tone: "neutral", icon: CircleDashed },
  uploaded: { tone: "neutral", icon: CircleDashed },
  received: { tone: "neutral", icon: CircleDashed },
  open: { tone: "neutral", icon: CircleDashed },
  in_progress: { tone: "accent", icon: Loader2 },
  unconfigured: { tone: "neutral", icon: CircleDashed },
  unknown: { tone: "neutral", icon: CircleDashed },
  inactive: { tone: "neutral", icon: CircleDashed },
  cancelled: { tone: "neutral", icon: Ban },
  canceled: { tone: "neutral", icon: Ban },
  expired: { tone: "neutral", icon: Ban },
};

export function StatusBadge({ status, label }: { status: string | null | undefined; label?: string }) {
  const s = STATUS[status ?? ""] ?? { tone: "neutral" as Tone, icon: CircleDashed };
  const Icon = s.icon;
  return (
    <Badge tone={s.tone} icon={<Icon className={cn("h-3 w-3", s.spin && "animate-spin")} aria-hidden />}>
      {label ?? titleCase(status)}
    </Badge>
  );
}

const PRIORITY: Record<string, Tone> = { urgent: "bad", high: "warn", medium: "accent", low: "neutral" };

export function PriorityBadge({ priority }: { priority: string | null | undefined }) {
  if (!priority) return <span className="text-subtle">—</span>;
  return <Badge tone={PRIORITY[priority] ?? "neutral"}>{titleCase(priority)}</Badge>;
}

const RISK: Record<string, Tone> = { high: "bad", medium: "warn", low: "neutral" };

export function RiskBadge({ risk }: { risk: string }) {
  return <Badge tone={RISK[risk] ?? "neutral"}>{titleCase(risk)} risk</Badge>;
}
