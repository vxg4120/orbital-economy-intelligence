import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import { whileHere } from "./leaving";
import { loadNewVersion } from "./newVersion";

/** A view whose script is fetched when it is opened, or before that by `load`. From then on it is
    there in the same moment, without the note that it is loading. */
export type View = LazyExoticComponent<ComponentType> & { load: () => Promise<unknown> };

type Module = { default: ComponentType };

export function lazyView(fetchView: () => Promise<ComponentType>): View {
  let ready: Module | undefined;
  const load = () => whileHere(fetchView).then((view) => (ready = { default: view }));
  // React takes anything with a `then`, and calls it while it renders. This one answers at once, where
  // a promise would answer a moment later, and React would put the fallback in between.
  const atOnce = { then: (use: (m: Module) => void) => use(ready!) } as Promise<Module>;
  // a script that is not there when its view has to be shown went away with a deploy
  const open = () =>
    load().catch((error: unknown) => {
      loadNewVersion();
      throw error;
    });
  return Object.assign(lazy(() => (ready ? atOnce : open())), { load });
}
