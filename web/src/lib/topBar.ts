/** Where the window begins under the top bar, which stays while the page scrolls. The rule for what
    the browser scrolls to by itself is in theme.css (scroll-padding-top). */
export const underTopBar = (): number =>
  document.querySelector(".topbar")?.getBoundingClientRect().bottom ?? 0;
