"use client";

import { useCallback, useEffect, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  createKiteSession,
  disconnectKiteSession,
  getKiteLoginUrl,
  getKiteStatus,
  getTelegramStatus,
  pollTelegramCommands,
  saveKiteCredentials,
  saveTelegramSettings,
  sendTelegramDailyReport,
  sendTelegramTest,
} from "@/lib/api";
import { errorMessage } from "@/lib/utils";
import { statusColors } from "@/lib/status-colors";
import { toast } from "sonner";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  Loader2,
  LogOut,
  Send,
} from "lucide-react";

type KiteStatus = {
  configured?: boolean;
  has_api_key?: boolean;
  has_api_secret?: boolean;
  has_client_id?: boolean;
  masked_api_key?: string | null;
  masked_client_id?: string | null;
  token_active?: boolean;
  token_date?: string | null;
  user_name?: string | null;
  token_error?: string | null;
};

type TelegramStatus = {
  configured: boolean;
  enabled: boolean;
  commands_enabled?: boolean;
  supported_commands?: Array<{ command: string; description: string }>;
  bot_runtime?: {
    running?: boolean;
    last_command?: string | null;
    last_command_at_ist?: string | null;
    commands_handled?: number;
  };
  masked_bot_token?: string | null;
  masked_chat_id?: string | null;
};

