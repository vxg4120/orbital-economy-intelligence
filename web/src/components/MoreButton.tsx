import { useLayoutEffect, useRef, type ReactNode } from "react";

/** The button under a list that shows all of its rows, and then the first ones again. Rows that go from
    above it would leave the reader with whatever stands further down the page, so the button stays
    where it was in the window. */
export function MoreButton({
  open,
  onToggle,
  className = "chip chip--clear",
  children,
}: {
  open: boolean;
  onToggle: () => void;
  className?: string;
  children: ReactNode;
}) {
  const button = useRef<HTMLButtonElement>(null);
  const top = () => button.current!.getBoundingClientRect().top;
  const stoodAt = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (stoodAt.current !== null) window.scrollBy(0, top() - stoodAt.current);
    stoodAt.current = null;
  }, [open]);
  return (
    <button
      ref={button}
      type="button"
      className={className}
      aria-expanded={open}
      onClick={() => {
        if (open) stoodAt.current = top();
        onToggle();
      }}
    >
      {children}
    </button>
  );
}
