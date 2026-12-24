import { useRef } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import type { SortDir } from "../lib/busSort";

/** What a list lets its reader change. Declare it once, outside the component. */
export interface ListSpec {
  /** rows on a page */
  limit: number;
  /** the sort keys, the default one first */
  sorts?: readonly string[];
  /** the direction each sort runs in; descending when left out */
  naturalDir?: (sort: never) => SortDir;
  /** whether a second click on the active column turns it around */
  reversible?: boolean;
  /** Named filters: the values each one takes, the default first. An empty list takes any text,
      and nothing by default. */
  filters?: Readonly<Record<string, readonly string[]>>;
  /** What the names of this list start with in the address, for a second list on the same page:
      with "fleet_" it reads ?fleet_page=2 and leaves ?page alone. */
  prefix?: string;
}

type Choice<V> = V extends readonly [] ? string : V extends readonly (infer T)[] ? T : string;
type Sort<S extends ListSpec> = Choice<S["sorts"]>;
type Filters<S extends ListSpec> = { [K in keyof S["filters"]]: Choice<S["filters"][K]> };

export interface ListState<S extends ListSpec> {
  /** counted from 1, as in the address */
  page: number;
  sort: Sort<S>;
  dir: SortDir;
  /** the search text */
  q: string;
  filters: Filters<S>;
}

/** The API turns a larger offset down, so a page number out of a mangled link stops short of it. */
const MAX_OFFSET = 1_000_000;

const naturalDir = (spec: ListSpec, sort: string): SortDir => spec.naturalDir?.(sort as never) ?? "desc";

/** A known value, or the default one (the first); any text when no values are listed. */
const known = (values: readonly string[], raw: string | null): string =>
  values.length === 0 ? (raw ?? "") : raw !== null && values.includes(raw) ? raw : values[0];

/** The list as the address describes it. Whatever the address leaves out or gets wrong (?page=0,
    ?sort=nonsense) is the default. */
export function readList<const S extends ListSpec>(params: URLSearchParams, spec: S): ListState<S> {
  const get = (name: string) => params.get((spec.prefix ?? "") + name);
  const page = Number(get("page"));
  const lastPage = Math.floor(MAX_OFFSET / spec.limit) + 1;
  const sort = known(spec.sorts ?? [""], get("sort"));
  const dir = get("dir");
  const filters: Record<string, string> = {};
  for (const [name, values] of Object.entries(spec.filters ?? {})) {
    filters[name] = known(values, get(name));
  }
  return {
    page: Number.isInteger(page) && page >= 1 ? Math.min(page, lastPage) : 1,
    sort: sort as Sort<S>,
    dir: spec.reversible && (dir === "asc" || dir === "desc") ? dir : naturalDir(spec, sort),
    q: get("q") ?? "",
    filters: filters as Filters<S>,
  };
}

/** The address of a list. The defaults are left out, so the first page of the plain list has the
    plain address. The rest of `base` stays as it is. */
export function writeList<const S extends ListSpec>(
  list: ListState<S>,
  spec: S,
  base: URLSearchParams = new URLSearchParams(),
): URLSearchParams {
  const key = (name: string) => (spec.prefix ?? "") + name;
  // The list's own parameters, always in this order, so one list has one address, whatever was
  // changed first.
  const own: [string, string][] = [];
  const names = new Set<string>();
  const put = (name: string, value: string, plain: string | null) => {
    names.add(key(name));
    if (value !== plain) own.push([key(name), value]);
  };
  for (const [name, values] of Object.entries(spec.filters ?? {})) {
    const value = (list.filters as Record<string, string>)[name];
    // A filter the address names already stays named, even at its default, because a detail on the
    // same page may read it (/buses/spx?kind=manufacturer).
    put(name, value, base.get(key(name)) === value ? null : (values[0] ?? ""));
  }
  if (spec.sorts) put("sort", list.sort as string, spec.sorts[0]);
  if (spec.reversible) put("dir", list.dir, naturalDir(spec, list.sort as string));
  put("q", list.q, "");
  put("page", String(list.page), "1");
  // together they keep their place among the rest: another list on the page, or what the view adds
  const all = [...base];
  const at = all.findIndex(([name]) => names.has(name));
  const place = at < 0 ? all.length : at;
  const others = (part: [string, string][]) => part.filter(([name]) => !names.has(name));
  return new URLSearchParams([...others(all.slice(0, place)), ...own, ...others(all.slice(place))]);
}

