/** The number in an address, `/operators/12`. Anything else (`/operators/foo`, `/operators/1e3`)
    names nothing, and the API is not asked for it. */
export function idIn(param: string | undefined): number | null {
  return /^\d+$/.test(param ?? "") ? Number(param) : null;
}
