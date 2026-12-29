import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";

/** The second click of a double click may land on the button which took the first one's place. */
export function onceOnly(e: MouseEvent) {
  if (e.detail < 2 || !(e.target as Element).closest("button")) return;
  e.preventDefault();
  e.stopPropagation();
}

/** A dialog which is open while it is drawn. */
export function Modal({ label, className, onClose, children }: { label: string; className: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (!dialog.open) dialog.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      className={className}
      aria-label={label}
      onClickCapture={onceOnly}
      onCancel={(e) => {
        // The owner closes it, so that it is not left open behind the page.
        e.preventDefault();
        if (e.target === ref.current) onClose();
      }}
    >
      {children}
    </dialog>
  );
}
