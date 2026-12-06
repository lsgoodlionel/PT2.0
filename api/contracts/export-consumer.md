# Graph export v1：FE / QA 消费约定

1. 只对已登录且邮箱已核验的同源会话调用 `POST /api/v1/exports`。传 `schema_version=1`、`root_category_id`、`format=json|csv`，头带 `Idempotency-Key` 与 `X-CSRF-Token`；Cookie 为 `pt_session` 与 `pt_csrf`。响应 201 提供 `export_id`、数量、十分钟到期时间与 `download_path`，不含内容。重复同键同请求返回原 ticket；请求或当前可导出内容变化时返回 409。
2. `GET download_path` 必须带当前会话；下载时重新过滤根分类、节点、边、字段与来源。无权、撤权、内容修订改变、到期或不同用户均返回同形 404；失去会话返回 401。前端不得缓存旧文件 URL 或把先前 ticket 数量当当前授权结果。再次导出请换幂等键。
3. JSON 下载遵循 `export-v1.schema.json`，`schema_version=1`；每个节点带 `revision_id`，`fields` 只含获准字段；每条边只连接本次可导出的两个节点且来源获准。CSV 为 UTF-8 BOM，固定列 `schema_version,kind,id,from_id,to_id,source_id,field,value,revision_id`；每行 `schema_version=1`。`node_source` 行连接节点和获准来源，边行也带 `source_id`，Excel 公式前缀经文本转义。字段缺授权时省略；无字段但已授权的节点/边以空 `field/value` 的身份行保留。
4. 服务器导出授权记录默认拒绝，并可按等级、领域和有效期收紧；对象可读不代表可导出。当前来源表尚无正式许可决定，真实来源的导出授权需经 KB/运营核验后才能写入。此卡只使用合成授权样例，不提供授权管理路由、真实资料出口或 W4 权益扣额。
5. 错误：匿名 401 `AUTH_REQUIRED`；隐藏根、其他人的 ticket、过期/撤权/内容变化 404 `RESOURCE_NOT_FOUND`；可见范围无获准节点 403 `EXPORT_NOT_ALLOWED`；幂等冲突 409 `EXPORT_CONFLICT`；格式/版本错误 422 `VALIDATION_FAILED`；超出节点/边/来源上限 413 `EXPORT_TOO_LARGE`。
