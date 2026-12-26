import type { ReactNode, Ref } from "react";

interface PanelProps {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
  flush?: boolean;
  className?: string;
  /** for a panel that a link of the page leads to (useRevealDetail) */
  heading?: Ref<HTMLHeadingElement>;
}

/** A ruled panel: uppercase micro title, optional right-aligned meta, hairline
    body. No shadows, no rounded cards — the instrument look. */
export function Panel({ title, meta, children, flush, className, heading }: PanelProps) {
  return (
    <section className={`panel${className ? " " + className : ""}`}>
      <header className="panel__head">
        <h2 className="panel__title" ref={heading}>
          {title}
        </h2>
        {meta !== undefined ? <span className="panel__meta">{meta}</span> : null}
      </header>
      <div className={`panel__body${flush ? " panel__body--flush" : ""}`}>{children}</div>
    </section>
  );
}
