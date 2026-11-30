import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// 生产构建用相对路径：页面挂在 https://wkeeli.cn/archify/ 下也能取到资源。
// 开发时用 /，并把 /api 代理到本地 Python 后端。
export default defineConfig(({ mode }) => ({
  plugins: [vue()],
  base: mode === "production" ? "./" : "/",
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:8770", changeOrigin: true } },
  },
  build: { outDir: "dist", emptyOutDir: true },
}));
