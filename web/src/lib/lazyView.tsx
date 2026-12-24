import { lazy, useEffect, type ComponentType, type LazyExoticComponent } from "react";
import { ErrorState } from "../components/States";
import { whileHere } from "./leaving";
import { loadNewVersion, reloading } from "./newVersion";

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
  // React asks once and keeps what it got, so what stands in for the view gives way to it later on
  const StandIn = () => (ready ? <ready.default /> : <NotFetched />);
  // a script that is not there when its view has to be shown went away with a deploy
  const open = () =>
    load().catch(() => {
      loadNewVersion();
      return { default: StandIn };
    });
  return Object.assign(lazy(() => (ready ? atOnce : open())), { load });
}

const reload = () => window.location.reload();

/** The frame of the app stays around it, with the links to every page that is there. A browser may
    not ask twice for a script that it did not get (Safari), but a page that is loaded anew does. */
function NotFetched() {
  useEffect(() => {
    window.addEventListener("online", reload);
    return () => window.removeEventListener("online", reload);
  }, []);
  if (reloading) return null;
  return (
    <ErrorState
      message="This page could not be fetched. Check your connection, then retry."
      onRetry={reload}
    />
  );
}
