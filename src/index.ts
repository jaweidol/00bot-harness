export * from "./types.js";
export { validateSchema } from "./schemas.js";
export { deriveVersionStatus } from "./status.js";
export { validateEvidence, validateProject, validateVersion } from "./validate.js";
export {
  DEFAULT_REPAIR_RUNS_PATH,
  executeRepairPhase,
  repairRunsPath,
  runRepairPhase,
  validateRepairCase,
} from "./repair.js";
export type { RepairPhaseExecution, RepairRunOptions, RepairValidationOptions } from "./repair.js";

export function defineConfig<T>(config: T): T {
  return config;
}

export * from "./review-types.js";
export { reviewDigest, validateReview } from "./review.js";
export type { ReviewResult } from "./review.js";
