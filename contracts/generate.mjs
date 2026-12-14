import {
  request,
  health,
  error,
  job,
  config,
  trial,
  capabilities,
  fastEvidence,
} from "./wire.ts";
import { z } from "zod";
import { writeFileSync } from "node:fs";
for (const [k, schema] of Object.entries({
  request,
  health,
  error,
  job,
  config,
  trial,
  capabilities,
})) {
  const json = z.toJSONSchema(schema);
  // JSON Schema cannot export Zod's callback, so attach its structural
  // constraint explicitly, only for fast reports.
  if (k === "job") {
    const fast = z.toJSONSchema(fastEvidence);
    delete fast.$schema;
    json.if = {
      properties: { request: { properties: { policy: { const: "fast" } } } },
    };
    json.then = fast;
  }
  writeFileSync(
    new URL(k + ".schema.json", import.meta.url),
    JSON.stringify(json, null, 2) + "\n",
  );
}
