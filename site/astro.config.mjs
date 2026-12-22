import { defineConfig } from "astro/config";

// Static build, hosted on Vercel with Root Directory `site` (D16 in docs/decisions.md).
export default defineConfig({
  output: "static",
});
