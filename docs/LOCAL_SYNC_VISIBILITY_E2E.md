# 本地同步到普通用户可见岗位 E2E

结论：**PASS**

执行时间：2026-07-25  
测试入口：`python3 tests/test_local_sync_visibility_e2e.py`  
数据范围：临时 SQLite 测试数据库，本机回环 HTTP 服务，不访问云端；测试结束自动删除。

## 生产一致配置

- `ENABLE_HYBRID_JOB_READ=1`，仅将普通测试账号加入 `HYBRID_READ_TEST_EMAILS`
- `ENABLE_FRESH_GRADUATE_VIEW=0`
- `ENABLE_PREVIOUS_GRADUATE_VIEW=0`
- `ENABLE_AUDIENCE_FILTERING=0`
- `ENABLE_OFFICIAL_PRIMARY_SWITCH=0`
- `JOBRADAR_RECONCILE_MODE=0`，便于本次独立批次准确统计新增和更新

普通用户通过邀请注册，角色确认是 `user`，没有使用超级管理员预览接口。

## 测试批次

上传 `td1` 正式来源结构，共 7 条输入、6 个唯一 `job_id`：

1. 全新公司、字段不完整的新岗位；
2. 已有公司的全新岗位；
3. 已有岗位的字段补全更新；
4. 招聘资格未知岗位；
5. 两个标题和地点相同、尚未确认重复的岗位；
6. 一条与批次中已有来源记录完全相同的重复记录。

## 正式链路

```text
client_sync.build_snapshot/sign_payload/upload_snapshot
  -> POST /api/sync/upload dry-run
  -> POST /api/sync/upload real
  -> 相同 idempotency_key 与 payload 重传
  -> app/job_radar.py sync-cron
  -> GET /api/v2/jobs
  -> GET /api/v2/jobs/:job_id
```

dry-run 只产生上传收据，不产生岗位、来源记录或导入批次。首次真实上传只产生一个 staged snapshot；相同幂等键重传返回 `replayed=true`，没有第二个 staged snapshot 或导入批次。

`sync-cron` 实际结果：

```text
event=processed
new=5
changed=1
sources=['td1']
```

## 数量对比

| 指标 | 上传前 | 上传后 | 变化 |
|---|---:|---:|---:|
| 生产岗位 | 2 | 7 | +5 |
| 来源记录 | 2 | 7 | +5 |
| 独立可见岗位 | 2 | 7 | +5 |
| 有效可见岗位 | 2 | 7 | +5 |
| canonical 岗位 | 1 | 1 | 0 |
| canonical 可见叠加岗位 | 1 | 1 | 0 |
| legacy 透传岗位 | 1 | 6 | +5 |
| 来源导入批次 | 0 | 1 | +1 |
| 上传收据 | 0 | 2 | dry-run + real |
| 投递关系 | 1 | 1 | 0 |

批次输入 7 条，唯一岗位 6 条，其中 1 条更新已有岗位，5 条新增，完全相同记录跳过 1 条。

## 验证结果

1. 全新公司及信息不完整岗位正常写入并可见。
2. 信息不完整岗位返回 `information_status=partially_public` 和字段待补充提示。
3. 资格未知岗位在普通用户“全部岗位”可见，没有归入普通社招后隐藏。
4. 已有公司的新岗位可见。
5. 已有岗位仍使用原 `job_id`，详情要求更新，没有新增重复岗位。
6. 两个可能重复岗位使用不同 `job_id`，审核前分别可见。
7. 相同 `idempotency_key` 重传没有新增第二批、来源记录或岗位。
8. 5 个新增来源记录全部关联各自 legacy 透传岗位。
9. 全部查询来自普通用户 `/api/v2/jobs` 和详情接口。
10. 关闭 Hybrid 后 canonical 测试岗位恢复 legacy 标题，新增岗位仍全部可见。
11. 再开启 Hybrid 后 canonical 覆盖标题恢复，岗位总量保持 7。
12. 上传前已存在的岗位 ID、投递记录及原历史行保持不变。
13. `sync-cron` 完成后，在同一后端服务进程、未重启、未重新构建前端的情况下立即查询到新增数据；当前读取链路没有需要手动失效的岗位列表缓存。

Feature Flag 是进程环境配置，开关验证通过受控重启服务完成；数据上传后的可见性验证没有重启服务。

## 自动化

回归脚本：

```bash
python3 tests/test_local_sync_visibility_e2e.py
```

脚本任一断言失败返回非零退出码，并输出具体 traceback；成功输出 JSON `result=PASS` 和前后计数。
