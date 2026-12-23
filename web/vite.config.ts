import react from "@vitejs/plugin-react";
import { createServer, type Plugin, type Rollup } from "vite";
import { defineConfig } from "vitest/config";

/** Write down what every page looks like before its scripts have run (src/firstPaint.tsx), and which
    scripts it needs besides the app's own, in dist/first-paint.json. The server sends it along with
    the page (api/first_paint.py). */
function firstPaint(): Plugin {
  return {
    name: "first-paint",
    apply: "build",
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

      const vite = await createServer({
        configFile: false,
        plugins: [react()],
        appType: "custom",
        logLevel: "error",
        optimizeDeps: { noDiscovery: true },
        server: { middlewareMode: true, hmr: false, watch: null },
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
  test: { testTimeout: 20_000 },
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
