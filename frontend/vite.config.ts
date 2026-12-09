import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const FINGERPRINT_SOURCES = [
  "src",
  "public",
  "index.html",
  "package.json",
  "package-lock.json",
  "vite.config.ts",
  "tsconfig.json",
  "tsconfig.app.json",
  "tsconfig.node.json",
];

function collectFiles(target: string, root: string, files: string[]): void {
  let stats;
  try {
    stats = statSync(join(root, target));
  } catch {
    return;
  }
  if (!stats.isDirectory()) {
    files.push(target);
    return;
  }
  for (const entry of readdirSync(join(root, target))) {
    if (entry.endsWith(".test.ts") || entry.endsWith(".test.tsx")) continue;
    collectFiles(`${target}/${entry}`, root, files);
  }
}


function buildFingerprint() {
  return {
    name: "autozakaz-build-fingerprint",
    closeBundle() {
      const root = process.cwd();
      const distRoot = join(root, "dist");
      const stable = (buffer: Buffer) =>
        buffer.includes(0) ? buffer : Buffer.from(buffer.toString("utf8").replace(/\r\n/g, "\n"), "utf8");

      const files: string[] = [];
      for (const target of FINGERPRINT_SOURCES) collectFiles(target, root, files);
      files.sort();

      const digest = createHash("sha256");
      for (const file of files) {
        digest.update(file);
        digest.update(stable(readFileSync(join(root, file))));
      }

      const outputs: Record<string, string> = {};
      const walk = (directory: string) => {
        for (const entry of readdirSync(directory, { withFileTypes: true })) {
          const full = join(directory, entry.name);
          if (entry.isDirectory()) {
            walk(full);
            continue;
          }
          const relativePath = full.slice(distRoot.length + 1).split("\\").join("/");
          if (relativePath === "build-fingerprint.json") continue;
          outputs[relativePath] = createHash("sha256").update(stable(readFileSync(full))).digest("hex");
        }
      };
      walk(distRoot);
      const sortedOutputs = Object.fromEntries(Object.entries(outputs).sort(([a], [b]) => a.localeCompare(b)));

      writeFileSync(
        join(distRoot, "build-fingerprint.json"),
        `${JSON.stringify(
          {
            algorithm: "sha256",
            pathBase: "frontend/",
            lineEndings: "lf",
            files: files.length,
            value: digest.digest("hex"),
            outputs: sortedOutputs,
          },
          null,
          2,
        )}\n`,
      );
    },
  };
}
export default defineConfig({
  plugins: [react(), tailwindcss(), buildFingerprint()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: process.env.AUTOZAKAZ_DEV_API ?? "http://127.0.0.1:8001",
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    globals: true,
  },
});
