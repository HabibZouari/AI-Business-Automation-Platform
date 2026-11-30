import * as Dropdown from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  Bot,
  CheckSquare,
  FileText,
  GitBranch,
  Inbox,
  LayoutDashboard,
  Library,
  LineChart,
  LogOut,
  Menu,
  Moon,
  Plug,
  Settings,
  ShieldCheck,
  Sun,
  Workflow as WorkflowIcon,
  X,
} from "lucide-react";
import { Suspense, useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { LoadingBlock } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useRealtime } from "@/lib/realtime";
import type { Notification } from "@/lib/types";
import { cn, fmtRelative } from "@/lib/utils";

type NavItem = { to: string; label: string; icon: typeof Bot; badge?: number };

function useTheme() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("nexus-theme", dark ? "dark" : "light");
  }, [dark]);
  return [dark, setDark] as const;
}

export function AppShell() {
  const { user, logout } = useAuth();
  const realtime = useRealtime();
  const [dark, setDark] = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  useEffect(() => setMobileOpen(false), [location.pathname]);

  const pending = useQuery({ queryKey: ["approvals", "pending-count"], queryFn: () => api<{ total: number }>("/approvals", { query: { status: "pending", limit: 1 } }), refetchInterval: 60000 });

  const sections: { title: string; items: NavItem[] }[] = [
    { title: "", items: [{ to: "/", label: "Dashboard", icon: LayoutDashboard }] },
    {
      title: "Intelligence",
      items: [
        { to: "/agents", label: "AI Agents", icon: Bot },
        { to: "/runs", label: "Agent Runs", icon: GitBranch },
        { to: "/knowledge", label: "Knowledge Base", icon: Library },
      ],
    },
    {
      title: "Automation",
      items: [
        { to: "/workflows", label: "Workflows", icon: WorkflowIcon },
        { to: "/inbox", label: "Inbox", icon: Inbox },
      ],
    },
    {
      title: "Operations",
      items: [
        { to: "/documents", label: "Documents", icon: FileText },
        { to: "/approvals", label: "Approvals", icon: ShieldCheck, badge: pending.data?.total },
        { to: "/tasks", label: "Tasks", icon: CheckSquare },
      ],
    },
    { title: "Insights", items: [{ to: "/analytics", label: "Business Intelligence", icon: LineChart }] },
    {
      title: "Administration",
      items: [
        { to: "/integrations", label: "Integrations", icon: Plug },
        { to: "/settings", label: "Settings", icon: Settings },
      ],
    },
  ];

  const sidebar = (
    <nav className="flex h-full flex-col" aria-label="Main">
      <Link to="/" className="flex items-center gap-2.5 px-5 pb-4 pt-5">
        <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent text-sm font-bold text-accent-fg">N</div>
        <div>
          <div className="text-sm font-semibold leading-4 text-fg">Nexus AI</div>
          <div className="text-[11px] text-muted">Automation & Intelligence</div>
        </div>
      </Link>
      <div className="flex-1 space-y-5 overflow-y-auto px-3 pb-4">
        {sections.map((section) => (
          <div key={section.title || "root"}>
            {section.title && <div className="mb-1 px-2 text-[11px] font-medium uppercase tracking-wider text-subtle">{section.title}</div>}
            <ul className="space-y-0.5">
              {section.items.map((item) => (
                <li key={item.to}>
                  <NavLink
                    to={item.to}
                    end={item.to === "/"}
                    className={({ isActive }) =>
                      cn(
                        "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[13.5px] transition-colors",
                        isActive ? "bg-surface-2 font-medium text-fg" : "text-muted hover:bg-surface-2/70 hover:text-fg",
                      )
                    }
                  >
                    <item.icon className="h-4 w-4 shrink-0" />
                    <span className="flex-1">{item.label}</span>
                    {!!item.badge && <span className="rounded-full bg-warn-soft px-1.5 text-[11px] font-semibold text-warn tabular">{item.badge}</span>}
                  </NavLink>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="border-t border-border px-5 py-3 text-[11px] text-muted">
        <span className="flex items-center gap-1.5">
          <span className={cn("h-1.5 w-1.5 rounded-full", realtime === "live" ? "bg-good" : realtime === "connecting" ? "bg-warn" : "bg-bad")} />
          {realtime === "live" ? "Live updates connected" : realtime === "connecting" ? "Connecting…" : "Live updates offline"}
        </span>
      </div>
    </nav>
  );

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 border-r border-border bg-surface lg:block">{sidebar}</aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-border bg-surface">
            <button className="absolute right-3 top-4 rounded p-1 text-muted" onClick={() => setMobileOpen(false)} aria-label="Close menu">
              <X className="h-4 w-4" />
            </button>
            {sidebar}
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-border bg-surface/80 px-4 backdrop-blur lg:px-8">
          <button className="rounded-md p-1.5 text-muted hover:bg-surface-2 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open menu">
            <Menu className="h-5 w-5" />
          </button>
          <div className="flex-1" />
          <div className="flex items-center gap-1">
            <NotificationsMenu />
            <button className="rounded-md p-2 text-muted hover:bg-surface-2 hover:text-fg" onClick={() => setDark(!dark)} aria-label="Toggle theme">
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            <Dropdown.Root>
              <Dropdown.Trigger className="ml-1 flex items-center gap-2 rounded-md px-2 py-1 hover:bg-surface-2">
                <span className="flex h-7 w-7 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent">
                  {user?.full_name
                    .split(" ")
                    .map((p) => p[0])
                    .slice(0, 2)
                    .join("")}
                </span>
                <span className="hidden text-left sm:block">
                  <span className="block text-[13px] font-medium leading-4 text-fg">{user?.full_name}</span>
                  <span className="block text-[11px] capitalize text-muted">{user?.role}</span>
                </span>
              </Dropdown.Trigger>
              <Dropdown.Portal>
                <Dropdown.Content align="end" sideOffset={6} className="z-50 min-w-48 rounded-lg border border-border bg-surface p-1 shadow-lg">
                  <div className="px-2 py-1.5 text-xs text-muted">{user?.email}</div>
                  <Dropdown.Separator className="my-1 h-px bg-border" />
                  <Dropdown.Item onSelect={() => navigate("/settings")} className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg outline-none data-[highlighted]:bg-surface-2">
                    <Settings className="h-3.5 w-3.5" /> Settings
                  </Dropdown.Item>
                  <Dropdown.Item onSelect={() => logout().then(() => navigate("/login"))} className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-bad outline-none data-[highlighted]:bg-bad-soft">
                    <LogOut className="h-3.5 w-3.5" /> Sign out
                  </Dropdown.Item>
                </Dropdown.Content>
              </Dropdown.Portal>
            </Dropdown.Root>
          </div>
        </header>
        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-[1400px] px-4 py-6 lg:px-8 lg:py-8">
            <Suspense fallback={<LoadingBlock rows={6} />}>
              <Outlet />
            </Suspense>
          </div>
        </main>
      </div>
    </div>
  );
}

const SEVERITY_DOT: Record<string, string> = { critical: "bg-bad", warning: "bg-warn", success: "bg-good", info: "bg-accent" };

function NotificationsMenu() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { data } = useQuery({ queryKey: ["notifications"], queryFn: () => api<{ items: Notification[]; unread: number }>("/notifications", { query: { limit: 20 } }), refetchInterval: 120000 });
  const markAll = useMutation({ mutationFn: () => api("/notifications/read", { method: "POST", body: {} }), onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }) });
  const markOne = (id: string) => api("/notifications/read", { method: "POST", body: { ids: [id] } }).then(() => qc.invalidateQueries({ queryKey: ["notifications"] }));
  return (
    <Dropdown.Root>
      <Dropdown.Trigger className="relative rounded-md p-2 text-muted hover:bg-surface-2 hover:text-fg" aria-label="Notifications">
        <Bell className="h-4 w-4" />
        {!!data?.unread && <span className="absolute right-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-bad px-1 text-[10px] font-semibold text-white">{data.unread > 99 ? "99+" : data.unread}</span>}
      </Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content align="end" sideOffset={6} className="z-50 w-96 rounded-lg border border-border bg-surface shadow-lg">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="text-sm font-semibold text-fg">Notifications</span>
            {!!data?.unread && (
              <button className="text-xs text-accent hover:underline" onClick={() => markAll.mutate()}>
                Mark all as read
              </button>
            )}
          </div>
          <div className="max-h-[420px] overflow-y-auto">
            {!data?.items.length && <p className="px-4 py-8 text-center text-[13px] text-muted">You're all caught up.</p>}
            {data?.items.map((n) => (
              <Dropdown.Item
                key={n.id}
                onSelect={() => {
                  if (!n.read) markOne(n.id);
                  if (n.link) navigate(n.link);
                }}
                className={cn("flex cursor-pointer gap-3 border-b border-border px-4 py-3 outline-none last:border-0 data-[highlighted]:bg-surface-2", !n.read && "bg-accent-soft/40")}
              >
                <span className={cn("mt-1.5 h-2 w-2 shrink-0 rounded-full", SEVERITY_DOT[n.severity] ?? "bg-accent")} />
                <span className="min-w-0">
                  <span className="block text-[13px] font-medium text-fg">{n.title}</span>
                  {n.body && <span className="line-clamp-2 block text-xs text-muted">{n.body}</span>}
                  <span className="mt-0.5 block text-[11px] text-subtle">
                    {n.severity} · {n.source} · {fmtRelative(n.created_at)}
                  </span>
                </span>
              </Dropdown.Item>
            ))}
          </div>
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  );
}

export function RequireRole({ role, children }: { role: "viewer" | "operator" | "manager" | "admin"; children: ReactNode }) {
  const { can } = useAuth();
  return can(role) ? <>{children}</> : null;
}
