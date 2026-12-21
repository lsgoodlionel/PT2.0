# E4 撤权恢复独占候选

父版 `7393db835e70f14931952f091dece84938a33046`。仅供新隔离卷复验，未进入主线或目标 VM。无正式迁移、外发或真实账号。独立会话权源为备份范围外的受限 SQLite 文件；API 启用后逐次核 Cookie 哈希与属主。旧库中不在权源的会话 401，权源不可用 503；合成 Bearer 在该模式下拒绝。

## 受控步骤

1. **首选演练**：源端创建 A/B 后、制作备份前，先将两者登记到备份外的同一独立权源，再由接入本候选的源端服务备份。源端随后注销 B；HTTP 200 表示独立权源已持久撤权。停止源数据卷及 API，恢复端只拿旧备份和这份独立权源，不再查询源库、不重签 A。恢复前在备份外可信记录保存撤 B 后的账本 revision，并把本次已校验备份摘要与唯一 realm 绑定。
2. 恢复实例配置 `PTBE_E4_REVOCATION_LEDGER`、`PTBE_E4_REVOCATION_REALM`、`PTBE_E4_REVOCATION_MIN_REVISION`（撤 B 后 revision），使用同一账本。应用启动检查 realm、最低 revision 与 0600 文件权限；缺失/陈旧/错配拒启。运行中失联，受控请求 503。代理维持维护态，待新卷 A200/B401 核证后切入。
3. 新登录在业务库提交后登记会话哈希，登记失败不发 Cookie。注销、单撤、撤其他与找回成功先写独立撤权，再写业务库；业务事务失败保守撤权，重试幂等。回切源端使用同一权源和版本下限。未接线的认证或撤销入口保持关闭。

## 边界

账号激活、管理员直接 SQL 及其他未接线凭据不在此候选验收范围。realm 与备份摘要由运维受控绑定；候选尚未对目标备份做独立密码学证明，独立账本及最低 revision 的可信记录不能同时回退。未配置本候选的旧默认实例可能按旧库放行，代理必须隔离。目标 VM、PG 非 owner、跨实例和同一入口回切需 ENG/QA/03 新卷验收；原 E4-HOME 现场保留。

既有活跃会话迁移是单列上线动作：在旧源端仍可信、旧写入口已停时，才可执行 `APP_ENV=test python -m api.e4_revocation_admin --source-fenced --realm <备份绑定标识> --ledger <独立受限路径> --database <源库>`。命令只读可信源库并登记当前有效会话，跳过已撤会话；不得在恢复库运行，不得用于替代上述首选演练。账本 0600，不打印会话哈希，已有账本不能重建。

本机合成入口：缓存 Python 3.12 API 镜像、无网络、只读挂载候选，`PYTHONPATH=/app:/app/api PTBE_DATABASE=/tmp/import.sqlite python -m unittest api.tests.test_e4_revocation_restore api.tests.test_recovery_http_r16 -q`。一次性 SQLite 核首选 A/B 旧快照与备份后注销、独立权源事后迁移、失联 503、陈旧版本拒启和新会话。首选恢复阶段不查询源库。
