The site's two typefaces as static TrueType files, for the share cards (api/share_card.py). The
pages load Fraunces as WOFF2, its Latin letters from web/src/fonts and the others from npm, and leave
the mono type to the reader's system. The server that draws the cards has neither, so each weight
they use is cut out here.

| File | Cut from | Setting |
|---|---|---|
| `Fraunces-SemiBold.ttf` | `@fontsource-variable/fraunces` 5.3.0, latin and latin-ext | opsz 72, wght 600, SOFT 0, WONK 1 |
| `JetBrainsMono-Regular.ttf` | `@fontsource/jetbrains-mono` 5.1.1, latin and latin-ext | 400 |
| `JetBrainsMono-SemiBold.ttf` | the same | 600 |

Each holds Latin (U+0020 to U+017F) and common punctuation, made with fontTools: instantiate,
merge the two subsets, subset again without hinting. Both families are under the SIL Open Font
License 1.1, whose text is beside them.
