"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { login } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Loader2, LockKeyhole, TrendingUp } from "lucide-react";
import { toast } from "sonner";

export default function LoginPage() {
  const router = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!password) return;
    setSubmitting(true);
    try {
      await login(username.trim() ? { username: username.trim(), password } : { secret: password });
      setUsername("");
      setPassword("");
      router.replace("/");
      router.refresh();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "";
      if (
        msg.includes("Cannot connect to backend") ||
        msg.includes("timed out") ||
        /^API error: 5\d\d\b/.test(msg)
      ) {
        toast.error(msg);
      } else {
        toast.error("Sign-in failed. Check your credentials and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center p-4 bg-background font-mono">
      <Card className="w-full max-w-sm border-border/80 py-4 gap-3">
        <CardHeader className="space-y-1.5 px-4">
          <div className="flex items-center gap-2">
            <div className="flex h-6 w-6 items-center justify-center rounded bg-primary" aria-hidden="true">
              <TrendingUp className="h-3.5 w-3.5 text-primary-foreground" />
            </div>
            <span className="font-bold text-sm tracking-tight">
              AQUA<span className="text-primary">PRO</span>
            </span>
            <span className="ml-auto text-[9px] uppercase tracking-widest text-muted-foreground border border-border px-1.5 py-0.5 rounded-sm">
              TERMINAL
            </span>
          </div>
          <CardTitle className="flex items-center gap-1.5 text-xs uppercase tracking-wider pt-1">
            <LockKeyhole className="h-3.5 w-3.5 text-primary" /> Authenticate Session
          </CardTitle>
          <CardDescription className="text-[11px]">
            Enter workspace credentials or access secret.
          </CardDescription>
        </CardHeader>
        <CardContent className="px-4">
          <form className="space-y-2.5" onSubmit={submit}>
            <Input
              type="text"
              autoComplete="username"
              placeholder="Username (optional)"
              className="h-8 text-xs font-mono"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              disabled={submitting}
            />
            <Input
              autoFocus
              type="password"
              autoComplete="current-password"
              placeholder="Password or access secret"
              className="h-8 text-xs font-mono"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              disabled={submitting}
            />
            <Button
              className="w-full h-8 text-xs font-mono uppercase tracking-wider font-semibold disabled:opacity-65"
              type="submit"
              disabled={submitting || !password}
            >
              {submitting && <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />}
              Sign In
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
