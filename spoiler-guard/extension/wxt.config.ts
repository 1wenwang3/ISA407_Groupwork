import { defineConfig } from 'wxt';

export default defineConfig({
  modules: ['@wxt-dev/module-react'],
  manifest: {
    name: 'Spoiler Guard',
    description: 'Detect and mask spoiler comments/danmaku based on watch progress.',
    permissions: ['storage', 'webRequest', 'scripting'],
    host_permissions: [
      'http://127.0.0.1/*',
      'http://localhost/*',
      '*://bilibili.com/*',
      '*://*.bilibili.com/*',
    ],
  },
});
