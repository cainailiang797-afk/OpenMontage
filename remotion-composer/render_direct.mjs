import path from "node:path";
import { fileURLToPath } from "node:url";
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const ENTRY = path.join(__dirname, "src", "index.tsx");
const CHROME = path.join(
  __dirname,
  "node_modules",
  ".remotion",
  "chrome-headless-shell",
  "linux64",
  "chrome-headless-shell-linux64",
  "chrome-headless-shell",
);

const propsPath = process.argv[2];
const outPath = process.argv[3];
const compositionId = process.argv[4] || "Explainer";
if (!propsPath || !outPath) {
  console.error("Usage: node render_direct.mjs <props.json> <output.mp4> [composition_id]");
  process.exit(1);
}

const fs = await import("node:fs");
const props = JSON.parse(fs.readFileSync(propsPath, "utf-8"));

// Stub loader that replaces @remotion/google-fonts/* with a no-op module.
// See scripts/no-font-loader.cjs — the loader is generated once and reused.
const STUB_LOADER_PATH = path.join(__dirname, "scripts", "no-font-loader.cjs");

const fontRule = /@remotion\/google-fonts/;

console.log("Bundling ...");
const bundleLocation = await bundle({
  entryPoint: ENTRY,
  webpackOverride: (config) => {
    config.module = config.module || {};
    config.module.rules = config.module.rules || [];
    config.module.rules.push({
      test: fontRule,
      use: { loader: STUB_LOADER_PATH },
    });
    return config;
  },
});
console.log("Bundled:", bundleLocation);

console.log("Selecting composition ...");
const composition = await selectComposition({
  serveUrl: bundleLocation,
  id: compositionId,
  inputProps: props,
  browserExecutable: CHROME,
  timeoutInMilliseconds: 180000,
});
console.log("Selected:", composition.id, "duration", composition.durationInFrames);

console.log("Rendering ...");
await renderMedia({
  serveUrl: bundleLocation,
  composition,
  outputLocation: outPath,
  inputProps: props,
  codec: "h264",
  browserExecutable: CHROME,
  timeoutInMilliseconds: 180000,
  concurrency: 1,
});
console.log("Render complete:", outPath);
