# 同步安全模型

- 传输：仅允许 HTTPS；请求体为 JSON，大小受 `SYNC_MAX_BODY_MB` 限制。
- 认证：HMAC-SHA256，签名覆盖排序后的完整 payload；服务端不记录密钥或快照正文。
- 防重放：`timestamp` 在 `SYNC_TS_TOLERANCE` 内，`nonce` 写入 `sync_nonces` 并设置 TTL。
- 幂等：`sync_upload_receipts(idempotency_key,payload_hash)` 确保重试不会产生第二个批次。
- 原子性：先写 `.tmp`，再 `os.replace`；解析和导入失败不留下完成快照。
- 访问边界：只接受 `config.SOURCES` 白名单来源；本地客户端不能直连数据库。
- 数据保护：旧表格批次、原始 payload、岗位主键和用户关系不删除、不覆盖。
- 回滚：关闭 hybrid flag；同步异常时继续使用 last-known-good snapshot；数据库恢复使用现有备份/restore 流程。
