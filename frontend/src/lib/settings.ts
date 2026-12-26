// Choices saved by the backend (backend/data/app_settings.json), so they survive restarts and
// are seen by the CLI tool and the MCP server too.

import { translate } from "./translate";

const API_BASE = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") ?? "";

export interface PriceCheckSetting {
  enabled: boolean;
  /** Where the current value comes from. "environment" cannot be changed from the app. */
  source: "environment" | "settings" | "env_file" | "default";
  locked: boolean;
  risk_note: string;
}

export interface CliSetting {
  provider: string;
  /** "" = no fallback */
  fallback: string;
  /** The model picked for each CLI; a CLI that is missing chooses automatically.
   *  Absent until the server restarts after an update from v1.7. */
  models?: Record<string, string>;
  options: { id: string; label: string; installed: boolean }[];
}

export type UiLanguage = "en" | "tr" | "de" | "fr" | "es" | "pt" | "ru" | "ja" | "ko" | "zh-TW";

export interface AppSettings {
  cli: CliSetting;
  trade_price_check: PriceCheckSetting;
  open_in_app_window: boolean;
  ui_language?: UiLanguage;
}

async function readError(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    return typeof body?.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

export async function getAppSettings(): Promise<AppSettings> {
  const res = await fetch(`${API_BASE}/api/settings`);
  if (!res.ok) throw new Error(await readError(res, translate("err.load_settings")));
  return res.json();
}

export interface CliUsage {
  /** Answered requests of the last 7 days */
  requests: { provider: string; model: string; today: number; week: number }[];
  /** Models whose quota ran out; "estimated" when the CLI did not say when it resets */
  cooldowns: { provider: string; model: string; seconds_left: number; estimated: boolean }[];
  /** When this was read (ms), the moment `seconds_left` counts from */
  loaded_at: number;
}

export interface QuotaGroup {
  name: string;
  limits: { window: string; name: string; remaining: number; resets_at: string | null }[];
  /** The app's models for this CLI draw from this group */
  in_use: boolean;
}

export interface CliQuota {
  /** Empty when the CLI does not report its quota */
  groups: QuotaGroup[];
  /** The CLI does report it, but it could not be read just now */
  unavailable: boolean;
}

/** Below this share of a limit the app warns about it */
export const LOW_QUOTA = 0.2;

export const formatResetTime = (lang: string, at: string | number) =>
  new Date(at).toLocaleString(lang, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

export async function getCliUsage(): Promise<CliUsage> {
  const res = await fetch(`${API_BASE}/api/usage`);
  if (!res.ok) throw new Error(await readError(res, "Could not load the AI usage."));
  return { ...(await res.json()), loaded_at: Date.now() };
}

export async function clearCliUsage(): Promise<void> {
  const res = await fetch(`${API_BASE}/api/usage`, { method: "DELETE" });
  if (!res.ok) throw new Error(await readError(res, "Could not clear the AI usage."));
}

export async function getCliQuota(cli: string): Promise<CliQuota> {
  const res = await fetch(`${API_BASE}/api/usage/quota?cli=${encodeURIComponent(cli)}`);
  if (!res.ok) throw new Error(await readError(res, "Could not load the quota."));
  return res.json();
}

export const GITHUB_REPO_URL = "https://github.com/ariftahab/path-of-assistant";
export const SUPPORT_URL = "https://buymeacoffee.com/ariftahab";

/** The version of the running server; null when it cannot be read */
export async function getAppVersion(): Promise<string | null> {
  try {
    const res = await fetch(`${API_BASE}/api/health`);
    if (!res.ok) return null;
    return ((await res.json()) as { version?: string }).version ?? null;
  } catch {
    return null;
  }
}

async function saveSettings(patch: Record<string, unknown>): Promise<AppSettings> {
  const res = await fetch(`${API_BASE}/api/settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) throw new Error(await readError(res, translate("err.save")));
  return res.json();
}

export const setPriceCheckEnabled = (enabled: boolean) =>
  saveSettings({ trade_price_check_enabled: enabled });

export const setOpenInAppWindow = (enabled: boolean) =>
  saveSettings({ open_in_app_window: enabled });

export const setUiLanguage = (ui_language: UiLanguage) =>
  saveSettings({ ui_language });

export const setCliProvider = (provider: string) => saveSettings({ cli_provider: provider });

export const setCliFallback = (provider: string) =>
  saveSettings({ cli_fallback_provider: provider });

export const setCliModel = (cli: string, model: string) =>
  saveSettings({ cli_model: { cli, model } });
