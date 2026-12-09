import { usePersistentPreference } from "./usePersistentPreference";

// Shown by default; only an explicit "false" saved by the person hides the tags.
const parseShowEmotions = (saved: string | null) => saved !== "false";

export function useEmotionPreference() {
  const [showEmotions, updateShowEmotions, preferenceSaveFailed] = usePersistentPreference("harass_bot_show_emotions", parseShowEmotions);
  return { showEmotions, updateShowEmotions, preferenceSaveFailed };
}