type Change<S extends ListSpec> = Partial<Omit<ListState<S>, "filters">> & {
  filters?: Partial<Filters<S>>;
};

/**
 * A list whose page, sort, filters and search live in the query string, so Back, a reload and a
 * shared link all show the same rows. Every value it returns is a known one, and the defaults stay
 * out of the address.
 *
 *     const BOARD = {
 *       limit: 50,
 *       sorts: ["fleet", "name"],
 *       filters: { kind: ["manufacturer", "bus"] },
 *     } as const;
 *
 *     const list = useListParams(BOARD);
 *     useApi(() => getBoard(list.filters.kind, list.sort, BOARD.limit, list.offset), [...]);
 *
 *     onSort={(key) => list.sortBy(key)}                          a column
 *     onOffset={list.setOffset}                                   the Pager
 *     onClick={() => list.set({ filters: { kind: "bus" } })}      a tab
 *     onRowClick={(r) => navigate(list.href(`/buses/${r.slug}`))} a row,
 *     rowTo={(r) => list.href(`/buses/${r.slug}`)}                which is a link as well
 *
 * Any change but a page turn goes back to page one in the same step, so the new list is never
 * asked for the old page. Each change is a history entry, so Back undoes it. `{ replace: true }` is
 * for a change that is not a step of its own; `search` always replaces, because it is typed. Bind
 * the input to it with useSearchBox, which waits for a pause in the typing.
 *
 * On a view that opens a detail on the same page (/operators to /operators/1), rows must link
 * through `href`, which carries the list along. A bare path drops the parameters, and opening a
 * row would throw the list back to page one.
 */
export function useListParams<const S extends ListSpec>(spec: S) {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  const list = readList(params, spec);

  // What the address holds now. A change can come late (a debounced search) or right behind
  // another one, before a render, and must build on the address of that moment and not on the one
  // its closure saw.
  const live = useRef({ seen: params, now: params });
  if (live.current.seen !== params) live.current = { seen: params, now: params };

  const set = (change: Change<S>, opts?: { replace?: boolean; state?: unknown }) => {
    const base = live.current.now;
    const now = readList(base, spec);
    const sort = change.sort ?? now.sort;
    const next = writeList(
      {
        page: change.page ?? 1,
        sort,
        // another column starts in its own direction
        dir: change.dir ?? (sort === now.sort ? now.dir : naturalDir(spec, sort as string)),
        q: change.q ?? now.q,
        filters: { ...now.filters, ...change.filters },
      },
      spec,
      base,
    );
    // choosing what is chosen already is not a step for Back to undo
    if (next.toString() === writeList(now, spec, base).toString()) return;
    live.current.now = next;
    // what a view keeps in the history entry (Conflicts: the page of every tab) goes along
    setParams(next, { replace: opts?.replace, state: opts?.state ?? state });
  };

  return {
    ...list,
    offset: (list.page - 1) * spec.limit,
    set,
    setOffset: (offset: number) => set({ page: Math.floor(offset / spec.limit) + 1 }),
    /** Sort by a column, or turn it around when it is the active one and the list allows it. */
    sortBy: (sort: Sort<S>) =>
      set(sort === list.sort && spec.reversible ? { dir: list.dir === "asc" ? "desc" : "asc" } : { sort }),
    search: (q: string) => set({ q }, { replace: true }),
    /** An address that carries this list. `extra` is written as given, even where it is a default:
        a detail's own address can name its kind (/buses/spx?kind=manufacturer). */
    href: (path: string, extra: Record<string, string> = {}): string => {
      const query = writeList(list, spec);
      for (const [name, value] of Object.entries(extra)) query.set(name, value);
      const text = query.toString();
      return text ? `${path}?${text}` : path;
    },
  };
}
