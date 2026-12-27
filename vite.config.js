// Build the React + Framer Motion islands into one minified ES module:
//   frontend/islands.jsx  ->  app/static/dist/islands.js  (committed)
// Run `npm run build` after changing anything in frontend/.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  publicDir: false,
  build: {
    outDir: "app/static/dist",
    emptyOutDir: true,
    sourcemap: false,
    modulePreload: false,
    rollupOptions: {
      input: "frontend/islands.jsx",
      // A fixed file name, so the Jinja template never needs to change.
      output: { entryFileNames: "islands.js", format: "es" },
    },
  },
});
