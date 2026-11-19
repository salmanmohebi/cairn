import { fileURLToPath, URL } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://127.0.0.1:8810";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      { find: "@", replacement: fileURLToPath(new URL("./src", import.meta.url)) },
      // decks use KaTeX; Marp's MathJax import is replaced by an empty module (about 1.8 MB less)
      { find: /^mathjax-full\/.*$/, replacement: fileURLToPath(new URL("./src/stubs/mathjax-stub.cjs", import.meta.url)) },
    ],
  },
  server: {
    port: 5181,
    strictPort: true,
    proxy: {
      "/api": { target: backend, changeOrigin: false },
      "/mcp": { target: backend, changeOrigin: false },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    chunkSizeWarningLimit: 2000,
  },
});