export function BrokerAndAlertsSettings() {
  const [kiteStatus, setKiteStatus] = useState<KiteStatus | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<TelegramStatus | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [connectingKite, setConnectingKite] = useState(false);
  const [kiteRequestToken, setKiteRequestToken] = useState("");
  const [showKiteCreds, setShowKiteCreds] = useState(false);
  const [kiteApiKeyInput, setKiteApiKeyInput] = useState("");
  const [kiteApiSecretInput, setKiteApiSecretInput] = useState("");
  const [kiteClientIdInput, setKiteClientIdInput] = useState("");
  const [savingKiteCreds, setSavingKiteCreds] = useState(false);

  const [botToken, setBotToken] = useState("");
  const [chatId, setChatId] = useState("");
  const [savingTelegram, setSavingTelegram] = useState(false);
  const [sendingTelegram, setSendingTelegram] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    const [kRes, tRes] = await Promise.allSettled([
      getKiteStatus() as Promise<KiteStatus>,
      getTelegramStatus() as Promise<TelegramStatus>,
    ]);
    const errs: string[] = [];
    if (kRes.status === "fulfilled") setKiteStatus(kRes.value);
    else errs.push(`Kite: ${errorMessage(kRes.reason, "unavailable")}`);
    if (tRes.status === "fulfilled") setTelegramStatus(tRes.value);
    else errs.push(`Telegram: ${errorMessage(tRes.reason, "unavailable")}`);
    if (errs.length) setLoadError(errs.join(" · "));
    setLoading(false);
  }, []);

  useEffect(() => {
    const params = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const reqToken = params?.get("request_token") || "";
    if (reqToken && params) {
      params.delete("request_token");
      params.delete("action");
      params.delete("status");
      params.delete("type");
      const qs = params.toString();
      window.history.replaceState({}, "", `${window.location.pathname}${qs ? `?${qs}` : ""}${window.location.hash}`);
      setConnectingKite(true);
      createKiteSession({ request_token: reqToken })
        .then(() => toast.success("Zerodha Kite connected."))
        .catch((e: unknown) => toast.error(errorMessage(e, "Zerodha Kite OAuth exchange failed")))
        .finally(() => {
          setConnectingKite(false);
          void load();
        });
      return;
    }
    void load();
  }, [load]);

  const startKiteOAuth = async () => {
    setConnectingKite(true);
    try {
      const res = (await getKiteLoginUrl()) as { login_url: string };
      if (!res?.login_url || !res.login_url.startsWith("https://")) {
        throw new Error("Invalid Kite login URL received");
      }
      window.location.href = res.login_url;
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to start Zerodha Kite login"));
      setConnectingKite(false);
    }
  };

  const exchangeManualKiteToken = async () => {
    if (!kiteRequestToken.trim()) {
      toast.error("Paste request_token or full redirect URL first");
      return;
    }
    setConnectingKite(true);
    try {
      await createKiteSession({ request_token: kiteRequestToken.trim() });
      setKiteRequestToken("");
      toast.success("Zerodha Kite session active (read-only)");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to activate Zerodha Kite session"));
    } finally {
      setConnectingKite(false);
    }
  };

  const disconnectKite = async () => {
    setConnectingKite(true);
    try {
      await disconnectKiteSession();
      toast.success("Zerodha Kite session disconnected");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to disconnect Kite session"));
    } finally {
      setConnectingKite(false);
    }
  };

  const saveKiteCredsForm = async () => {
    if (!kiteApiKeyInput.trim() && !kiteApiSecretInput.trim() && !kiteClientIdInput.trim()) {
      toast.error("Enter at least one Kite field to save");
      return;
    }
    setSavingKiteCreds(true);
    try {
      await saveKiteCredentials({
        ...(kiteApiKeyInput.trim() ? { api_key: kiteApiKeyInput.trim() } : {}),
        ...(kiteApiSecretInput.trim() ? { api_secret: kiteApiSecretInput.trim() } : {}),
        ...(kiteClientIdInput.trim() ? { user_id: kiteClientIdInput.trim().toUpperCase() } : {}),
      });
      setKiteApiKeyInput("");
      setKiteApiSecretInput("");
      setKiteClientIdInput("");
      setShowKiteCreds(false);
      toast.success("Zerodha Kite credentials saved");
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to save Kite credentials"));
    } finally {
      setSavingKiteCreds(false);
    }
  };

  const saveTelegram = async () => {
    const token = botToken.trim();
    const cid = chatId.trim();
    if (!token || !cid) {
      toast.error("Enter both Telegram bot token and chat ID");
      return;
    }
    setSavingTelegram(true);
    try {
      const result = (await saveTelegramSettings({
        bot_token: token,
        chat_id: cid,
        enabled: true,
      })) as TelegramStatus;
      setTelegramStatus(result);
      setBotToken("");
      setChatId("");
      toast.success("Telegram settings saved");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to save Telegram settings"));
    } finally {
      setSavingTelegram(false);
    }
  };

  const testTelegram = async () => {
    setSendingTelegram(true);
    try {
      await sendTelegramTest("AquaPro Telegram notifications are connected.");
      toast.success("Telegram test sent");
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to send Telegram test"));
    } finally {
      setSendingTelegram(false);
    }
  };

  const pollTelegramNow = async () => {
    setSendingTelegram(true);
    try {
      const res = (await pollTelegramCommands()) as { status?: string; processed?: number; replies_sent?: number };
      toast.success(`Checked Telegram bot (${res.replies_sent ?? 0} reply sent)`);
      await load();
    } catch (e: unknown) {
      toast.error(errorMessage(e, "Failed to poll Telegram commands"));
    } finally {
      setSendingTelegram(false);
    }
  };

  return (
    <div id="integrations" className="space-y-3">
      {loadError && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-300 flex flex-wrap items-center justify-between gap-2">
          <span>{loadError}</span>
          <Button size="sm" variant="outline" className="h-7 text-xs" onClick={() => void load()} disabled={loading}>
            Retry
          </Button>
        </div>
      )}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
      {/* Zerodha Kite OAuth & Credentials */}
      <Card className={kiteStatus?.token_active ? "border-emerald-500/30" : ""}>
        <CardHeader className="pb-2">
          <CardTitle className="text-base flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-2">
              {kiteStatus?.token_active ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-500" />
              ) : (
                <AlertTriangle className="h-4 w-4 text-amber-500" />
              )}
              Zerodha Kite (Read-Only)
            </span>
            <Badge variant="outline" className={statusColors.orange}>
              {kiteStatus?.token_active ? "CONNECTED" : "INACTIVE"}
            </Badge>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-xs">
          <p className="text-muted-foreground">
            {kiteStatus?.token_active
              ? `Client ${kiteStatus.masked_client_id || "verified"}${kiteStatus.user_name ? ` · ${kiteStatus.user_name}` : ""} · Valid ${kiteStatus.token_date || "today"}`
              : kiteStatus?.configured
                ? kiteStatus.token_error || "Complete daily Kite OAuth login to sync holdings."
                : "Save KITE_API_KEY, KITE_API_SECRET & ZERODHA_CLIENT_ID below or in .env."}
          </p>

          <div className="flex flex-wrap gap-2">
            {kiteStatus?.configured && (
              <Button
                size="sm"
                variant={kiteStatus.token_active ? "outline" : "default"}
                onClick={startKiteOAuth}
                disabled={connectingKite}
              >
                {connectingKite ? <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> : <ExternalLink className="h-3.5 w-3.5 mr-1" />}
                {kiteStatus.token_active ? "Reconnect" : "Connect Kite"}
              </Button>
            )}
            {kiteStatus?.token_active && (
              <Button size="sm" variant="ghost" onClick={disconnectKite} disabled={connectingKite} title="Disconnect Kite session">
                <LogOut className="h-3.5 w-3.5" />
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={() => setShowKiteCreds((v) => !v)}>
              <KeyRound className="h-3.5 w-3.5 mr-1" />
              Credentials
            </Button>
          </div>

          {kiteStatus?.configured && !kiteStatus?.token_active && (
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <Input
                aria-label="Kite request_token or redirect URL"
                placeholder="Optional: paste request_token or redirect URL"
                value={kiteRequestToken}
                onChange={(e) => setKiteRequestToken(e.target.value)}
                className="h-8 text-xs flex-1 min-w-44"
              />
              <Button size="sm" variant="outline" onClick={exchangeManualKiteToken} disabled={connectingKite || !kiteRequestToken.trim()}>
                Activate
              </Button>
            </div>
          )}

          {showKiteCreds && (
            <div className="grid sm:grid-cols-3 gap-2 pt-2 border-t">
              <Input
                placeholder={kiteStatus?.has_api_key ? `API Key (${kiteStatus.masked_api_key})` : "KITE_API_KEY"}
                value={kiteApiKeyInput}
                onChange={(e) => setKiteApiKeyInput(e.target.value)}
                className="h-8 text-xs"
              />
              <Input
                placeholder={kiteStatus?.has_api_secret ? "API Secret (saved)" : "KITE_API_SECRET"}
                type="password"
                value={kiteApiSecretInput}
                onChange={(e) => setKiteApiSecretInput(e.target.value)}
                className="h-8 text-xs"
              />
              <div className="flex gap-2">
                <Input
                  placeholder={kiteStatus?.has_client_id ? `Client (${kiteStatus.masked_client_id})` : "ZERODHA_CLIENT_ID"}
                  value={kiteClientIdInput}
                  onChange={(e) => setKiteClientIdInput(e.target.value.toUpperCase())}
                  className="h-8 text-xs"
                />
                <Button size="sm" onClick={saveKiteCredsForm} disabled={savingKiteCreds}>
                  {savingKiteCreds ? <Loader2 className="h-3 w-3 animate-spin" /> : "Save"}
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Telegram Notifications & Two-Way Bot */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base flex flex-wrap items-center justify-between gap-2">
            <span className="flex flex-wrap items-center gap-2">
              <Send className="h-4 w-4 text-primary" /> Telegram Notifications &amp; Bot
              {telegramStatus?.commands_enabled && (
                <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-600 dark:text-emerald-400">
                  {telegramStatus.bot_runtime?.running ? "BOT LIVE" : "COMMANDS READY"}
                </Badge>
              )}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              {telegramStatus?.configured && (
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={async () => {
                      setSendingTelegram(true);
                      try {
                        await sendTelegramDailyReport();
                        toast.success("Sent 4:05 PM Race Report to Telegram");
                      } catch (e: unknown) {
                        toast.error(errorMessage(e, "Failed to send daily report"));
                      } finally {
                        setSendingTelegram(false);
                      }
                    }}
                    disabled={sendingTelegram}
                    title="Send full Portfolio + Strategy Race digest now"
                  >
                    Daily Report
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={pollTelegramNow}
                    disabled={sendingTelegram}
                    title="Check authorized bot commands immediately"
                  >
                    Check Bot
                  </Button>
                </>
              )}
              <Button
                variant="outline"
                size="sm"
                onClick={testTelegram}
                disabled={!telegramStatus?.configured || sendingTelegram}
              >
                {sendingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Send className="h-3 w-3 mr-1" />}
                Test
              </Button>
            </div>
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-xs">
          <p className="text-muted-foreground">
            {telegramStatus?.configured
              ? `Configured: Bot ${telegramStatus.masked_bot_token || "saved"} · Chat ${telegramStatus.masked_chat_id || "saved"}${telegramStatus.bot_runtime?.last_command ? ` · Last: ${telegramStatus.bot_runtime.last_command}` : ""}`
              : "Save your Telegram bot token and chat ID for alerts + remote bot commands."}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {(telegramStatus?.supported_commands || [
              { command: "/status", description: "System status" },
              { command: "/positions", description: "Portfolio P&L" },
              { command: "/leaderboard", description: "Strategy race" },
              { command: "/report", description: "Full digest" },
              { command: "/kill", description: "Emergency pause Auto-Sell" },
              { command: "/resume", description: "Re-enable Auto-Sell" },
            ]).map((c) => (
              <span
                key={c.command}
                title={c.description}
                className="inline-flex items-center rounded border bg-muted/40 px-1.5 py-0.5 font-mono text-[10px]"
              >
                {c.command}
              </span>
            ))}
          </div>
          <div className="grid sm:grid-cols-[1fr_1fr_auto] gap-2 items-end">
            <Input
              aria-label="Telegram Bot Token"
              placeholder={telegramStatus?.configured ? "New bot token (required to update)" : "TELEGRAM_BOT_TOKEN"}
              type="password"
              value={botToken}
              onChange={(e) => setBotToken(e.target.value)}
              className="h-8 text-xs"
            />
            <Input
              aria-label="Telegram Chat ID"
              placeholder={telegramStatus?.configured ? "New chat ID (required to update)" : "TELEGRAM_CHAT_ID"}
              value={chatId}
              onChange={(e) => setChatId(e.target.value)}
              className="h-8 text-xs"
            />
            <Button size="sm" onClick={saveTelegram} disabled={savingTelegram || !botToken.trim() || !chatId.trim()}>
              {savingTelegram ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : null}
              {telegramStatus?.configured ? "Update" : "Save"}
            </Button>
          </div>
        </CardContent>
      </Card>
      </div>
    </div>
  );
}
