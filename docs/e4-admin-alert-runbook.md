# E4 管理员告警隔离运行手册

此候选从公开 `71bc93aa` 和 BE `a69fb417`、`8d8332ef` 固定输入派生。默认 `api.entrypoint:app` 不注册告警 API；普通 `docker/nginx.conf` 对 `/admin/alerts` 及其子路径返回 404。测试组合显式 `APP_ENV=test`、`PTBE_E4_ADMIN_ALERT=1`，以真实 Cookie、Origin、CSRF 和服务器端 `mail_admin` 角色核权。

## 责任与接收链

告警管理员在系统设置页 `/admin/alerts/` 维护独立的接收邮箱，并确认故障记录；工程值守者维护探针、私有账本和接收端；发布负责人决定何时启用、暂停和回退。收件邮箱与 E3 发件设置是两项配置。`accepted` 只表示当前传输层受理，不能表示信箱实际收到或管理员已确认；`unknown` 不自动重发，值守者需查独立接收证据再决定人工处置。故障与恢复共享事件 ID，确认记录独立于投递状态。

## 本机合成启动

仅使用 I1 分配的 ALERTENG 独占项目、`10.254.224.0/24` 地址池和回环 `29560–29579`。运行目录保存私有 `.env`，权限为 0600，不入仓。使用 `docker/api.e4-alert.Dockerfile` 从已缓存的固定 API 依赖镜像离线构建，再将 `docker/compose.e4-alert.yaml` 复制到 I1 工作区，通过 `resources.py preflight` 和 `resources.py start` 统一入口启动。Compose 的 PostgreSQL、API、探针 worker、独立 SMTP 测试接收端及 Web 分属独占网络和卷；仅 Web 预期绑定回环端口。`alert_init` 在私有卷创建 0600 账本，API 和 worker 均读取该账本。合成测试绝不接 163 或任何真实收件人。

测试工作者 `api.e4_alert_sink_worker` 仅向独占内网 `sink:2525` 投递。接收端 `api.e4_alert_sink` 把已收事件 ID 和阶段写入另一份 0600 收据文件，供与发送端账本分别比对。BE 固定的 `api.e4_alert_worker --transport capture` 仍可用；`--transport smtp` 仅在显式测试开关、仓外 0600 三类引用、当前已验证 E3 revision 和收件白名单齐备时构建服务，当前没有真实 163 接入证据。

## 运行检查与异常边界

先核 PostgreSQL `001–018_verified` readiness、默认关闭 404、同源页面/JS 及有权设置保存；再核 worker 独立故障/恢复事件、接收端两条对应收据、确认审计和重复故障不重发。负例包括无权角色、错误 Origin/CSRF、账本缺失、配置缺失、传输未知。若 API 与业务库同时失效，worker 可持久记录并用测试接收端发信，但正式 SMTP 发件引用当前存业务库，无法保证库故障时取得该引用，此时必须按 `unknown` 处置；正式外部告警链尚未签收。

本次 ALERTENG 首轮内网 ingress 的 Web 宿主回环端口未绑定；同一项目一次定点改为普通 ingress 后，Web 因启动时解析不到 `api` 而退出。依两败规则保留现场，未第三次修复或重跑。容器内 API/PG 和独立 SMTP 接收链验证单列，不能称正常同源页面已通过。重新实现同源入口需新任务及新独占环境；本候选不推送或部署。

## ALERT-RESOURCE-GATE 独立验收资源

后继资源门禁只接受 `APP_ENV=test` 及 I1 的 `alerteng`、`alertqa`、`alertux` 项目名格式；实际项目 ID、网络和端口仍须由 I1 `registry.json` 与 `resources.py preflight/start` 核准，名称格式本身不授予项目使用权。QA 与 UX 分别使用其真实登记名，不伪装 ENG。Compose 必须从本组登记传入 `E4_ALERT_INTERNAL_SUBNET`、`E4_ALERT_INGRESS_SUBNET` 两段不同 /28，Web 回环端口在本组范围内；测试私有 `.env` 留在各自工作区，不能进仓。此后继仅修独立资源门禁，不修上节已停线的 ALERTENG Web 代理，也不提供同源页面通过结论。

## 公开 CI 与回取

`v2-ci.yml` 在原隔离烟测后追加告警 API、离线假 SMTP 和资源门禁用例。`k3_ci_source_artifact.py` 的同 SHA 归档同时包含现行 API/Web 源码及告警独占 Docker 配置、输入清单和本手册；制品只含公开仓库的 Git 文件，不含 I1 工作区、私有账本、收据、账号或邮件引用。CI 通过代表仓内离线及原有业务检查，不代替独立 QA 的 PG/Nginx 模拟收件链、HTTPS/生产代理或真实邮箱送达。只有 GitHub 对实际提交完成运行且回取校验成功，才能记录为该 SHA 的远端通过。
