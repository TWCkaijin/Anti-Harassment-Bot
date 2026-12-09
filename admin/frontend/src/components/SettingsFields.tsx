import type { ReactNode } from "react";
import { MaterialIcon } from "@rag/shared/chat-ui";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="text-xs font-semibold text-on-surface/60">{label}</span>
      {children}
    </label>
  );
}

export function Toggle({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="flex items-center justify-between gap-4 rounded-lg border border-outline/10 bg-surface-container-low px-3 py-3 text-sm font-semibold">
      <span>{label}</span>
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="h-5 w-5 accent-primary"
      />
    </label>
  );
}

/** One clearly bounded settings group: icon, title, short purpose, then its controls. */
export function SettingsSection({
  id,
  icon,
  title,
  description,
  children,
}: {
  id: string;
  icon: string;
  title: string;
  description?: string;
  children: ReactNode;
}) {
  const headingId = `${id}-heading`;
  return (
    <section
      id={id}
      aria-labelledby={headingId}
      className="scroll-mt-20 rounded-2xl border border-outline/15 bg-white p-5 shadow-sm sm:p-6"
    >
      <header className="mb-5 flex items-start gap-3 border-b border-outline/10 pb-4">
        <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
          <MaterialIcon icon={icon} size={22} />
        </span>
        <div className="min-w-0">
          <h4 id={headingId} tabIndex={-1} className="text-base font-bold text-on-surface outline-none">{title}</h4>
          {description && <p className="mt-0.5 text-xs leading-relaxed text-on-surface/60">{description}</p>}
        </div>
      </header>
      <div className="space-y-4">{children}</div>
    </section>
  );
}
