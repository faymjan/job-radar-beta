# -*- coding: utf-8 -*-
"""飞书·小林多附表(xiaolin) 适配器。登录态来源, 需客户端同步真实导出。"""
from . import SourceAdapter, SourceUnavailable, SourceParseError, parse_xiaolin

class XiaolinAdapter(SourceAdapter):
    id = "xiaolin"
    name = "飞书·小林多附表"
    requires_login = True
    capability = "client_sync"

    def collect(self, **opts):
        raw = self._load_raw("JOBRADAR_COLLECT_XIAOLIN", opts)
        try:
            return parse_xiaolin(raw, self.id)
        except SourceParseError:
            raise
        except Exception as e:
            raise SourceParseError(self.id, f"小林归一化解析异常: {e}")
