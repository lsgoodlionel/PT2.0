# C2 精确基线链消费契约

此目录是独立 `BE-C2` 输入快照。`kb-package-v1.schema.json` 的 manifest 在 schema_version 1 下兼容增加 `base_package_id`、`base_digest_sha256`；若使用精确链，两字段必须同时存在，且 `base_package_version` 必须非空。三字段必须分别匹配隔离 staging 内基线包的 ID、摘要和版本。先 stage v0.3，再 stage 带三字段的 C2p1；基线缺失、版本或摘要不符时拒绝整个新包的 staging 事务。相同包 ID/数据摘要而 manifest 链不同也拒绝。

KB 原始 C2p1 保持原样，仍可进入 staging 和查看结构差异；其 manifest 只有 `base_package_version`，所以 `lineage_verified=false`、`baseline_lineage_unverified`，不得解释为已证继承。`GET /api/v1/ops/kb/packages/{package_id}/preview` 增加 `base_package_id`、`base_digest_sha256`、`lineage_verified`；`can_compare=true` 只代表可计算结构差异。查询参数 `baseline_id` 若与包内精确 ID 不同，结果为 `can_compare=false`、`version_conflicts=["baseline_id_conflict"]`。此路由没有写操作。

`c2-lineage-v1.json` 是从原 v0.3、C2p1 只读输入生成的合成数据库样例，逐项记录原始摘要、三字段、两条新增收录、14 条来源许可未决、发布门禁和公共表零写入。FE/QA 可通过 OpenAPI 读响应模型，通过 `python3 -m ptbe.verify_c2_lineage` 核验样例。现有来源许可、正式双审和政策仍未完成；精确结构继承链不会产生发布资格。
