import { defineConfig } from "astro/config";

// Static build; deploy target is Cloudflare Pages (PLAN.md §3).
export default defineConfig({
  output: "static",
});
