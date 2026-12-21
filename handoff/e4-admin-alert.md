# E4 管理员邮件告警接件

独占候选从公开 `71bc93aa` 派生。测试环境显式 `PTBE_E4_ADMIN_ALERT=1` 并向 `create_app(alert_factory=...)` 注入独立 `AlertService`，默认产品不注册路由。先用 `AlertService.install(<独立受限路径>)` 创建私有告警账本；独立 worker 进程持有同一文件，持续探测服务 `/api/v1/readiness`，即使 API 进程停止仍记录故障。无网络模拟入口：`APP_ENV=test PTBE_E4_PROBE_HOST=api python -m api.e4_alert_worker --transport capture --store <账本> --url http://api:8000/api/v1/readiness --service api --capture <模拟收件文件>`。地址主机必须等于配置，容器应在独占网络。可用 `--once` 做单轮探针。前端将 `web/admin-alerts/` 同源挂到 `/admin/alerts/`，其 API 必须由主应用真实会话提供。

明确受控的 SMTP 入口：`APP_ENV=test PTBE_E4_SMTP_ENABLE=1 PTBE_E4_PROBE_HOST=api python -m api.e4_alert_worker --transport smtp --store <账本> --url http://api:8000/api/v1/readiness --service api --database <业务库连接> --catalog <仓外0600引用目录>`。`--catalog` 是服务端 JSON，仅有 `credentials`/`allowlists`/`authorizations` 三组预登记别名到仓外私有文件的映射；HTTP 请求不提供路径。worker 每次投递前读取 E3 当前已启用、已验证、revision 相等的 163 发件配置，逐项解析凭据、收件白名单和授权引用，再核管理员告警设置的当前收件人必须在白名单中。任一设置缺失/改版/不一致拒发。该模式在本卡只以猴子补丁假 SMTP 测试，未连接真实 163；生产环境入口仍关闭。捕获与 SMTP 模式相互排斥，`--transport` 必填。

系统设置中的管理员收件邮箱存入独立告警账本，与 E3 `sender`/SMTP 凭据引用不同。PUT 使用当前 revision 与幂等键；读写要求已核验 Cookie，写要同源 Origin 与 CSRF；`authority(actor)` 必须从受控管理员权源查询，不能由客户端选角色。事件表每个服务仅允许一条未恢复故障；重复故障更新时间但不重发。恢复写入原事件的恢复时间并产生一次恢复通知。worker 先持久 claim，再尝试发送；明确拒绝、受理和未知分别记账。中断的 `sending` 在重启后标为 unknown，不自动重发，避免重复轰炸。管理员确认只增加 `ack_by/ack_at` 和审计，独立于 SMTP 结果。

当前模拟 adapter 的 `accepted` 只证明私有捕获文件收到，不能代表 SMTP DATA、真实信箱或管理员确认。E3 的 `Smtp163Transport` 认证、TLS、引用解析和拒绝分类可由显式 `SmtpAlertTransport`/`CurrentSmtpSnapshot` 接入；本卡没有启用 163 或外发。真实 SMTP 配置存在业务库，若业务库与 API 同时故障，读取当前发件设置会失败并记 unknown；此风险需 ENG 在生产权源/独立快照设计中解决，不能把此版签作业务库全停仍可发信。外部账本是新的隔离存储，PG/非 owner、真实配置和部署角色仍待 ENG/QA。

本机模拟证据：缓存 Python 3.12 API 镜像、`--network none`、只读挂载代码，`PYTHONPATH=/app:/app/api PTBE_DATABASE=/tmp/import.sqlite python -m unittest api.tests.test_e4_admin_alert api.tests.test_e4_alert_worker_transport -q`，3 项通过。真实 TestClient 校验设置、错角色、CSRF、版本同键、故障重复、模拟接收两条、恢复时间、确认审计；另核配置缺失拒绝和传输未知不重发。SMTP 模式由正常 `build_service` 入口取当前 E3 配置与别名/白名单，无网络假 SMTP 核故障/恢复两次调用、E3 改版后拒发及未启用 SMTP 模式拒启。静态页面 `node --check web/admin-alerts/index.js` 通过。页面尚未在 ENG 的正常代理入口和浏览器中同版验证。

UX-D01 窄修：管理员键盘确认事件后，页面刷新并将焦点交给同事件的“管理员已确认”状态文本；异步失败时原确认按钮保留，便于重试。`node --check` 已过，真实 Firefox 同版回验留 UX/ENG。
