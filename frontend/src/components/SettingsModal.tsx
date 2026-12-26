"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ExternalLink,
  Github,
  Globe,
  Heart,
  Loader2,
  Settings,
  X,
} from "lucide-react";
import CliModelPicker from "./CliModelPicker";
import CliUsagePanel from "./CliUsagePanel";
import OverlaySettingsPanel from "./OverlaySettingsPanel";
import {
  AppSettings,
  GITHUB_REPO_URL,
  SUPPORT_URL,
  UiLanguage,
  getAppSettings,
  getAppVersion,
  setCliFallback,
  setCliModel,
  setCliProvider,
  setOpenInAppWindow,
  setPriceCheckEnabled,
} from "@/lib/settings";
import { UI_LANGUAGES, useI18n } from "@/lib/i18n";
import { errorText } from "@/lib/translate";

interface SettingsModalProps {
  isOpen: boolean;
  onClose: () => void;
  /** Open at the AI usage panel instead of the top */
  showUsage?: boolean;
}

export default function SettingsModal({ isOpen, onClose, showUsage = false }: SettingsModalProps) {
  const { lang, setLang, t, ts } = useI18n();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [currentVersion, setCurrentVersion] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setError(null);
    getAppSettings()
      .then((s) => {
        if (!cancelled) setSettings(s);
      })
      .catch((err) => {
        if (!cancelled) setError(errorText("err.load_settings", err));
      });
    getAppVersion().then((version) => {
      if (!cancelled) setCurrentVersion(version);
    });
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  const cli = settings?.cli;
  const cliLabel = (id: string) => cli?.options.find((o) => o.id === id)?.label ?? id;

  if (!isOpen) return null;

  const price = settings?.trade_price_check;

  const save = async (change: () => Promise<AppSettings>) => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      setSettings(await change());
    } catch (err) {
      setError(errorText("err.save", err));
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = () => {
    if (price && !price.locked) void save(() => setPriceCheckEnabled(!price.enabled));
  };

  const handleToggleAppWindow = () => {
    if (settings) void save(() => setOpenInAppWindow(!settings.open_in_app_window));
  };

  const handleLanguageChange = async (next: UiLanguage) => {
    setSaving(true);
    setError(null);
    try {
      await setLang(next);
      setSettings((prev) => (prev ? { ...prev, ui_language: next } : prev));
    } catch (err) {
      setError(errorText("err.save", err));
    } finally {
      setSaving(false);
    }
  };

  const cliSelectClass =
    "w-[196px] shrink-0 rounded border border-[#4a2023] bg-[#160b0d] px-2.5 py-1.5 text-xs text-[#f3e9dc] transition hover:border-[#8f2929] focus:border-[#dfba78] focus:outline-none disabled:opacity-50";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm">
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-lg border border-[#4f2428] bg-[#0d0809] shadow-[0_24px_64px_rgba(0,0,0,0.88)]">
        <div className="flex items-center justify-between border-b border-[#2a1618] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <Settings className="h-5 w-5 text-[#dfba78]" />
            <h2 className="font-display text-base font-semibold text-[#f3e9dc]">
              {t("settings.title")}
            </h2>
          </div>
          <button
            onClick={onClose}
            className="rounded p-1.5 text-[#9c8985] transition hover:bg-[#1d1012] hover:text-[#f3e9dc]"
            aria-label={t("settings.close")}
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          {/* Interface Language */}
          <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
            <div className="flex items-center justify-between gap-4">
              <div>
                <label
                  htmlFor="ui-language"
                  className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#f3e9dc]"
                >
                  <Globe className="h-4 w-4 text-[#dfba78]" />
                  {t("settings.language_title")}
                </label>
                <p className="mt-0.5 text-xs text-[#9c8985]">
                  {t("settings.language_desc")}
                </p>
              </div>
              <select
                id="ui-language"
                value={lang}
                disabled={saving}
                onChange={(e) => void handleLanguageChange(e.target.value as UiLanguage)}
                className={cliSelectClass}
              >
                {UI_LANGUAGES.map((opt) => (
                  <option key={opt.id} value={opt.id}>
                    {opt.id === "en" ? opt.nativeLabel : `${opt.nativeLabel} (${opt.englishLabel})`}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-provider" className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.ai_cli_title")}
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.ai_cli_desc")}
                  </p>
                </div>
                <select
                  id="cli-provider"
                  value={cli.provider}
                  disabled={saving}
                  onChange={(e) => void save(() => setCliProvider(e.target.value))}
                  className={cliSelectClass}
                >
                  {cli.options.map((o) => (
                    <option key={o.id} value={o.id} disabled={!o.installed}>
                      {o.installed ? o.label : `${o.label} (${t("settings.not_installed")})`}
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex items-center justify-between gap-4">
                <div>
                  <label htmlFor="cli-fallback" className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.ai_cli_fallback")}
                  </label>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.ai_cli_fallback_desc")}
                  </p>
                </div>
                <select
                  id="cli-fallback"
                  value={cli.fallback}
                  disabled={saving}
                  onChange={(e) => void save(() => setCliFallback(e.target.value))}
                  className={cliSelectClass}
                >
                  <option value="">{t("settings.ai_cli_none")}</option>
                  {cli.options
                    .filter((o) => o.id !== cli.provider)
                    .map((o) => (
                      <option key={o.id} value={o.id} disabled={!o.installed}>
                        {o.installed ? o.label : `${o.label} (${t("settings.not_installed")})`}
                      </option>
                    ))}
                </select>
              </div>
              {(cli.provider === "claude" || cli.fallback === "claude") && (
                <p className="text-[11px] leading-relaxed text-[#e9cf94]">
                  {t("settings.claude_terms")}
                </p>
              )}
            </div>
          )}

          {cli && (
            <div className="space-y-3 rounded border border-[#3a1e20] bg-[#090607] p-4">
              {[cli.provider, cli.fallback].filter(Boolean).map((id) => (
                <CliModelPicker
                  key={id}
                  cli={id}
                  cliLabel={cliLabel(id)}
                  selected={cli.models?.[id] ?? ""}
                  disabled={saving}
                  onSelect={(model) => void save(() => setCliModel(id, model))}
                />
              ))}
            </div>
          )}

          {cli && (
            <CliUsagePanel
              clis={[cli.provider, cli.fallback].filter(Boolean).map((id) => ({ id, label: cliLabel(id) }))}
              labelOf={cliLabel}
              scrollIntoView={showUsage}
            />
          )}

          {!settings && !error && (
            <div className="flex items-center gap-2 text-xs text-[#9c8985]">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t("settings.loading")}
            </div>
          )}

          {price && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">{t("settings.price_title")}</div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.price_desc")}
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={price.enabled}
                  aria-label={t("settings.price_title")}
                  onClick={handleToggle}
                  disabled={price.locked || saving}
                  className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-50 ${
                    price.enabled
                      ? "border-[#dfba78] bg-[#6e4a1f]"
                      : "border-[#4a2225] bg-[#190e10]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 rounded-full bg-[#f3dca4] transition-all ${
                      price.enabled ? "left-[22px]" : "left-0.5"
                    }`}
                    style={{ height: 18, width: 18 }}
                  />
                </button>
              </div>

              <div className="mt-3 flex gap-2 rounded border border-[#7a5a1e]/60 bg-[#1c1508] px-3 py-2.5 text-xs leading-relaxed text-[#e9cf94]">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[#dfba78]" />
                <div>
                  <span className="font-semibold">{t("settings.risk")} </span>
                  {ts(price.risk_note)}
                </div>
              </div>

              <p className="mt-2.5 text-[11px] text-[#8a7672]">
                {price.locked
                  ? t("settings.price_locked")
                  : price.enabled
                  ? t("settings.currently_on")
                  : t("settings.currently_off")}
              </p>
            </div>
          )}

          {settings && (
            <div className="rounded border border-[#3a1e20] bg-[#090607] p-4">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <div className="text-sm font-semibold text-[#f3e9dc]">
                    {t("settings.window_label")}
                  </div>
                  <p className="mt-0.5 text-xs text-[#9c8985]">
                    {t("settings.window_desc")}
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.open_in_app_window}
                  aria-label={t("settings.window_label")}
                  onClick={handleToggleAppWindow}
                  disabled={saving}
                  className={`relative mt-0.5 h-6 w-11 shrink-0 rounded-full border transition disabled:cursor-not-allowed disabled:opacity-50 ${
                    settings.open_in_app_window
                      ? "border-[#dfba78] bg-[#6e4a1f]"
                      : "border-[#4a2225] bg-[#190e10]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 rounded-full bg-[#f3dca4] transition-all ${
                      settings.open_in_app_window ? "left-[22px]" : "left-0.5"
                    }`}
                    style={{ height: 18, width: 18 }}
                  />
                </button>
              </div>
            </div>
          )}

          <OverlaySettingsPanel />

          {error && (
            <div className="rounded border border-[#8f2929]/60 bg-[#240d0f] px-3 py-2 text-xs text-[#f2a7a7]">
              {error}
            </div>
          )}
        </div>

        <div className="space-y-2 border-t border-[#2a1618] px-5 py-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
              <span className="text-[#9c8985]">
                Path of Assistant{currentVersion ? ` v${currentVersion}` : ""}
              </span>
            </div>

            <div className="flex shrink-0 items-center gap-3">
              <a
                href={SUPPORT_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border border-[#b58a42]/80 bg-gradient-to-b from-[#24170c] to-[#150d07] px-3 py-1 text-xs font-semibold text-[#f2d291] transition hover:border-[#ebd094] hover:text-[#fff0c9]"
              >
                <Heart className="h-3.5 w-3.5 shrink-0 text-[#dfba78]" />
                {t("common.support")}
              </a>
              <a
                href={GITHUB_REPO_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 text-xs font-medium text-[#dfba78] transition hover:text-[#f3dca4]"
              >
                <Github className="h-3.5 w-3.5" />
                GitHub
                <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
