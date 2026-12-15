import { defineConfig, loadEnv } from "vite";
import uni from "@dcloudio/vite-plugin-uni";
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "TONGUE_WEB_");
  const target = env.TONGUE_WEB_API_TARGET || "http://127.0.0.1:8000";
  return {
    plugins: [uni()],
    server: { proxy: { "/api/v1": { target, changeOrigin: true } } },
  };
});
