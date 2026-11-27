import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { VitePWA } from "vite-plugin-pwa";

// The Interview tab bundles ../docs/interview/*.md at build time, so Vite may read the
// repo root (one level up) as well as this folder.
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["favicon.svg", "apple-touch-icon.png"],
      manifest: {
        name: "JobRadar",
        short_name: "JobRadar",
        description: "My resume-driven job finder",
        start_url: "/",
        scope: "/",
        display: "standalone",
        background_color: "#0b0f19",
        theme_color: "#0b0f19",
        icons: [
          { src: "icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png" },
          { src: "icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        // Cache the app shell only. API answers are never cached: the feed must be fresh.
        navigateFallback: "/index.html",
        navigateFallbackDenylist: [/^\/api\//],
        // Web push: `push` and `notificationclick` handlers (public/push-sw.js).
        importScripts: ["push-sw.js"],
      },
    }),
  ],
  server: {
    proxy: { "/api": "http://localhost:8000" },
    fs: { allow: [".."] },
  },
  test: { environment: "node" },
});
