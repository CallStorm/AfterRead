# 掩卷 · 本地开发与 M0 验收

本机开发版提供账号管理、[书架和阅读足迹](reading.md)。首次登录前需要[创建管理员](accounts.md)。想体验完整阅读流程，请打开[离线原型](prototype/阅读秘书.html)，它只使用浏览器中的示例数据。

## 本地启动

准备 uv、Docker 和 Docker Compose v2。在 Windows 上请选择 Linux 容器。以下命令从仓库根目录执行。首次构建需要联网下载开源依赖，无需模型密钥。

先在本机生成三组不同的开发口令。项目中已有 `deploy/afterread/.env` 时跳过生成命令。该文件已被 Git 忽略。

```powershell
uv run --no-project python -c "import secrets; open('deploy/afterread/.env', 'x').writelines('AFTERREAD_DEV_' + role + '_PASSWORD=' + secrets.token_hex(32) + '\n' for role in ('DB','MIGRATE','APP'))"
```

启动本地开发环境。

```powershell
docker compose -f deploy/afterread/compose.dev.yaml up --build -d --wait --wait-timeout 120
```

打开 [本地书房](http://127.0.0.1:18080/)。如果修改了 `AFTERREAD_DEV_WEB_PORT`，请用设置后的端口。

从 M2.1 起，Compose 在内部网络运行 SeaweedFS，自动生成存储密钥。宿主机不开放对象存储端口。保留数据库、`storage-data` 和 `storage-keys` 三个卷，避免执行带 `--volumes` 的停止命令。

仅在本机开放端口。示例中的开发数据库与应用分别使用 `127.0.0.1:15432` 和 `127.0.0.1:18000`，可在 [.env.example](../deploy/afterread/.env.example) 中查看覆盖变量。后台迁移进程成功后会正常退出。检查或停止环境时可以执行下面的命令，停止后保留数据库卷。

```powershell
docker compose -f deploy/afterread/compose.dev.yaml ps --all
docker compose -f deploy/afterread/compose.dev.yaml down
```

首次启动会在空卷中创建角色。后续启动请沿用原来的口令。检查数据库连接问题时，应先核对本机配置与卷的来源，避免误删已有数据。

## 运行检查

完整检查需要 uv、Python 3.13 或更高版本、Node.js 24、npm 和正在运行的 Docker。首次运行浏览器测试前安装 Chromium，已有本机 Chrome 时也可以直接使用。数据库与浏览器测试会各自启动独立的 Compose 项目，使用随机端口与临时口令，结束后移除本次的容器和数据卷。

```powershell
uv run --no-project --script docs/api/check_contract.py
uv run --no-project --script docs/superpowers/plans/check_plan.py
uv run --locked --project backend pytest backend/tests -q
npm --prefix web ci
npm --prefix web run build
uv run --locked --project backend playwright install chromium
uv run --locked --project backend pytest e2e -q
```

运行中的应用只使用受限数据库角色。Alembic 负责业务版本，Oban 的表使用独立 schema。API 与后台工作进程使用同一个镜像，任务通过 [Oban 事务入队](https://oban.pro/docs/py/enqueueing_jobs.html)写入业务连接。Windows 下从 Python API 使用 Oban，Linux 镜像保留 `uvloop` 依赖。

M1 交付 13 个业务操作，M2 新增 29 个，M3.1 与 M3.2 新增 20 个。契约测试会比较已实现接口的方法、路径、成功状态与响应字段。新增业务任务时应同步更新对应清单和测试。

## M0 本地验收记录

| 改动 | 实测结果 |
| --- | --- |
| M0.1 · `7342e54` | 业务库未配置或停机时，进程存活返回 200，就绪返回 503。恢复数据库后就绪返回 200。错误响应和测试日志没有暴露测试连接串 |
| M0.2 · `8b7eb41` | PostgreSQL 17 迁移到 `0000`，重复执行仍为同一版本。业务账号不能建表或改写版本。独立连接在回滚后看不到测试记录和队列任务，提交后两者各一条。重启后两个已提交任务各完成一次 |
| 自动提交保护 · `d8f8284` | 即使 SQLAlchemy 显示正在事务中，若底层 psycopg 连接开启了自动提交，仍拒绝入队。另一个连接确认队列为空 |
| M0.3 · `8fbad7f` | 网页、接口和浏览器请求使用同一个本机地址。测试停库返回 503，页面显示请求编号前八位。恢复数据库后按回车重试成功，保留键盘焦点 |
| 整体验收 | 从 Git 导出应用代码，在不带原有依赖和配置的副本中从空卷冷启动两次，每次都验证数据库停止、网页仍能打开、就绪检查失败和服务恢复。Chrome 在 1440、390、320 像素宽度下没有横向溢出，未向站外发起请求 |

在 Windows 本机执行时，22 项后端测试和 3 项浏览器测试通过。TypeScript、Vite 构建及接口与计划检查均通过。已写入 [GitHub Actions 工作流](../.github/workflows/checks.yml)，尚未运行远程 CI。本机另行检查了 Caddy 解析后的路由顺序和立即转发设置。现有浏览器测试只验证流式路径进入 API，实际流式时延和中断恢复留到 M4.3 验收。

测试只使用合成数据，未连接 LiteLLM、检索服务、对象存储和正式服务器。验证范围止于任务正常完成后重启。若进程在写入业务结果和确认任务完成之间退出，业务去重仍由 M2.4 实现和验收。

## M1 本地验收记录

初次使用请先[在本机创建管理员](accounts.md)。开发库中没有预置账号。接口层将读者身份限定在当前事务，登录会话使用安全 Cookie，业务进程不持有迁移账号。除 5 张业务表外，还创建了匿名会话和限速记录两张辅助表。浏览器只访问本机入口，生产环境的同源 HTTPS 仍须独立验收。

| 任务 | 本机检查 |
| --- | --- |
| [M1.1 登录与设备](superpowers/plans/2026-12-17-m1-accounts.md) | 两个浏览器登录、单台撤销、跨标签页切换、退出通知和连接复用。未认证请求不能读取私有设备记录 |
| M1.2 成员管理 | 邀请并发激活只成功一次。并发停用不能移除最后一名管理员。重新启用后原会话继续失效 |
| M1.3 本人找回 | 恢复码并发使用只成功一次，旧密码和旧会话失效。登录后修改密码和换发恢复码均须验证当前密码 |

Windows 本机后端 42 项测试通过。修正跨标签页通知后，10 项浏览器测试全部通过，包括两个窗口同时使用恢复码。前端构建、接口和实施计划检查通过。

使用合成账号对照浏览器存储和应用日志，未发现测试密码、邀请码或恢复码明文。分别从空库和已有 M0 卷升级到 `0103`，重复执行迁移仍为相同版本。未向正式服务器发布，未触发远程 CI。

## M2 本机验收

M2.1 `858ed8b`、`d85f85a` 引入迁移 `0201` 和 5 个图片操作。运行 `uv run --project backend --locked pytest backend/tests/test_assets.py e2e/test_upload.py -q`，6 项通过。覆盖断连重试、同键不覆盖、类型与摘要检查、来源失效、删除后旧链接和跨读者隔离。测试使用临时私有对象存储。

[账号与私人书房](accounts.md) · [实施总览](implementation.md)

M2.2 `9b9fe29`、`8f4743e`、`b456d49` 引入迁移 `0202` 和 12 个操作。运行 `uv run --project backend --locked pytest backend/tests/test_readings.py backend/tests/test_contract.py e2e/test_readings.py -q`，10 项通过。覆盖并发开始、跨读者隔离、补记日期、封面、归档、旧页面写入和重读隔离。本机开发卷升级到 `0202`，重复启动后就绪检查返回 200。

当前可以手工录入或搜索本机已有书目。推荐数据表在 M5 引入，在此之前携带 `recommendation_id` 的添加请求返回 404。M2.3 接入笔记，M2.4 由后台任务生成缩略图。

M2.3 `de0dc82`、`fddc23a`、`5273f7a`、`4decb31` 引入迁移 `0203` 和 9 个操作。笔记、契约、图片测试共 15 项通过，`e2e/test_capture.py` 两项浏览器测试通过。验证了粘贴两张图片时第二次上传失败、先保存可用内容、补图形成同一条笔记的第 2 版、保留图文位置、切换标记不增版、跨账号与跨遍次隔离。删除最后一个有效引用后，原图链接返回 404，物理清理在 M2.4 接入。测试观察到的 httpx2 外发和浏览器跨站请求均为零。

M2.4 `7237eef`、`eb329e5`、`5631252` 引入迁移 `0204` 和 3 个任务操作。隔离库复验了从 `0203` 升级、回滚不入队、停用账号、任务中删除原图、重启续作和过期上传回收。浏览器测试 `e2e/test_jobs.py` 验证暂停、继续、重启后生成缩略图、其他账号不可见和删除后清理。开发库升级后健康检查返回 200。

同步 psycopg 路径在同一业务事务内写入 Oban 队列表，消息由 ImageBatch.new 构造。升级 Oban 时复验表结构与消费兼容性。后台进程启动后每 10 分钟检查一次超过 24 小时、未发布且无引用的待上传或失败对象，每次最多 50 项，跳过加锁中的上传。每张图片为一个处理单元，失败后仅允许有限次本地重试。任务中心不提供模型调用。

M2 全量回归以 `256d3ee` 为基线，本地分组运行 40 + 19 + 16 项全部通过。首次远程回归中，补图场景在 5 秒内未观察到第二张图片。调整为先等待重传对应的 PUT 返回 200 和 ready，再检验界面，保留对图片数量、顺序和版本的断言。调整后本机重跑笔记浏览器用例 2 项通过。

## M3 知识与温习

M3.1 `4711137`、`a5b13ff`、`6339dbb` 引入迁移 `0301` 和 12 个操作。隔离 PostgreSQL 验证空库和从 `0204` 升级、双会话确认、跨读者保护、归档恢复和来源撤销。浏览器测试 `e2e/test_cards.py` 四项通过，覆盖本人确认、两窗口冲突另建、拒绝草稿和原书删除后保留独立观点。可选的 `archived=true` 查询仅列归档卡片。

M3.2 `ba3f7e3`、`3933448`、`6464e6c`、`8d2f6cf` 引入迁移 `0302` 和 8 个操作。运行 `uv run --project backend --locked pytest backend/tests/integration/test_answer_race.py backend/tests/test_schedule.py backend/tests/test_contract.py e2e/test_review.py -q`，11 项通过。覆盖并行作答只推进一次、旧版留答、提示与退出、未完成题目恢复和跨窗口保护。本机开发库升级至 `0302`，就绪检查返回 200。

题面按规范化文字重叠检查，遇到疑似泄题内容时使用通用提问。这无法排除所有语义改写。建议温习问题只写情境，不写自己的答案。M3.3 已接入今日回访。

## M3 实践与重读验收

M3.3（`4d44086`、`55c49ed`、`0f5589b`）新增迁移 `0303` 和 6 个操作。隔离 PostgreSQL 的实践与契约测试 8 项通过，浏览器实践用例 2 项通过。覆盖从 `0302` 升级、跨书统计去重、并发回访、读者隔离，以及未完成温习期间的到期回访入口。

M3.4（`f4e911a`、`ddb63fb`、`d502d52`）新增重读对照，累计 69 个业务操作。运行 `uv run --project backend --locked pytest e2e/test_lychee_offline.py -q`，修订和另建两个独立样本均通过。两遍试读覆盖断网补图、温习保护、旧版回答、日程保留、实践回访和在新标签页定位原始版本。对照接口的隔离测试记录到 0 次外部 HTTP 请求。

温习保护按已记录的卡片来源关系隐藏相关笔记的各个版本与图片来源。独立保存的相同文字或图片没有这种关联，仍可从读者自己的书架主动查找。重读时须主动对照才会加载过去的观点。刷新对照失败会清空旧结果。

本机运行 uv run --project backend --locked pytest backend/tests -q，73 项通过。前端重新安装依赖后构建成功，接口和实施计划检查通过。本机开发库由 0302 升级至 0303，升级前后均有 1 个账号，就绪检查返回 200。

## 模型偏好

不配置网关也能保存书摘、整理知识和温习。展开书架下方的「模型偏好」，可查看文字伴读、图片识别、向量检索和结果重排各自的接收方与版本。「刷新目录」只重新读取应用已登记的记录。

管理员先在网关管理界面维护供应商。使用本机 Bifrost 时请按下方专用说明启动。需要联调时，在开发栈的本机环境文件填入 `AFTERREAD_GATEWAY_CATALOG_URL`（受信目录的完整 HTTPS 地址）和 `AFTERREAD_GATEWAY_KEY`（应用受限凭据），再按上文启动命令更新容器。不要把凭据填在页面或提交到 Git。一般配置仅回环地址支持 HTTP。本机 Bifrost 另有显式的 Docker Desktop 配置。

应用用 Bearer 凭据发起 GET。目录必须提供可核验的元数据，例如

```json
{"data":[{"alias":"paper","purpose":"chat","recipient":"North","revision":1}]}
```

可用 `id` 代替 `alias`。用途取 `chat`、`vision`、`embedding` 或 `rerank`，仅嵌入模型还需正整数 `dimensions`。这是本项目与网关约定的扩展字段。仅有模型名的目录不能核验接收方，应用会拒绝登记。实际网关是否提供这些字段仍需单独联调。

1. 管理员选择用途，填写已有别名和接收方，点「核验并登记」。检查返回的版本，点「启用」，再按需「设为系统默认」。
2. 读者可以「选为我的偏好」或「恢复系统默认」。停用个人选择后不会自动转发给其他接收方。变更接收方要先停用旧绑定，再登记更高版本。切换向量模型要等索引重建功能交付。
3. 本阶段只核验目录，未接入推理。选择偏好不会授权发送书摘。

M4.1（`5c904e6`）新增迁移 `0401` 和 5 个操作。运行以下检查，后端 10 项、浏览器 1 项通过。覆盖空库、从 0303 升级、读者隔离、目录拒绝访问、接收方与维度变更、停用和恢复默认，以及网关故障后继续保存笔记。使用隔离模拟目录。

```powershell
uv run --project backend --locked pytest backend/tests/test_bindings.py backend/tests/integration/test_gateway.py backend/tests/test_contract.py -q
uv run --project backend --locked pytest e2e/test_models.py -q
```

## M4.2 讨论与授权验收

`b4f8cd9` 新增迁移 `0402` 和 8 个操作。隔离环境下后端 8 项、浏览器 1 项通过。覆盖空库与 0401 升级、重复准备、跨账号访问、旧遍次与温习保护、按笔记关联的阅读进度检查、排除来源的派生卡片、撤回及后续运行取消。准备时只核对本地绑定，发送前核验使用模拟目录。未调用真实模型。

```powershell
uv run --project backend --locked pytest backend/tests/test_scope.py backend/tests/integration/test_run_scope.py backend/tests/test_contract.py -q
uv run --project backend --locked pytest e2e/test_companion.py -q
```

进度检查使用笔记关联的阅读记录及可比较的百分比。自由文本位置没有自动换算为进度，不能据此保证完全防剧透。当前不自动加载历史消息作为模型输入。授权范围与后续外发必须在服务端重新核对。

## M4.3 流式回答验收

`ae7b17d` 新增启动和取消两个操作。迁移 `0402a` 位于 0402 与后续识图迁移之间，为过期运行增加清理函数和索引。运行有效期为 90 秒，正常生成时续期，后台每 30 秒检查一次。过期标记为 unknown，不能自动重发。

应用通过 Pydantic AI 使用受信目录同源的 `/v1/chat/completions`，复用受限应用凭据。网关需要支持 OpenAI 兼容的流式聊天和工具调用。应用禁止自动重试和重定向，不依赖浏览器连接网关。管理员仍需保证网关目录中的接收方和别名路由一致。未使用真实供应商验证。

以下后端检查 11 项、浏览器 1 项、Node 分帧测试 1 项通过。覆盖并发启动、撤权、迟到回答、待审草稿、两轮补查、网关拒绝、缺少结束事件和中文分块。浏览器测试经 Caddy 和容器内模拟网关。

```powershell
uv run --project backend --locked pytest backend/tests/test_stream.py backend/tests/test_contract.py backend/tests/integration/test_run_scope.py backend/tests/integration/test_job_restart.py -q
uv run --project backend --locked pytest e2e/test_stream.py -q
node --test web/tests/events.mjs
```

## M4.4 图片识别验收

`b4e267b` 新增迁移 `0403` 和 3 个操作。Worker 使用受信目录同源的 `/v1/chat/completions`，需要视觉用途及支持内联图片的网关。应用不自动选取同一条笔记内的其他图片。任务在发送前记录投递状态，结果不明时禁止自动补发。

以下后端检查 8 项、浏览器 1 项通过。测试使用隔离 PostgreSQL、SeaweedFS、Oban Worker 和模拟视觉网关，覆盖空库和从 0402a 升级、三张图只发第二张、读者隔离、校正冲突、撤权和删除后迟到、断连后重投。浏览器验证接收图片摘要与第二张原图一致。未连接真实供应商，未评估识别准确率。

```powershell
uv run --project backend --locked pytest backend/tests/test_recognition.py backend/tests/integration/test_ocr_worker.py backend/tests/test_contract.py -q
uv run --project backend --locked pytest e2e/test_ocr.py -q
```

## M4.5 回答详情与 M4 阶段验收

`6212647` 新增迁移 `0404` 和 2 个操作，累计 89 个业务操作。[完整 CI](https://github.com/CallStorm/AfterRead/actions/runs/50718973890) 通过 93 项后端、31 项浏览器和 1 项事件解析测试。接口示例、计划检查和前端构建均通过，无失败项。

- 数据库从空库和 `0403` 升级。诊断满 168 小时即不可查询，Worker 每小时清理。清理后反馈和获准引用仍在。正文、图片说明及密钥的合成标记未出现在受检日志、追踪属性或诊断数据中。
- 模拟网关验证并发启动、流中断、停止、撤权、丢失结束事件后刷新。回答详情和反馈不会重发推理。诊断表读写失败时保留回答，未确认的草稿不会生成正式卡片。M3 无网关试读回归通过。
- 测试使用隔离环境。本机 Bifrost 的单独联调已用合成问题和图片验证文字及图片调用，未将真实密钥用于 CI。网关自身的日志保留需另行管理。

## 本机 Bifrost

Docker Desktop 开发环境可叠加 `deploy/afterread/compose.bifrost.yaml`。应用容器访问 `http://host.docker.internal:8080/v1/models`，聊天与识图使用同一主机的 `/v1/chat/completions`。这项 HTTP 例外只适用于本机开发。跨机器请使用受信 HTTPS。

在 `deploy/afterread/secrets/` 准备两个 UTF-8 文件。它们由 Git 忽略，仅挂载到 API 和 Worker。请勿将内容贴进工单或提交到仓库。

- `bifrost.vk` 只存放分配给 AfterRead 的[虚拟密钥](https://docs.getbifrost.ai/features/governance/virtual-keys)。应用将其放进 `x-bf-vk`。空文件会阻止请求。
- `bifrost.models.json` 存放人工核验的用途、接收方和版本。初始值为 `[]`，不会授权任何模型。以下是格式示例，使用时替换为网关实际允许的模型和接收方。

```json
[{"id":"openai/gpt-4","purpose":"chat","recipient":"openai","revision":1}]
```

模型标识须在实时目录中唯一存在。若网关提供用途、所有者、接收方或版本等字段，必须与本地配置一致。普通目录无法证明底层路由未变，管理员应在更换接收方前停用旧绑定、核对路由并提高版本。应用不会根据模型名猜测视觉能力。识图需另列 `vision` 配置。

```powershell
docker compose -f deploy/afterread/compose.dev.yaml -f deploy/afterread/compose.bifrost.yaml up --build -d --wait
```

启动后，在「模型偏好」按用途登记同一个完整标识与接收方，核验后启用。以后重建也要带上这两个配置文件。只读检查目录可在 API 容器内运行以下命令，不显示凭据。

```powershell
docker compose -f deploy/afterread/compose.dev.yaml -f deploy/afterread/compose.bifrost.yaml exec -T api python -c "from afterread.adapters.litellm import _catalog; print([m.get('id') for m in _catalog()])"
```

通用适配器默认使用 Bearer。若其他受信实例仅启用 Basic，可在服务端配置 `AFTERREAD_GATEWAY_AUTH=basic`，并将 `AFTERREAD_GATEWAY_KEY_FILE` 指向仅含用户名、半角冒号与密码的专用凭据文件。适配器按配置发送一种认证，不会在失败后尝试其他凭据。

## M5.1 画像、导读与荐书验收

迁移 `0501` 支持从空库及 `0404` 升级。后端隔离测试覆盖个人模板版本冲突、跨账号读写、画像确认和撤权、加入想读与忽略。浏览器通过 Caddy 和模拟网关，在同一书目下切换目标后核对导读问题及荐书理由，并使用模型工具登记候选。未测试真实供应商的荐书质量。

```powershell
uv run --project backend --locked pytest backend/tests/test_preferences.py backend/tests/integration/test_guidance.py backend/tests/test_contract.py -q
uv run --project backend --locked pytest e2e/test_guidance.py -q
```

## 阅读历史检索（0502）

开发栈使用 Qdrant v1.20.0，存储网络内部端口 6333，数据卷 `search-data`。首次关键词查找会为该读者建立全文索引。精确查找直接访问 PostgreSQL。向量和分词数据也属于私人数据，不要公开端口或提交数据卷。

API 按当前授权过滤并复核命中。Worker 每批最多处理 16 条，以来源版本和授权标记作为断点，抽样检查后按读者序号切换代次。后台约每分钟清理失效条目和已退役集合。当前按读者扫描材料及索引清单，大规模书库的延迟尚未压测。未启用模型重排。

以下回归使用隔离的数据库、真实 Qdrant 和模拟嵌入网关，无需配置外部密钥。

```shell
uv run --project backend --locked pytest backend/tests/test_projection.py backend/tests/integration/test_rebuild.py -q
uv run --project backend --locked pytest e2e/test_history_search.py -q
```

## 续聊记忆（0503）

会话记忆在开始发送时按当前读者、讨论、模型授权和排除项重新装配。显式材料优先，自动记忆按 8,000 字符预算扣除显式材料和问题，最多扫描 32 条获准消息。较早完整问答每条截取前 160 字，在当前事务内按区间复用，保留两条原始依据。摘要无需调用网关，不能直接充当逐字引文。补查每轮最多 3 项、3,000 字符。

```shell
uv run --project backend --locked pytest backend/tests/test_memory.py backend/tests/integration/test_memory_scope.py -q
uv run --project backend --locked pytest e2e/test_stream.py e2e/test_review.py -q
```
