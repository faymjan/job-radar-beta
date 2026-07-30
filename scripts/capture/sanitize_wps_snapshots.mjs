#!/usr/bin/env node

import { createHash } from "node:crypto";
import { readFile, readdir, writeFile } from "node:fs/promises";
import { join } from "node:path";

const root = process.env.JOBRADAR_CAPTURE_OUTPUT
  || "reports/overnight/fallback/wps_object_20260730";
const SENSITIVE_QUERY = /(?:auth|token|csrf|xsrf|session|ticket|signature|secret|credential|passport|trace|track|device|account|user|campaign|utm_|share|source|channel|scene|spm|click|from_|referrer|referer|poc|uin|biz|mid|idx|sn)/i;
const URL_PATTERN = /https?:\/\/[^\s<>"'`\\]+/gi;

function sha256(value) {
  return createHash("sha256").update(value).digest("hex");
}

function sanitizeUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    if (!/^https?:$/.test(parsed.protocol)) return null;
    for (const redirectKey of ["target_url", "targetUrl", "redirect_url", "redirectUrl", "url", "state", "next"]) {
      const redirect = parsed.searchParams.get(redirectKey);
      if (/^https?:\/\//i.test(redirect || "")) return sanitizeUrl(redirect);
    }
    parsed.username = "";
    parsed.password = "";
    for (const key of [...parsed.searchParams.keys()]) {
      if (SENSITIVE_QUERY.test(key)) parsed.searchParams.delete(key);
    }
    if (parsed.hash.includes("?")) {
      const [fragmentPath, fragmentQuery] = parsed.hash.slice(1).split(/\?(.*)/s, 2);
      const params = new URLSearchParams(fragmentQuery || "");
      for (const key of [...params.keys()]) {
        if (SENSITIVE_QUERY.test(key)) params.delete(key);
      }
      const query = params.toString();
      parsed.hash = `#${fragmentPath}${query ? `?${query}` : ""}`;
    } else if (/(?:auth|token|session|account|user|trace|track|credential)/i.test(parsed.hash)) {
      parsed.hash = "";
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

function sanitizeText(value) {
  if (value === null || value === undefined) return null;
  if (["number", "boolean"].includes(typeof value)) return value;
  return String(value).replace(URL_PATTERN, (candidate) => sanitizeUrl(candidate) || "").slice(0, 20000);
}

const files = (await readdir(root)).filter((name) => name.endsWith(".json")
  && !name.endsWith(".receipt.json") && !name.startsWith("checkpoint__"));
const results = [];
for (const file of files) {
  const path = join(root, file);
  const snapshot = JSON.parse(await readFile(path, "utf8"));
  if (snapshot.schema_version !== "jobradar.wps-business-snapshot/v1") continue;
  for (const record of snapshot.records || []) {
    for (const cell of record.cells || []) cell.value = sanitizeText(cell.value);
  }
  snapshot.links = (snapshot.links || []).map((link) => ({
    ...link,
    link_text: sanitizeText(link.link_text),
    link_url: sanitizeUrl(link.link_url),
  })).filter((link) => link.link_url);
  delete snapshot.payload_hash;
  const payloadHash = sha256(Buffer.from(JSON.stringify(snapshot)));
  snapshot.payload_hash = payloadHash;
  await writeFile(path, `${JSON.stringify(snapshot, null, 2)}\n`, "utf8");
  const receiptPath = path.replace(/\.json$/, ".receipt.json");
  const receipt = JSON.parse(await readFile(receiptPath, "utf8"));
  receipt.payload_hash = payloadHash;
  receipt.link_count = snapshot.links.length;
  receipt.credential_data_persisted = false;
  await writeFile(receiptPath, `${JSON.stringify(receipt, null, 2)}\n`, "utf8");
  results.push({ file, payload_hash: payloadHash, links: snapshot.links.length });
}
const receiptFiles = (await readdir(root)).filter((name) => name.endsWith(".receipt.json"));
const receipts = new Map();
for (const file of receiptFiles) {
  const receipt = JSON.parse(await readFile(join(root, file), "utf8"));
  receipts.set(`${receipt.source_document_key}\0${receipt.source_sheet_key}`, receipt);
}
const checkpointFiles = (await readdir(root)).filter((name) => name.startsWith("checkpoint__") && name.endsWith(".json"));
for (const file of checkpointFiles) {
  const path = join(root, file);
  const checkpoint = JSON.parse(await readFile(path, "utf8"));
  checkpoint.results = (checkpoint.results || []).map((item) => receipts.get(
    `${item.source_document_key}\0${item.source_sheet_key}`,
  ) || item);
  checkpoint.credential_data_persisted = false;
  await writeFile(path, `${JSON.stringify(checkpoint, null, 2)}\n`, "utf8");
}
console.log(JSON.stringify({
  sanitized_snapshots: results.length,
  updated_receipts: receipts.size,
  updated_checkpoints: checkpointFiles.length,
  credential_data_persisted: false,
}, null, 2));
