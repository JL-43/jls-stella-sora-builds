import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// The site is static: the browser reads data/<region>/*.json and img/ (written by `python3 ss.py export`
// into public/, which Vite serves in `npm run dev` and copies into dist/ on build).
// base "./" keeps every URL relative, so the same build works on GitHub Pages (/<repo>/) and locally.
export default defineConfig({
  base: "./",
  plugins: [vue()],
  build: { outDir: "dist", emptyOutDir: true },
});
