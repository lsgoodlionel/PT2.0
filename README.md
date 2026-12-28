# PT2.0

PT2.0 是一个世界树知识库和个人知识树应用。当前集成版包含目录和概念浏览、个人树与分支分享、邮箱核验、授权结构导出，以及知识包和来源权限的审核基础。数据与业务状态由独立环境管理。

## 本地运行

安装 Docker 和 Docker Compose v2。复制 `.env.example` 为本地 `.env`，设置独立的数据库密码，然后运行：

```sh
docker compose up -d --build
```

默认从 `http://127.0.0.1:18081` 访问 Web。服务就绪后，`/api/v1/readiness` 应报告 PostgreSQL 迁移 001–016 已核验。开发邮件捕获用于本地验证。

## 开发与验证

- `api/` 包含 API 和数据库迁移，`web/` 包含当前集成的 Web 资产。
- `scripts/` 包含合成测试和集成校验。GitHub Actions 的 V2 CI 在独立 Compose 项目中测试 PostgreSQL 与同源 HTTP。
- `candidates/` 包含独立运行的投递租约和会话管理候选。会话管理前端使用合成数据预览。当前应用保持现有路由。
- [查看集成范围和候选验证方式](docs/v2-integration-status.md)。

## E4 CI 恢复制品候选

V2 CI 的业务检查通过后，工作流归档同提交的默认运行源文件、前端许可通知、已测镜像 ID、上游镜像摘要及 SHA-256。独立作业下载同 SHA 制品并对照 Git 对象核验。公开制品只含源码与引用，目标隔离环境的完整镜像、配置和备份另行准备。默认 Web 资产通过 `python3 scripts/check_k3_default_web.py` 核验。

## E4 撤权恢复候选

备份后撤权的独立权源、恢复时最低 revision 校验和受控回切步骤见 [运行手册](docs/e4-revocation-runbook.md)。该能力需显式配置；公开 CI 对合成 A/B 旧快照与撤权后的恢复行为运行隔离测试。目标 PostgreSQL、代理、权限及独立 QA 验收由新隔离环境另行执行。

### 我的知识库

登录后进入 `/app/my-trees` 可列出、打开自己的已保存树。列表从 `GET /api/v1/personal-trees` 读取当前会话所属的树，按最近更新时间排列，响应仅含树 ID、标题及当前修订。管理员的个人树也遵守相同的归属规则。读取失败时页面提供重试入口。
