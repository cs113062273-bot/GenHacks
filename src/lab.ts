import { config, tuning } from "../contracts/wire.ts";
export const lab = config.extend({ policy: tuning.optional() });
