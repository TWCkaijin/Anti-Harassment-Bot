import { useLayoutEffect, useSyncExternalStore } from "react";
import { usePersistentPreference } from "./usePersistentPreference";

export const THEMES = ["warm", "cool", "dark", "system"] as const;
export type Theme = (typeof THEMES)[number];
export type ResolvedTheme = Exclude<Theme, "system">;

const DARK_QUERY = "(prefers-color-scheme: dark)";
const parseTheme = (saved: string | null): Theme => THEMES.find(theme => theme === saved) ?? "warm";

function subscribe(onChange: () => void) {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(DARK_QUERY);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

const prefersDark = () => typeof window.matchMedia === "function" && window.matchMedia(DARK_QUERY).matches;

/** Color theme kept on <html data-theme>; "system" follows the device's light/dark setting. */
export function useThemePreference() {
  const [theme, updateTheme, themeSaveFailed] = usePersistentPreference("harass_bot_theme", parseTheme);
  const systemDark = useSyncExternalStore(subscribe, prefersDark, () => false);
  const resolved: ResolvedTheme = theme === "system" ? (systemDark ? "dark" : "warm") : theme;

  useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = resolved;
    const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    const previous = meta?.content;
    if (meta) meta.content = getComputedStyle(root).getPropertyValue("--color-background").trim() || previous || "";
    return () => {
      delete root.dataset.theme;
      if (meta && previous !== undefined) meta.content = previous;
    };
  }, [resolved]);

  return { theme, resolvedTheme: resolved, updateTheme, themeSaveFailed };
}
