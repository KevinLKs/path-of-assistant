"use client";

import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Download, Loader2, RefreshCw } from "lucide-react";
import { checkForUpdates, getAppVersion, restartApp, runAppUpdate, waitForServerRestart } from "@/lib/settings";
import { useI18n } from "@/lib/i18n";
import { errorText } from "@/lib/translate";

type Phase = "idle" | "checking" | "up_to_date" | "available" | "restart_pending" | "updating" | "restarting";

/**
 * Manual update from this fork's GitHub releases. Nothing is requested until the user clicks:
 * the first click only looks for a release, the second one installs it and restarts the app.
 */
export default function UpdateButton({ className = "px-3 py-1" }: { className?: string }) {
  const { t, ts } = useI18n();
  const [phase, setPhase] = useState<Phase>("idle");
  const [latest, setLatest] = useState<string | null>(null);
  const [note, setNote] = useState<{ text: string; failed: boolean } | null>(null);
  const resetTimer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(resetTimer.current), []);

  const fail = (text: string, next: Phase = "idle") => {
    setPhase(next);
    setNote({ text, failed: true });
  };

  const check = async () => {
    setPhase("checking");
    try {
      const status = await checkForUpdates();
      setLatest(status.latest);
      if (status.state === "update_available") setPhase("available");
      else if (status.state === "restart_pending") setPhase("restart_pending");
      else if (status.state === "up_to_date") {
        setPhase("up_to_date");
        resetTimer.current = window.setTimeout(() => setPhase("idle"), 5000);
      } else fail(ts(status.message ?? "Could not check for updates."));
    } catch (err) {
      fail(errorText("err.update", err));
    }
  };

  const restart = async () => {
    setPhase("restarting");
    setNote({ text: t("settings.restart_reload"), failed: false });
    try {
      const previous = await getAppVersion();
      const { target_version } = await restartApp();
      if (await waitForServerRestart(previous, target_version)) {
        window.location.reload();
        return;
      }
      fail(t("settings.restart_timeout"), "restart_pending");
    } catch (err) {
      fail(errorText("err.restart", err), "restart_pending");
    }
  };

  const install = async () => {
    setPhase("updating");
    try {
      const result = await runAppUpdate();
      if (result.status !== "updated") {
        fail(ts(result.message));
      } else if (result.warnings.length > 0) {
        fail(result.warnings.map((w) => ts(w)).join(" "), "restart_pending");
      } else {
        await restart();
      }
    } catch (err) {
      fail(errorText("err.update", err));
    }
  };

  const busy = phase === "checking" || phase === "updating" || phase === "restarting";
  const onClick = () => {
    if (busy) return;
    window.clearTimeout(resetTimer.current);
    setNote(null);
    if (phase === "available") void install();
    else if (phase === "restart_pending") void restart();
    else void check();
  };

  const label = {
    idle: t("settings.update"),
    checking: t("settings.checking"),
    up_to_date: t("settings.up_to_date"),
    available: `${t("settings.update")} → v${latest}`,
    restart_pending: t("settings.restart"),
    updating: t("settings.updating"),
    restarting: t("settings.restarting"),
  }[phase];
  const Icon = busy ? Loader2 : phase === "available" ? Download : phase === "up_to_date" ? CheckCircle2 : RefreshCw;

  return (
    <span className="relative inline-flex shrink-0">
      <button
        type="button"
        onClick={onClick}
        disabled={busy}
        title={phase === "idle" ? t("settings.check_updates") : label}
        className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border border-[#b58a42]/80 bg-gradient-to-b from-[#24170c] to-[#150d07] text-xs font-semibold text-[#f2d291] transition hover:border-[#ebd094] hover:text-[#fff0c9] disabled:cursor-wait disabled:opacity-80 ${className}`}
      >
        <Icon className={`h-3.5 w-3.5 shrink-0 text-[#dfba78] ${busy ? "animate-spin" : ""}`} />
        <span>{label}</span>
      </button>
      {note && (
        <span
          role="status"
          className={`fixed bottom-4 left-1/2 z-[100] w-max max-w-[min(90vw,28rem)] -translate-x-1/2 rounded border px-3 py-2 text-left text-xs font-normal leading-relaxed shadow-lg ${
            note.failed
              ? "border-[#8f2929]/80 bg-[#240d0f] text-[#f2a7a7]"
              : "border-[#b58a42]/60 bg-[#1c1508] text-[#e9cf94]"
          }`}
        >
          {note.text}
          {note.failed && (
            <button type="button" onClick={() => setNote(null)} aria-label={t("settings.close")} className="ml-3 hover:text-white">
              ✕
            </button>
          )}
        </span>
      )}
    </span>
  );
}
