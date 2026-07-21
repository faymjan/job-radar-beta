# -*- coding: utf-8 -*-
"""腾讯文档·2027秋招提前批+正式批(td4) 适配器。登录态来源, 需客户端同步真实导出。"""
from . import SourceAdapter, SourceUnavailable, SourceParseError, parse_tencent_grid

class TD4Adapter(SourceAdapter):
    id = "td4"
    name = "腾讯文档·2027秋招提前批+正式批"
    requires_login = True
    capability = "client_sync"

    def collect(self, **opts):
        raw = self._load_raw("JOBRADAR_COLLECT_TD4", opts)
        if isinstance(raw, dict):
            records = raw.get("records") or raw.get("jobs") or []
        else:
            records = raw
        try:
            return parse_tencent_grid(records, self.id)
        except SourceParseError:
            raise
        except Exception as e:
            raise SourceParseError(self.id, f"grid 解析异常: {e}")
