import MaterialIcon from "./MaterialIcon";

export default function HideOptionsButton({ onHide, label = "隱藏選項" }: { onHide: () => void; label?: string }) {
  return <button type="button" onClick={onHide} className="relative inline-flex min-h-9 shrink-0 items-center justify-center gap-1 rounded-md border border-outline/10 bg-on-surface/[0.045] px-2 text-xs font-medium text-on-surface/60 transition-colors after:absolute after:-inset-y-1 after:inset-x-0 hover:bg-on-surface/[0.075] hover:text-on-surface/75 active:bg-on-surface/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary">
    <MaterialIcon icon="expand_less" size={16} />
    {label}
  </button>;
}
