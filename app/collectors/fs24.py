# -*- coding: utf-8 -*-
"""飞书·24–26届校招(fs24) 适配器。登录态来源, 需客户端同步真实导出。"""
from . import SourceAdapter, SourceUnavailable, SourceParseError, parse_feishu_records

class FS24Adapter(SourceAdapter):
    id = "fs24"
    name = "飞书·24–26届校招"
    requires_login = True
    capability = "client_sync"

    def collect(self, **opts):
        raw = self._load_raw("JOBRADAR_COLLECT_FS24", opts)
        try:
            return parse_feishu_records(raw, self.id)
        except SourceParseError:
            raise
        except Exception as e:
            raise SourceParseError(self.id, f"飞书记录解析异常: {e}")
