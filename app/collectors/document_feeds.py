# -*- coding: utf-8 -*-
"""Additional user-authorized WPS/Tencent recruitment table exports."""
from . import SourceAdapter, SourceParseError, parse_tabular_export


DOCUMENT_FEEDS = {
    "wps_summary": {
        "name": "WPS·求职信息汇总表",
        "env": "JOBRADAR_COLLECT_WPS_SUMMARY",
    },
    "td_spring26": {
        "name": "腾讯文档·2026届春招汇总表",
        "env": "JOBRADAR_COLLECT_TD_SPRING26",
    },
    "wps_foreign_june": {
        "name": "WPS·校招外企岗位六月指南",
        "env": "JOBRADAR_COLLECT_WPS_FOREIGN_JUNE",
    },
    "wps_foreign_july": {
        "name": "WPS·校招外企岗位7月指南",
        "env": "JOBRADAR_COLLECT_WPS_FOREIGN_JULY",
    },
    "fs27_early": {
        "name": "飞书·27届秋招提前批招聘信息汇总表",
        "env": "JOBRADAR_COLLECT_FS27_EARLY",
    },
    "td27_delivery": {
        "name": "腾讯文档·2027校招投递表",
        "env": "JOBRADAR_COLLECT_TD27_DELIVERY",
    },
}


class DocumentFeedAdapter(SourceAdapter):
    requires_login = True
    capability = "client_sync"

    def __init__(self, source_id):
        if source_id not in DOCUMENT_FEEDS:
            raise KeyError(source_id)
        spec = DOCUMENT_FEEDS[source_id]
        self.id = source_id
        self.name = spec["name"]
        self.env_var = spec["env"]

    def collect(self, **opts):
        raw = self._load_raw(self.env_var, opts)
        try:
            return parse_tabular_export(raw, self.id)
        except SourceParseError:
            raise
        except Exception as exc:
            raise SourceParseError(self.id, f"文档表格解析异常: {exc}")
