import { lazy, type ComponentType, type LazyExoticComponent } from "react";

/** A view whose script is fetched when it is opened, or before that by `load`. From then on it is
    there in the same moment, without the note that it is loading. */
export type View = LazyExoticComponent<ComponentType> & { load: () => Promise<unknown> };

type Module = { default: ComponentType };

export function lazyView(fetchView: () => Promise<ComponentType>): View {
  let ready: Module | undefined;
  const load = () => fetchView().then((view) => (ready = { default: view }));
  // React takes anything with a `then`, and calls it while it renders. This one answers at once, where
  // a promise would answer a moment later, and React would put the fallback in between.
  const atOnce = { then: (use: (m: Module) => void) => use(ready!) } as Promise<Module>;
  return Object.assign(lazy(() => (ready ? atOnce : load())), { load });
}
