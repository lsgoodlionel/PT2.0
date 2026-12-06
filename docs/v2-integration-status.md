# V2 集成范围

当前应用基线包含 PostgreSQL 001–016、知识浏览和分页、同源认证、H01 邮箱核验、个人树和分支分享、H02 授权结构导出，以及知识来源逐用途授权的审核基础。现有集成流水线包含独立的 PostgreSQL 和 Nginx 合成环境。

## 独立候选

| 路径 | 内容 | 验证入口 |
| --- | --- | --- |
| `candidates/delivery_candidate_r24` | 投递意图、重试和租约模型。以 SQLite 和模拟供应商执行。 | `python3 -m unittest delivery_candidate_r24.test_model delivery_candidate_r24.test_leases` |
| `candidates/delivery_candidate_r28` | PostgreSQL 多 worker 领取、过期接管、旧领取拒绝与提交回滚。 | `python3 -m unittest delivery_candidate_r28.test_pg` |
| `candidates/session_candidate_r28` | 会话列表、公开会话 ID、撤销、审计与幂等。采用合成 SQLite 服务层。 | `python3 -m unittest session_candidate_r28.test_service` |
| `candidates/frontend-session-preview` | 会话管理前端合成预览。 | `npm ci` 后运行 `npm run build:session-preview` |

前三个命令在 `candidates/` 下执行。PostgreSQL 候选测试使用本地 `postgres:16-alpine` 镜像和独立临时卷。前端命令在前端候选目录内执行。

投递候选使用模拟供应商。账号会话候选的正式迁移、产品 HTTP 接线和正式前端联调仍待验证。
