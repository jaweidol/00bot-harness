import { resolve } from "node:path";

export const CONFIG_FILE = "factgate.config.json";

export function resolveConfigPath(root: string): string {
  return resolve(root, CONFIG_FILE);
}
