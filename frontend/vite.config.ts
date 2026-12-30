import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  build: {
    license: { fileName: "assets/dependencies.txt" },
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "vue", test: /node_modules\/(?:@vue|vue)\//, priority: 1 },
            {
              name: "components",
              test: /node_modules\/ant-design-vue\//,
              minShareCount: 2,
            },
          ],
        },
      },
    },
  },
});
