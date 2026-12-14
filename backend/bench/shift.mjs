// Apply a stress shift exactly as src/boundary.ts does. stdin {input, x} -> stdout shifted input.
import { readFileSync } from "node:fs";
import { shift } from "../../src/boundary.ts";
const { input, x } = JSON.parse(readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(shift(input, x)));
