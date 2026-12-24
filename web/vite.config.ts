import react from "@vitejs/plugin-react";
import { createServer, type Plugin, type Rollup } from "vite";
import { defineConfig } from "vitest/config";

/** Write down what every page looks like before its scripts have run (src/firstPaint.tsx), and which
    scripts it needs besides the app's own, in dist/first-paint.json. The server sends it along with
    the page (api/first_paint.py). */
function firstPaint(): Plugin {
  let build: { root: string; mode: string };
  return {
    name: "first-paint",
    apply: "build",
    configResolved({ root, mode }) {
      build = { root, mode };
    },
    transformIndexHtml: {
      order: "post",
      // The drawing waits for the style sheet, and that sometimes for the script: Vite names the
      // script first, and a server may send the two in that order.
      handler(page) {
        const [sheet] = /\n[^\n]*<link rel="stylesheet"[^\n]*/.exec(page) ?? [];
        if (!sheet) throw new Error("first-paint: the page names no style sheet");
        return page.replace(sheet, "").replace(/\n[^\n]*<script type="module"/, (app) => sheet + app);
      },
    },
    async generateBundle(_options, bundle) {
      const chunks = Object.values(bundle).filter((file) => file.type === "chunk");
      const chunkOf = (source: string) => {
        const chunk = chunks.find((c) => c.facadeModuleId?.endsWith(source));
        if (!chunk) throw new Error(`first-paint: no file was built from ${source}`);
        return chunk;
      };
      // a file and all that it imports, and so on
      const withImports = (chunk: Rollup.OutputChunk, seen = new Set<string>()): Set<string> => {
        if (seen.has(chunk.fileName)) return seen;
        seen.add(chunk.fileName);
        for (const c of chunks) if (chunk.imports.includes(c.fileName)) withImports(c, seen);
        return seen;
      };
      const app = withImports(chunkOf("/index.html"));

      // under the settings of this build: those of a developer (.env.development.local) may well say
      // that the app shows made-up answers. And without the plugin for React, with which it would
      // write into the cache of a development server and leave that with empty pages.
      const vite = await createServer({
        ...build,
        configFile: false,
        esbuild: { jsx: "automatic" },
        appType: "custom",
        logLevel: "error",
        optimizeDeps: { noDiscovery: true },
        server: { middlewareMode: true, hmr: false, ws: false, watch: null },
      });
      try {
        const { firstPaints } = (await vite.ssrLoadModule("/src/firstPaint.tsx")) as {
          firstPaints: () => Promise<{ file: string }[]>;
        };
        const pages = (await firstPaints()).map(({ file, ...page }) => ({
          ...page,
          scripts: [...withImports(chunkOf(`/src/views/${file}.tsx`))]
            .filter((script) => !app.has(script))
            .map((script) => `/${script}`),
        }));
        this.emitFile({
          type: "asset",
          fileName: "first-paint.json",
          source: JSON.stringify(pages),
        });
      } finally {
        await vite.close();
      }
    },
  };
}

// Dev proxy: the SPA talks to the FastAPI service on :8600 under /api.
// In mock mode (VITE_API_MOCK=1) the client never hits the network — fixtures
// are served from src/api/fixtures — so this proxy is inert.
export default defineConfig({
  plugins: [react(), firstPaint()],
  // A test that mounts a whole page takes a second on a free machine and can pass the default limit
  // of five on a busy one, where the next test then trips over what it had left behind.
  // A style sheet is empty for a test, unless that asks for its text.
  test: { testTimeout: 20_000, css: { include: /\.css\?raw$/ } },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8600",
        changeOrigin: true,
      },
    },
  },
});
