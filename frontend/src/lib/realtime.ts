import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { getAccessToken, onTokenChange } from "./api";

type Message = { kind: string; data: Record<string, unknown> };

/** Which cached queries each realtime message invalidates. */
const INVALIDATE: Record<string, string[][]> = {
  run: [["runs"], ["run"], ["agents"], ["dashboard"]],
  run_step: [["run"]],
  execution: [["executions"], ["execution"], ["workflows"], ["dashboard"]],
  workflows: [["workflows"], ["connection"]],
  approval: [["approvals"], ["approval"], ["dashboard"]],
  document: [["documents"], ["document"], ["dashboard"]],
  knowledge: [["knowledge"]],
  notification: [["notifications"]],
  event: [["dashboard"], ["events"]],
};

const EVENT_INVALIDATE: Record<string, string[][]> = {
  "email.received": [["emails"]],
  "email.analyzed": [["emails"], ["email"]],
  "task.created": [["tasks"]],
  "approval.requested": [["approvals"]],
  "report.generated": [["reports"], ["report"]],
  "document.processed": [["documents"], ["document"]],
  "document.reviewed": [["documents"], ["document"], ["approvals"], ["approval"]],
  "approval.decided": [["approvals"], ["approval"], ["documents"], ["document"]],
  "workflow_execution.failed": [["executions"], ["workflows"]],
  "agent_run.completed": [["runs"], ["run"], ["emails"], ["email"], ["reports"], ["report"]],
  "agent_run.failed": [["runs"], ["run"], ["emails"], ["email"]],
};

export type RealtimeStatus = "connecting" | "live" | "offline";

/** One WebSocket per session; reconnects with backoff and keeps React Query caches fresh. */
export function useRealtime(): RealtimeStatus {
  const qc = useQueryClient();
  const [status, setStatus] = useState<RealtimeStatus>("connecting");
  const wsRef = useRef<WebSocket | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const attempt = useRef(0);

  useEffect(() => {
    let closed = false;
    let ping: number | undefined;

    const connect = () => {
      const token = getAccessToken();
      if (!token || closed) return;
      const proto = window.location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${window.location.host}/api/v1/ws?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;
      setStatus("connecting");
      ws.onopen = () => {
        attempt.current = 0;
        setStatus("live");
        ping = window.setInterval(() => ws.readyState === WebSocket.OPEN && ws.send("ping"), 25000);
      };
      ws.onmessage = (e) => {
        let msg: Message;
        try {
          msg = JSON.parse(e.data);
        } catch {
          return;
        }
        (INVALIDATE[msg.kind] ?? []).forEach((key) => qc.invalidateQueries({ queryKey: key }));
        if (msg.kind === "event") (EVENT_INVALIDATE[String(msg.data.type)] ?? []).forEach((key) => qc.invalidateQueries({ queryKey: key }));
        if (msg.kind === "notification") {
          const sev = String(msg.data.severity ?? "info");
          const fn = sev === "critical" ? toast.error : sev === "warning" ? toast.warning : sev === "success" ? toast.success : toast.info;
          fn(String(msg.data.title ?? "Notification"), { description: String(msg.data.body ?? "").slice(0, 160) || undefined });
        }
      };
      ws.onclose = () => {
        window.clearInterval(ping);
        setStatus("offline");
        if (closed) return;
        attempt.current += 1;
        // Token may have expired: the API client refreshes on the next request; retry with backoff.
        timer.current = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** attempt.current));
      };
    };

    connect();
    const unsub = onTokenChange((t) => {
      if (t && wsRef.current?.readyState !== WebSocket.OPEN) connect();
    });
    return () => {
      closed = true;
      unsub();
      window.clearTimeout(timer.current);
      window.clearInterval(ping);
      wsRef.current?.close();
    };
  }, [qc]);

  return status;
}
