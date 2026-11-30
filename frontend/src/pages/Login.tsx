import { Bot, ShieldCheck, Workflow } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { useAuth } from "@/lib/auth";

export function LoginPage() {
  const { needsSetup, login, setup } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (needsSetup) await setup(email, fullName, password);
      else await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <div className="hidden flex-col justify-between border-r border-border bg-surface p-10 lg:flex">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-accent font-bold text-accent-fg">N</div>
          <span className="text-base font-semibold">Nexus AI</span>
        </div>
        <div className="max-w-md space-y-6">
          <h2 className="text-2xl font-semibold tracking-tight">AI agents and automated workflows, working together under human control.</h2>
          <ul className="space-y-4 text-sm text-muted">
            <li className="flex gap-3">
              <Bot className="h-5 w-5 shrink-0 text-accent" /> Agents that analyse emails, documents and operational data with tools and knowledge.
            </li>
            <li className="flex gap-3">
              <Workflow className="h-5 w-5 shrink-0 text-accent" /> n8n executes the workflows; Nexus manages, triggers and monitors them.
            </li>
            <li className="flex gap-3">
              <ShieldCheck className="h-5 w-5 shrink-0 text-accent" /> Sensitive actions wait for human approval before anything happens.
            </li>
          </ul>
        </div>
        <p className="text-xs text-subtle">Business Automation & Intelligence Platform</p>
      </div>
      <div className="flex items-center justify-center p-6">
        <form onSubmit={submit} className="w-full max-w-sm space-y-5">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">{needsSetup ? "Create the administrator account" : "Sign in"}</h1>
            <p className="mt-1 text-sm text-muted">{needsSetup ? "This is the first launch. The first account becomes the administrator." : "Welcome back to Nexus AI."}</p>
          </div>
          {needsSetup && (
            <Field label="Full name">
              <Input value={fullName} onChange={(e) => setFullName(e.target.value)} required autoComplete="name" />
            </Field>
          )}
          <Field label="Email">
            <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" autoFocus />
          </Field>
          <Field label="Password" hint={needsSetup ? "At least 10 characters." : undefined}>
            <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={needsSetup ? 10 : 1} autoComplete={needsSetup ? "new-password" : "current-password"} />
          </Field>
          {error && <p className="rounded-md bg-bad-soft px-3 py-2 text-[13px] text-bad">{error}</p>}
          <Button type="submit" variant="primary" className="w-full justify-center" loading={busy}>
            {needsSetup ? "Create account" : "Sign in"}
          </Button>
        </form>
      </div>
    </div>
  );
}
