import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

import {
  buildFrozenManifest,
  verifyFrozenManifest,
} from "../scripts/phase1/freeze_fresh_batch.mjs";


const path = "reports/overnight/frozen/full-refresh-20260731-e3f2b74c5ebf-11e2fabe2a2a0613.json";
try {
  const manifest = JSON.parse(await readFile(path, "utf8"));
  const verification = await verifyFrozenManifest(path);
  assert.equal(verification.independently_verified, true);
  assert.equal(verification.batch_input_sha256, manifest.batch_input_sha256);
  const rebuilt = await buildFrozenManifest({
    coveragePath: manifest.coverage.path,
    normalizationPath: manifest.normalization.report_path,
    generatedAt: manifest.generated_at,
    frozenGitHead: manifest.git_head,
  });
  assert.equal(rebuilt.git_head, manifest.git_head);
  assert.equal(rebuilt.batch_id, manifest.batch_id);
  console.log("[OK] immutable Fresh batch verifies independently of runtime HEAD");
} catch (error) {
  if (error?.code !== "ENOENT") throw error;
  console.log("[SKIP] frozen Fresh batch evidence not present");
}
