/** Per-row actions for a corpus source, and the side panel that shows one source. */
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { MaterialIcon } from "@rag/shared/chat-ui";

export type SourceAction = "view" | "download" | "replace" | "delete";

const ACTIONS: Array<{ id: SourceAction; label: string; icon: string; danger?: boolean }> = [
  { id: "view", label: "檢視內容", icon: "visibility" },
  { id: "download", label: "下載原始檔", icon: "download" },
  { id: "replace", label: "以新檔案更新", icon: "upload_file" },
  { id: "delete", label: "刪除來源", icon: "delete", danger: true },
];

/** A "more" button that opens a small menu; arrow keys move, Escape closes and returns focus. */
export function SourceActionsMenu({
  name,
  disabled = false,
  canDownload,
  canDelete,
  onAction,
}: {
  name: string;
  disabled?: boolean;
  canDownload: boolean;
  canDelete: boolean;
  onAction: (action: SourceAction) => void;
}) {
  const [open, setOpen] = useState(false);
  const menuId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const items = ACTIONS.filter((item) => (item.id !== "download" || canDownload) && (item.id !== "delete" || canDelete));

  // The table scrolls sideways, which would clip an absolutely positioned menu, so the
  // menu is portalled and placed next to the trigger, flipping above it near the bottom.
  useLayoutEffect(() => {
    if (!open) return;
    const rect = trigger.current?.getBoundingClientRect();
    const element = menu.current;
    if (!rect || !element) return;
    const height = element.offsetHeight;
    const below = rect.bottom + 4;
    const top = below + height > window.innerHeight - 8 && rect.top - height - 4 > 8 ? rect.top - height - 4 : below;
    element.style.top = `${top}px`;
    element.style.right = `${Math.max(8, window.innerWidth - rect.right)}px`;
    element.style.visibility = "visible";
    element.querySelector<HTMLElement>('[role="menuitem"]')?.focus({ preventScroll: true });
    const dismiss = () => setOpen(false);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismiss, true);
    return () => {
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismiss, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!menu.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [open]);

  const choose = (action: SourceAction) => {
    setOpen(false);
    trigger.current?.focus();
    onAction(action);
  };
  return (
    <div className="relative inline-block">
      <button
        ref={trigger}
        type="button"
        aria-label={`${name} 的操作`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={disabled}
        onClick={() => setOpen((value) => !value)}
        className="flex h-11 w-11 items-center justify-center rounded-full text-on-surface/70 hover:bg-surface-container focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-40"
      >
        <MaterialIcon icon="more_horiz" size={22} />
      </button>
      {open && createPortal(
        <div
          ref={menu}
          id={menuId}
          role="menu"
          aria-label={`${name} 的操作`}
          onKeyDown={(event) => {
            const entries = Array.from(menu.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? []);
            const index = entries.indexOf(document.activeElement as HTMLElement);
            if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); setOpen(false); trigger.current?.focus(); }
            else if (event.key === "ArrowDown") { event.preventDefault(); entries[(index + 1) % entries.length]?.focus(); }
            else if (event.key === "ArrowUp") { event.preventDefault(); entries[(index - 1 + entries.length) % entries.length]?.focus(); }
            else if (event.key === "Home") { event.preventDefault(); entries[0]?.focus(); }
            else if (event.key === "End") { event.preventDefault(); entries.at(-1)?.focus(); }
          }}
          style={{ top: 0, right: 0, visibility: "hidden" }}
          className="fixed z-[110] min-w-44 rounded-xl border border-outline/15 bg-white p-1 shadow-lg"
        >
          {items.map((item) => (
            <button
              key={item.id}
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={() => choose(item.id)}
              className={`flex min-h-11 w-full items-center gap-2 rounded-lg px-3 text-left text-sm hover:bg-surface-container focus-visible:bg-surface-container focus-visible:outline-none ${item.danger ? "text-error" : "text-on-surface"}`}
            >
              <MaterialIcon icon={item.icon} size={18} />
              {item.label}
            </button>
          ))}
        </div>,
        document.body,
      )}
    </div>
  );
}

/** Right-hand side panel (full width on phones). Escape or the backdrop closes it. */
export function SourcePanel({
  title,
  label,
  onClose,
  children,
}: {
  title: string;
  label: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const headingId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  // Remember the trigger during render; on open, focus a [data-autofocus] child or the close button.
  const [returnTo] = useState(() => document.activeElement as HTMLElement | null);
  useEffect(() => {
    const preferred = panel.current?.querySelector<HTMLElement>("[data-autofocus]");
    (preferred ?? closeButton.current)?.focus();
    return () => { if (returnTo?.isConnected) returnTo.focus(); };
  }, [returnTo]);
  return createPortal(
    <div className="fixed inset-0 z-[120] flex justify-end bg-black/30" onPointerDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        aria-describedby={headingId}
        onKeyDown={(event) => {
          if (event.key === "Escape") { event.stopPropagation(); onClose(); return; }
          if (event.key !== "Tab") return;
          const focusable = Array.from(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), summary, a[href], [tabindex="0"]') ?? []);
          const first = focusable[0], last = focusable.at(-1);
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
        }}
        className="flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl"
      >
        <header className="flex items-start justify-between gap-3 border-b border-outline/15 px-5 py-4">
          <h4 id={headingId} className="min-w-0 break-words text-lg font-bold">{title}</h4>
          <button ref={closeButton} type="button" aria-label="關閉" onClick={onClose} className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-on-surface/70 hover:bg-surface-container">
            <MaterialIcon icon="close" size={20} />
          </button>
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
