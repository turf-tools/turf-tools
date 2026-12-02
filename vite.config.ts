import { defineConfig } from "vite-plus";

export default defineConfig({
  staged: {
    "*": "vp check --fix",
  },
  lint: { options: { typeAware: true, typeCheck: true } },
  // TanStack Router writes the route tree in its own format on every route change.
  fmt: { ignorePatterns: ["apps/web/src/routeTree.gen.ts"] },
});
