# 本地到云端同步

需要登录的表格由本地可信客户端读取，云端只接收标准化快照：

```text
本地已登录环境 -> HMAC/HTTPS 增量数据包 -> /api/sync/upload
             -> 原子 staged snapshot -> sync-cron -> 生产兼容导入
```

本地包继续保留 `source_id`、`batch_id`、`sheet_name`、`row_number`、文件哈希和数据包哈希。云端不会接收第三方密码、Cookie、验证码或浏览器档案。

上传支持 `idempotency_key` 和 `dry_run=true`。服务端验证来源白名单、时间戳、nonce、HMAC、体积限制后，使用 `sync_upload_receipts` 保存不可变收据。相同幂等键和 payload 返回原收据，不重复创建快照；不同 payload 使用同一幂等键返回冲突。非 dry-run 使用临时文件和原子重命名，之后由 `sync-cron` 处理。

0 条上传、异常下降、授权失效和导入中途失败都不会清空上一次成功数据。异常只进入同步审计和需要重新授权状态。
