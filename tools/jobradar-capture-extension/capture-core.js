(function initializeJobRadarCaptureCore(root) {
  "use strict";

  const SENSITIVE_KEY = /(?:auth|cookie|csrf|xsrf|token|session|account|user|member|tenant|trace|track|device|passport|header|nonce|secret|credential)/i;
  const URL_KEY = /^(?:url|uri|href|link|hyperlink|target|target_url|targetUrl|link_url|linkUrl|jump_url|jumpUrl|redirect_url|redirectUrl)$/i;
  const TEXT_KEY = /^(?:text|label|title|display|display_text|displayText|link_text|linkText|name|caption)$/i;
  const ROW_KEY = /^(?:row|row_index|rowIndex|row_number|rowNumber|startrow|ri)$/i;
  const COLUMN_KEY = /^(?:column|col|column_index|columnIndex|column_number|columnNumber|ci)$/i;
  const RECORD_KEY = /^(?:source_record_key|record_key|recordKey|record_id|recordId|row_id|rowId)$/i;
  const SHEET_KEY = /^(?:sheet_id|sheetId|table_id|tableId|view_id|viewId|sheet_key|sheetKey)$/i;
  const TRACKING_HOST = /(?:analytics|doubleclick|googletagmanager|sentry|trace|track|collect|report|monitor|aegis|telemetry|idqqimg)/i;
  const AUTHENTICATION_TARGET = /(?:login|signin|passport|account|oauth|sso|authorize)/i;
  const SENSITIVE_QUERY = /^(?:auth|authorization|access_token|token|csrf|xsrf|session|sid|ticket|code|signature|sign|secret|credential|passport|trace|track|device|user|account)$/i;
  const HTTP_URL = /https?:\/\/[^\s<>"'`\\]+/gi;

  function lastHtmlAttribute(fragment, names) {
    let result = null;
    for (const name of names) {
      const pattern = new RegExp(`(?:${name})\\s*=\\s*["']([^"']+)["']`, "gi");
      let match;
      while ((match = pattern.exec(fragment)) !== null) result = match[1];
    }
    return result;
  }

  function firstScalar(object, matcher) {
    if (!object || typeof object !== "object") return null;
    for (const [key, value] of Object.entries(object)) {
      if (!matcher.test(key)) continue;
      if (["string", "number"].includes(typeof value) && String(value).trim()) return String(value).trim();
    }
    return null;
  }

  function decodeHtml(value) {
    return String(value || "")
      .replace(/&amp;/g, "&")
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'");
  }

  function urlsFromString(value) {
    const original = decodeHtml(value).trim();
    if (!original) return [];
    let candidate = original;
    if (/^javascript:/i.test(candidate)) {
      try {
        candidate = decodeURIComponent(candidate);
      } catch {}
    }
    const matches = candidate.match(HTTP_URL) || [];
    if (/^https?:\/\//i.test(candidate)) matches.unshift(candidate);
    return [...new Set(matches.map((item) => item.replace(/[),.;\]}]+$/g, "")))];
  }

  function sanitizeUrl(rawUrl) {
    const candidates = urlsFromString(rawUrl);
    if (!candidates.length) return null;
    try {
      const parsed = new URL(candidates[0]);
      if (!/^https?:$/.test(parsed.protocol) || TRACKING_HOST.test(parsed.hostname)
          || AUTHENTICATION_TARGET.test(`${parsed.hostname}${parsed.pathname}`)) return null;
      parsed.username = "";
      parsed.password = "";
      for (const key of [...parsed.searchParams.keys()]) {
        if (SENSITIVE_QUERY.test(key)) parsed.searchParams.delete(key);
      }
      if (SENSITIVE_KEY.test(parsed.hash)) parsed.hash = "";
      return parsed.toString();
    } catch {
      return null;
    }
  }

  function targetIdentity(linkUrl) {
    const result = { target_document_id: null, target_sheet_or_table_id: null };
    if (!linkUrl) return result;
    const parsed = new URL(linkUrl);
    const host = parsed.hostname;
    const parts = parsed.pathname.split("/").filter(Boolean);
    if (host === "docs.qq.com") {
      const sheetIndex = parts.indexOf("sheet");
      result.target_document_id = sheetIndex >= 0 ? parts[sheetIndex + 1] || null : null;
      result.target_sheet_or_table_id = parsed.searchParams.get("tab");
    } else if (host.endsWith(".feishu.cn")) {
      const baseIndex = parts.indexOf("base");
      result.target_document_id = baseIndex >= 0 ? parts[baseIndex + 1] || null : null;
      result.target_sheet_or_table_id = parsed.searchParams.get("table") || parsed.searchParams.get("view");
    } else if (host === "www.kdocs.cn" || host.endsWith(".wps.cn") || host.endsWith(".wps.com")) {
      const linkIndex = parts.indexOf("l");
      result.target_document_id = linkIndex >= 0 ? parts[linkIndex + 1] || null : null;
      result.target_sheet_or_table_id = parsed.searchParams.get("sheet") || parsed.searchParams.get("tab");
    }
    return result;
  }

  function linkKind(rawUrl, linkUrl) {
    if (/^javascript:/i.test(String(rawUrl || ""))) return linkUrl ? "javascript_resolved" : "javascript_unresolved";
    if (!linkUrl) return "unresolved";
    const host = new URL(linkUrl).hostname;
    if (host === "docs.qq.com" || host.endsWith(".feishu.cn") || host === "www.kdocs.cn"
        || host.endsWith(".wps.cn") || host.endsWith(".wps.com")) return "supported_document";
    if (/^(?:jobs|career|careers|recruit|recruitment)\./i.test(host)
        || /(?:greenhouse|lever|workday|successfactors|moka|liepin|zhaopin|51job|boss)/i.test(host)) {
      return "ats_or_career";
    }
    return "external_web";
  }

  function stableHash(value) {
    let hash = 2166136261;
    for (const character of String(value)) {
      hash ^= character.charCodeAt(0);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16).padStart(8, "0");
  }

  function normalizeLinkCandidate(candidate, source) {
    const rawUrl = String(candidate.raw_url || candidate.link_url || "").trim();
    const linkUrl = sanitizeUrl(rawUrl);
    const identity = targetIdentity(linkUrl);
    const row = candidate.original_row ?? candidate.row ?? source.original_row ?? null;
    const column = candidate.original_column ?? candidate.column ?? source.original_column ?? null;
    const recordKey = String(candidate.source_record_key || source.source_record_key
      || `${source.source_sheet_key || "sheet"}:r${row ?? "?"}:c${column ?? "?"}`).trim();
    const linkText = String(candidate.link_text || candidate.text || "").replace(/\s+/g, " ").trim();
    const normalized = {
      link_text: linkText,
      link_url: linkUrl,
      link_kind: linkKind(rawUrl, linkUrl),
      target_document_id: identity.target_document_id,
      target_sheet_or_table_id: identity.target_sheet_or_table_id,
      source_document_key: source.source_document_key || null,
      source_sheet_key: candidate.source_sheet_key || source.source_sheet_key || null,
      original_row: row === null ? null : String(row),
      original_column: column === null ? null : String(column),
      source_record_key: recordKey,
      extraction_path: candidate.extraction_path || null,
    };
    normalized.link_record_key = `link:${stableHash([
      normalized.source_document_key,
      normalized.source_sheet_key,
      normalized.source_record_key,
      normalized.original_row,
      normalized.original_column,
      normalized.link_text,
      normalized.link_url,
    ].join("\0"))}`;
    return normalized;
  }

  function extractLinks(value, source = {}) {
    const found = [];
    const queue = [{ value, path: "$", depth: 0, context: { ...source } }];
    let visited = 0;
    while (queue.length && visited < 250000) {
      const item = queue.shift();
      visited += 1;
      if (Array.isArray(item.value)) {
        item.value.slice(0, 50000).forEach((child, index) => {
          if (child && typeof child === "object") {
            queue.push({
              value: child,
              path: `${item.path}[${index}]`,
              depth: item.depth + 1,
              context: item.context,
              array_name: item.array_name,
              array_index: index,
            });
          } else if (typeof child === "string") {
            for (const rawUrl of urlsFromString(child)) {
              found.push(normalizeLinkCandidate({ raw_url: rawUrl, extraction_path: `${item.path}[${index}]` }, item.context));
            }
          }
        });
        continue;
      }
      if (!item.value || typeof item.value !== "object" || item.depth > 12) continue;

      const context = { ...item.context };
      if (item.array_index !== undefined) {
        if (/(?:records?|rows?|items?)/i.test(item.array_name || "")) {
          context.original_row = context.original_row || String(item.array_index + 1);
        }
        if (/(?:fields?|cells?)/i.test(item.array_name || "")) {
          context.original_column = context.original_column || String(item.array_index + 1);
        }
      }
      const row = firstScalar(item.value, ROW_KEY);
      const column = firstScalar(item.value, COLUMN_KEY);
      const recordKey = firstScalar(item.value, RECORD_KEY);
      const sheetKey = firstScalar(item.value, SHEET_KEY);
      if (row !== null) context.original_row = row;
      if (column !== null) context.original_column = column;
      if (recordKey !== null) context.source_record_key = recordKey;
      if (sheetKey !== null) context.source_sheet_key = sheetKey;
      const nearbyText = firstScalar(item.value, TEXT_KEY) || "";

      for (const [key, child] of Object.entries(item.value)) {
        if (SENSITIVE_KEY.test(key)) continue;
        const path = `${item.path}.${key}`;
        if (typeof child === "string") {
          const structuredString = /^\s*[\[{]/.test(child);
          const candidates = structuredString || /^html$/i.test(key) ? [] : urlsFromString(child);
          if (/^(?:content|value|text|rich_text|richText|formula|display)$/i.test(key)) {
            candidates.push(...urlsFromString(child));
          }
          if (/^javascript:/i.test(child) && URL_KEY.test(key) && !candidates.length) candidates.push(child);
          for (const rawUrl of candidates) {
            found.push(normalizeLinkCandidate({
              raw_url: rawUrl,
              link_text: nearbyText,
              extraction_path: path,
            }, context));
          }
          if (/^\s*[\[{]/.test(child) && child.length <= 5000000 && item.depth < 12) {
            try {
              queue.push({ value: JSON.parse(child), path: `${path}<json>`, depth: item.depth + 1, context, array_name: key });
            } catch {}
          }
          const anchorPattern = /<a\b[^>]*href=["']([^"']+)["'][^>]*>(.*?)<\/a>/gis;
          let anchor;
          while ((anchor = anchorPattern.exec(child)) !== null) {
            const nearbyHtml = child.slice(Math.max(0, anchor.index - 8000), anchor.index + anchor[0].length);
            const htmlContext = { ...context };
            htmlContext.original_row = htmlContext.original_row
              || lastHtmlAttribute(nearbyHtml, ["data-row-index", "data-row", "aria-rowindex", "row-index"]);
            htmlContext.original_column = htmlContext.original_column
              || lastHtmlAttribute(nearbyHtml, ["data-column-index", "data-col", "aria-colindex", "column-index"]);
            htmlContext.source_record_key = htmlContext.source_record_key
              || lastHtmlAttribute(nearbyHtml, ["data-record-id", "data-record-key", "data-row-id"]);
            htmlContext.source_sheet_key = htmlContext.source_sheet_key
              || lastHtmlAttribute(nearbyHtml, ["data-sheet-id", "data-table-id", "data-view-id"]);
            found.push(normalizeLinkCandidate({
              raw_url: anchor[1],
              link_text: anchor[2].replace(/<[^>]+>/g, " "),
              extraction_path: path,
            }, htmlContext));
          }
        } else if (child && typeof child === "object") {
          if (/^(?:recordMap|recordsById)$/i.test(key) && !Array.isArray(child)) {
            Object.entries(child).slice(0, 50000).forEach(([recordId, record], index) => {
              if (!record || typeof record !== "object") return;
              queue.push({
                value: record,
                path: `${path}.${recordId}`,
                depth: item.depth + 1,
                context: {
                  ...context,
                  source_record_key: recordId,
                  original_row: String(index + 1),
                },
                record_map_record: true,
              });
            });
            continue;
          }
          const childContext = { ...context };
          if (item.record_map_record && key !== "meta") childContext.original_column = key;
          queue.push({ value: child, path, depth: item.depth + 1, context: childContext, array_name: key });
        }
      }
    }
    const deduped = new Map();
    for (const link of found) {
      if (!link.link_url && link.link_kind !== "javascript_unresolved") continue;
      if (!deduped.has(link.link_record_key)) deduped.set(link.link_record_key, link);
    }
    return { links: [...deduped.values()], visited_nodes: visited };
  }

  function targetQueueKey(link) {
    if (link.target_document_id) {
      return `document:${link.target_document_id}:${link.target_sheet_or_table_id || "*"}`;
    }
    return `url:${link.link_url || link.link_record_key}`;
  }

  function createDiscoveryQueue(maxDepth = 3) {
    return { schema_version: "jobradar.discovery-queue/v1", max_depth: maxDepth, items: [], target_keys: {} };
  }

  function enqueueDiscovery(queueState, links, options = {}) {
    const depth = Number(options.depth || 0);
    const ancestors = new Set(options.ancestor_document_ids || []);
    const now = options.captured_at || new Date().toISOString();
    for (const link of links) {
      const targetKey = targetQueueKey(link);
      const lineage = {
        discovered_from_document: link.source_document_key,
        discovered_from_sheet_or_table: link.source_sheet_key,
        row: link.original_row,
        column: link.original_column,
        source_record_key: link.source_record_key,
        link_record_key: link.link_record_key,
        target: link.link_url,
      };
      const existingIndex = queueState.target_keys[targetKey];
      if (existingIndex !== undefined) {
        const existing = queueState.items[existingIndex];
        if (!existing.lineage.some((item) => item.link_record_key === lineage.link_record_key)) existing.lineage.push(lineage);
        continue;
      }
      let status = "queued";
      let reason = null;
      if (depth >= queueState.max_depth) {
        status = "depth_skipped";
        reason = "recursive_depth_limit";
      } else if (link.target_document_id && (ancestors.has(link.target_document_id)
          || link.target_document_id === link.source_document_key)) {
        status = "cycle_skipped";
        reason = "document_cycle";
      } else if (!link.link_url) {
        status = "unresolved_skipped";
        reason = "no_final_business_url";
      }
      const item = {
        target_key: targetKey,
        target_url: link.link_url,
        target_document_id: link.target_document_id,
        target_sheet_or_table_id: link.target_sheet_or_table_id,
        queue_kind: link.link_kind === "supported_document" ? "document_capture" : "detail_capture",
        depth,
        status,
        reason,
        attempts: 0,
        lineage: [lineage],
        checkpoint: { status, updated_at: now, snapshot_sha256: null, receipt: null },
      };
      queueState.target_keys[targetKey] = queueState.items.length;
      queueState.items.push(item);
    }
    return queueState;
  }

  root.JobRadarCaptureCore = {
    SENSITIVE_KEY,
    sanitizeUrl,
    targetIdentity,
    normalizeLinkCandidate,
    extractLinks,
    createDiscoveryQueue,
    enqueueDiscovery,
  };
}(globalThis));
