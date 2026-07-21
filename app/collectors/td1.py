# -*- coding: utf-8 -*-
"""腾讯文档·2027届校招信息汇总表(td1) 适配器。登录态来源, 需客户端同步真实导出。"""
from . import SourceAdapter, SourceUnavailable, SourceParseError, parse_tencent_grid

class TD1Adapter(SourceAdapter):
    id = "td1"
    name = "腾讯文档·2027届校招信息汇总表"
    requires_login = True
    capability = "client_sync"

    def collect(self, **opts):
        raw = self._load_raw("JOBRADAR_COLLECT_TD1", opts)
        # 真实导出: parse_td_grid.py 产物为 list[grid record]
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
