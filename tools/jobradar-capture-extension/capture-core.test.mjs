import assert from "node:assert/strict";
import "./capture-core.js";

const core = globalThis.JobRadarCaptureCore;

const source = {
  source_document_key: "DQUNxdHRXcndkeHFK",
  source_sheet_key: "986nx3",
};

const payload = {
  rows: [
    {
      rowIndex: 27,
      recordId: "record-27",
      cells: [
        {
          columnIndex: 8,
          richText: [
            { text: "公司官网", hyperlink: "https://careers.example.com/jobs/100?token=secret&from=sheet" },
            { text: "投递岗位", link: { text: "申请", url: "https://jobs.lever.co/example/200" } },
            { text: "关联表", href: "https://docs.qq.com/sheet/DSm5KSWxoYUNvcnJu?tab=jbc2ep" },
          ],
        },
      ],
    },
  ],
};

const extracted = core.extractLinks(payload, source);
assert.equal(extracted.links.length, 3);
assert.deepEqual(extracted.links.map((item) => item.link_text), ["公司官网", "关联表", "申请"]);
assert.equal(extracted.links[0].link_url, "https://careers.example.com/jobs/100?from=sheet");
assert.equal(extracted.links[0].original_row, "27");
assert.equal(extracted.links[0].original_column, "8");
assert.equal(extracted.links[0].source_record_key, "record-27");

const supported = extracted.links.find((item) => item.link_kind === "supported_document");
assert.equal(supported.target_document_id, "DSm5KSWxoYUNvcnJu");
assert.equal(supported.target_sheet_or_table_id, "jbc2ep");

const javascriptLink = core.normalizeLinkCandidate({
  raw_url: "javascript:window.open('https%3A%2F%2Fjobs.example.com%2Fapply%2F300')",
  link_text: "点击投递",
  original_row: 28,
  original_column: 9,
}, source);
assert.equal(javascriptLink.link_kind, "javascript_resolved");
assert.equal(javascriptLink.link_url, "https://jobs.example.com/apply/300");

const queue = core.createDiscoveryQueue(2);
core.enqueueDiscovery(queue, [...extracted.links, supported], {
  depth: 0,
  ancestor_document_ids: [source.source_document_key],
  captured_at: "2026-07-30T12:00:00+08:00",
});
assert.equal(queue.items.length, 3);
assert.equal(queue.items.find((item) => item.target_document_id)?.queue_kind, "document_capture");
assert.equal(queue.items.find((item) => item.target_document_id)?.lineage.length, 1);

const cycleLink = core.normalizeLinkCandidate({
  raw_url: "https://docs.qq.com/sheet/DQUNxdHRXcndkeHFK?tab=986nx3",
  link_text: "回到本表",
  original_row: 29,
  original_column: 2,
}, source);
core.enqueueDiscovery(queue, [cycleLink], { depth: 1, ancestor_document_ids: [source.source_document_key] });
assert.equal(queue.items.find((item) => item.target_document_id === source.source_document_key)?.status, "cycle_skipped");

const deepLink = core.normalizeLinkCandidate({
  raw_url: "https://jobs.example.com/apply/400",
  link_text: "深层链接",
  original_row: 30,
  original_column: 2,
}, source);
core.enqueueDiscovery(queue, [deepLink], { depth: 2 });
assert.equal(queue.items.find((item) => item.target_url?.endsWith("/400"))?.status, "depth_skipped");

const serialized = JSON.stringify({ extracted, queue });
assert.doesNotMatch(serialized, /secret|token=|authorization|cookie/i);
assert.equal(core.sanitizeUrl("https://passport.example.com/login?next=/jobs"), null);
assert.equal(core.sanitizeUrl("https://careers.example.com/account/signin"), null);

const feishu = core.extractLinks({
  records: [{
    recordId: "rec-feishu-1",
    rowIndex: 5,
    fields: [{ columnIndex: 3, value: [{ text: "飞书投递", linkUrl: "https://jobs.example.cn/feishu/1" }] }],
  }],
}, { source_document_key: "base-doc", source_sheet_key: "tbl-one" });
assert.equal(feishu.links.length, 1);
assert.equal(feishu.links[0].link_text, "飞书投递");
assert.equal(feishu.links[0].source_record_key, "rec-feishu-1");

const wps = core.extractLinks({
  sheets: [{ sheetId: "sheet-15", rows: [{ row: 12, cells: [{
    column: 6,
    rowId: "wps-row-12",
    hyperlinks: [
      { text: "WPS 官网", href: "https://careers.example.cn/company" },
      { text: "WPS ATS", href: "https://jobs.example.cn/wps/2" },
    ],
  }] }] }],
}, { source_document_key: "wps-doc", source_sheet_key: "sheet-15" });
assert.equal(wps.links.length, 2);
assert.equal(wps.links[0].original_row, "12");
assert.equal(wps.links[0].original_column, "6");
assert.equal(wps.links[1].source_record_key, "wps-row-12");

const nestedTencent = core.extractLinks({
  data: JSON.stringify({
    related_sheet: JSON.stringify({
      rows: [{ rowIndex: 42, cells: [{ columnIndex: 6, recordId: "nested-row-42", value: [
        { text: "嵌套投递", href: "https://jobs.example.cn/nested/42?token=remove" },
      ] }] }],
    }),
  }),
}, { source_document_key: "nested-doc", source_sheet_key: "nested-sheet" });
assert.equal(nestedTencent.links.length, 1);
assert.equal(nestedTencent.links[0].link_text, "嵌套投递");
assert.equal(nestedTencent.links[0].original_row, "42");
assert.equal(nestedTencent.links[0].original_column, "6");
assert.equal(nestedTencent.links[0].source_record_key, "nested-row-42");

const htmlFeishu = core.extractLinks({
  html: '<tr data-row-index="17" data-record-id="html-row-17"><td data-column-index="4"><a href="https://jobs.example.cn/html/17?authorization=remove">HTML 投递</a></td></tr>',
}, { source_document_key: "html-doc", source_sheet_key: "html-table" });
assert.equal(htmlFeishu.links.length, 1);
assert.equal(htmlFeishu.links[0].original_row, "17");
assert.equal(htmlFeishu.links[0].original_column, "4");
assert.equal(htmlFeishu.links[0].source_record_key, "html-row-17");
assert.doesNotMatch(JSON.stringify({ nestedTencent, htmlFeishu }), /token=|authorization=/i);

const feishuRecordMap = core.extractLinks({
  viewShareEntity: {
    recordMap: {
      "rec-first": {
        fldCompany: { value: [{ text: "公司官网", link: "https://careers.example.cn/company/1" }] },
        fldNotice: { value: [{ text: "公告", link: "https://jobs.example.cn/notice/1" }] },
        meta: { createdBy: "sensitive-account-value" },
      },
      "rec-second": {
        fldApply: { value: [{ text: "立即投递", link: "https://jobs.example.cn/apply/2" }] },
      },
    },
  },
}, { source_document_key: "base-share", source_sheet_key: "tbl-share" });
assert.equal(feishuRecordMap.links.length, 3);
assert.deepEqual(feishuRecordMap.links.map((item) => [
  item.source_record_key,
  item.original_row,
  item.original_column,
]), [
  ["rec-first", "1", "fldCompany"],
  ["rec-first", "1", "fldNotice"],
  ["rec-second", "2", "fldApply"],
]);
assert.doesNotMatch(JSON.stringify(feishuRecordMap), /sensitive-account-value/i);
console.log("capture-core hyperlink gates passed");
