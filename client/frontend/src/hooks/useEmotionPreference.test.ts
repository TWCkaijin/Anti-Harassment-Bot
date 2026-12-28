import { act, renderHook } from "@testing-library/react";
import { beforeEach, expect, it } from "vitest";
import { useEmotionPreference } from "./useEmotionPreference";
beforeEach(() => localStorage.clear());
it("shows emotions by default and persists an explicit opt-out", () => {
  const { result, unmount } = renderHook(useEmotionPreference);
  expect(result.current.showEmotions).toBe(true);
  act(() => result.current.updateShowEmotions(false));
  unmount();
  expect(renderHook(useEmotionPreference).result.current.showEmotions).toBe(false);
  act(() => localStorage.setItem("harass_bot_show_emotions", "true"));
  expect(renderHook(useEmotionPreference).result.current.showEmotions).toBe(true);
});
