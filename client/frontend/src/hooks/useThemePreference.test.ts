import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useThemePreference } from "./useThemePreference";

let dark = false;
const listeners = new Set<() => void>();

beforeEach(() => {
  localStorage.clear();
  dark = false;
  vi.stubGlobal("matchMedia", (query: string) => ({
    media: query,
    get matches() { return dark; },
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }));
});
afterEach(() => { vi.unstubAllGlobals(); listeners.clear(); });

it("defaults to warm and keeps a chosen theme on <html>", () => {
  const { result, unmount } = renderHook(useThemePreference);
  expect(result.current.theme).toBe("warm");
  expect(document.documentElement.dataset.theme).toBe("warm");
  act(() => result.current.updateTheme("cool"));
  expect(document.documentElement.dataset.theme).toBe("cool");
  unmount();
  expect(document.documentElement.dataset.theme).toBeUndefined();
  expect(renderHook(useThemePreference).result.current.theme).toBe("cool");
});

it("follows the device appearance when set to system", () => {
  localStorage.setItem("harass_bot_theme", "system");
  const { result } = renderHook(useThemePreference);
  expect(result.current.resolvedTheme).toBe("warm");
  act(() => { dark = true; listeners.forEach(listener => listener()); });
  expect(result.current.resolvedTheme).toBe("dark");
  expect(document.documentElement.dataset.theme).toBe("dark");
});

it("ignores an unknown saved value", () => {
  localStorage.setItem("harass_bot_theme", "neon");
  expect(renderHook(useThemePreference).result.current.theme).toBe("warm");
});
