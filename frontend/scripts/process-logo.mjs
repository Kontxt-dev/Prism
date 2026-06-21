import { copyFileSync } from "fs";
import { dirname, join } from "path";
import { fileURLToPath } from "url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "..", "logos", "L1.png");
const out = join(root, "public", "logo.png");

copyFileSync(src, out);
console.log("logo copied:", src, "→", out);
