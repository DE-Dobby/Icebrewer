import { defineConfig } from 'astro/config';

export default defineConfig({
  site: 'https://de-dobby.github.io',
  base: '/Icebrewer/',
  trailingSlash: 'always',
  devToolbar: { enabled: false },
  // Fonts stay files, so that a browser loads only the parts it needs.
  vite: { build: { assetsInlineLimit: 0 } },
});
