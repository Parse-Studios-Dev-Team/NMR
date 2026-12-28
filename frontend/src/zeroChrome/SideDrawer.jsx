import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";

export default function SideDrawer({
  open,
  eyebrow,
  title,
  onClose,
  testId = "zc-drawer",
  children,
}) {
  const titleId = useId();
  const closeRef = useRef(null);
  const lastFocusRef = useRef(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open || typeof document === "undefined") {
      return undefined;
    }
    lastFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const count = Number(document.body.dataset.drawerCount || "0") + 1;
    document.body.dataset.drawerCount = String(count);
    document.body.dataset.drawerOpen = "true";
    const timer = window.setTimeout(() => {
      if (document.activeElement === document.body || !document.activeElement?.closest(".zc-drawer")) {
        closeRef.current?.focus();
      }
    }, 50);

    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current?.();
      }
    };
    window.addEventListener("keydown", onKeyDown);

    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKeyDown);
      const next = Math.max(0, Number(document.body.dataset.drawerCount || "1") - 1);
      document.body.dataset.drawerCount = String(next);
      if (next === 0) {
        delete document.body.dataset.drawerOpen;
      }
      if (lastFocusRef.current && typeof lastFocusRef.current.focus === "function") {
        lastFocusRef.current.focus();
      }
    };
  }, [open]);

  if (!open || typeof document === "undefined") {
    return null;
  }

  return createPortal(
    <div className="zc-drawer-root">
      <div
        className="zc-backdrop on"
        data-testid={`${testId}-backdrop`}
        onClick={onClose}
      />
      <aside
        className="zc-drawer on"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid={testId}
      >
        <header>
          <div>
            {eyebrow ? <p className="zc-eyebrow">{eyebrow}</p> : null}
            <h2 id={titleId}>{title}</h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            className="zc-x"
            onClick={onClose}
            aria-label="Close drawer"
          >
            ✕
          </button>
        </header>
        <div className="zc-body" data-testid={`${testId}-body`}>
          {children}
        </div>
      </aside>
    </div>,
    document.body,
  );
}
