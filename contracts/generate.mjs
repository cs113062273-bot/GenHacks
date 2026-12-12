import { request, health, error, job, config, trial } from "./wire.ts";
import { z } from "zod";
import { writeFileSync } from "node:fs";
for (const [k, schema] of Object.entries({
  request,
  health,
  error,
  job,
  config,
  trial,
}))
  writeFileSync(
    new URL(k + ".schema.json", import.meta.url),
    JSON.stringify(z.toJSONSchema(schema), null, 2) + "\n",
  );
