# 掩卷 · PC 端 API 与伴读事件

接口评审稿 0.1.0 · [本地环境](local-development.md)已实现账号、图片、书架、阅读足迹、笔记、出处、任务、知识卡、温习、实践、重读对照、模型偏好、讨论、授权、流式回答和图片识别共 87 个操作。其余操作按[实施计划](implementation.md)逐步交付。

**读者只点一次「发送」。** A 机先保存问题和本次资料选择，再启动一次生成。页面断线后可取回已经保存的部分。AI 可以提出修订草稿，只有本人确认才写入知识库。合书时只保存进度或截图，全程不需要模型。

[OpenAPI 3.1.1 文件](api/openapi.yaml) · [伴读时序大图](diagrams/companion-api.svg) · [校验脚本](api/check_contract.py) · [数据库设计](database.md) · [架构与双机职责](architecture.md)

接口文件覆盖九个领域、82 条路径、102 个操作。不同 HTTP 方法分别计数。以下是 PC 首版的设计边界和联调顺序建议。路径均相对 `/api/v1`，大括号内填资源 UUID。用表中的英文操作名可以直接在文件里定位 `operationId`。

## 1. 先跑通《长安的荔枝》

先从一个已激活的读者开始。前五步就能在模型服务离线时完成一次阅读、沉淀、温习和回访。随后接入 AI，复用同一套保存与确认接口。

| 顺序 | 用户操作 | 联调入口 | 成功标准 |
| --- | --- | --- | --- |
| 1 | 登录、手工添加书、开始阅读 | `getSession`、`login`、`addBook`、`startReading` | 只填书名也能开始。想读与第一遍阅读分别保存 |
| 2 | 粘贴第 86 页截图，点「稍后思考」 | `reserveAsset`、`uploadAsset`、`getAsset`、`createNote`、`saveProgress` | 刷新后能打开原图，模型请求数为零 |
| 3 | 手动写下「先列清任务的路线和期限」并确认 | `createDraft`、`confirmDraft`、`getCard` | 第 1 版只出现一次，能回到那条书摘 |
| 4 | 合书回答，再对照 | `setSchedule`、`getToday`、`startAttempt`、`answerQuestion`、`compareAnswer` | 看到题目时没有旧答案。提交后可查当时的版本 |
| 5 | 计划在项目排期前列出依赖，随后回访 | `createDraft`、`confirmDraft`、`recordFollowUp`、`listPracticeEvents` | 计划带入第 1 版的来源。未尝试、推迟、实际结果可以区分 |
| 6 | 第二遍先写「用小试验验证不确定的环节」 | `startReading`、`createNote`、`compareReadings` | 第二遍单独留存，主动对照前不提示原卡 |
| 7 | 让阅读秘书对照原卡整理草稿 | `listBindings`、`openThread`、`prepareRun`、`streamRun`、`getRun`、`getDraft` | 只发送已选且获准的材料。断线可查已保存的消息，没有自动写入 |
| 8 | 预览差异，确认修订或改选另建 | `confirmDraft`、`getCardVersion`、`getBookProgress` | 原卡修订后是一张卡、两版观点。另建时为两张独立的卡 |

首轮验收优先打通这些入口及其查询、权限和错误处理。推荐、画像观察、模型偏好、全文与语义检索、导出和管理操作在相应模块联调。[分阶段实施计划](implementation.md)逐项列出操作名、路径、状态码与验收要求。

## 2. 资源、身份与重复提交

| 字段 | 表示什么 | 容易混淆的对象 |
| --- | --- | --- |
| `book_id` | 私人书架条目 | `catalog_book_id` 为公共作品，`edition_id` 为出版版本 |
| `reading_id` | 读这本书的某一遍，对应 `reading_runs.id` | `session_id` 在阅读接口中是一次阅读足迹，登录设备的会话编号只在账号接口中使用 |
| `thread_id` | 可以接续的讨论 | `ai_run_id` 只代表其中一次问题的执行 |
| `card_id` | 一张知识卡，管理其日程 | `version_id` 为特定版本，`source_id` 为可引用它的来源编号 |
| `revision` | 当前可变资源的不透明修订标记 | `version_no` 是供人查看的顺序号。更新草稿用 `expected_revision`，更新卡片另核对 `base_version_id` |

**身份。** PC 只访问 A 机同源 HTTPS 接口。`GET /session` 可匿名初始化防伪令牌。登录后轮换会话、重新取得令牌。采用 `__Host-afterread` 会话 Cookie，设置 Secure、HttpOnly、SameSite、Path=/，不设 Domain。所有非 GET 请求传 `X-CSRF-Token`，含登录、上传、流启动与取消。服务端同时核验来源。私人响应禁止共享缓存。参考 [OWASP 防伪请求建议](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)和[内置账号设计](superpowers/specs/2026-12-16-account-access-design.md)。

**归属。** 服务端从会话取得当前读者，拒收请求体中的 `reader_id`。即使知道他人的附件、草稿、导出或任务编号，也只返回统一的资源不可用提示。管理员的成员管理接口只操作账号状态。未登录的激活和找回限速，正文和凭据均不进入请求日志。

**成员邀请。** 管理员按双方约定的登录名签发邀请，邀请码仅在签发时显示。成员列表仅在待激活邀请有效时返回 `invitation_id` 和 `invitation_expires_at`，管理员可在刷新后凭编号撤销。撤销或过期后可为同名待激活账号重新签发。

**写入。** 有 `Idempotency-Key` 参数的操作，每次真实意图生成一个 UUID。对同一次提交的重试保留同一键、目标和正文。服务端在读者和操作范围内核对该键与路径、规范化参数及内容摘要。二进制按原始字节摘要比对。相同请求返回原结果标识及仍有权限的状态，改参数复用旧键返回 409。确认和实际写入处于同一事务。密钥、一次性邀请或恢复码的响应不缓存、不重放。

**读取。** 列表使用 `items` 和可选 `next_cursor`。默认每页 20 条，上限 100 条。游标绑定读者、筛选条件和稳定排序。敏感查询词放请求体。修改筛选后清空原游标。时间携带时区，缺省的可选字段直接省略。错误码和标识用于判断，前端不依赖提示语文本。

**响应正文。** 原图或缩略图、伴读事件流和导出下载成功时返回 200，并按内容声明媒体类型。204 仅用于无正文的成功响应，客户端收到后直接结束处理。参见 [RFC 9110 第 15.3.5 节](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.5)。

## 3. 截图保存和识别

| 步骤 | 请求 | 状态与恢复 |
| --- | --- | --- |
| 登记 | `POST /assets` | 每张图登记用途、类型、字节数和 SHA-256，返回 `asset_id`。客户端计算值仅用于核对 |
| 上传 | `PUT /assets/{asset_id}/content` | 同源传原始字节。服务端检查实际格式、解码大小、摘要和归属，核实私有对象后才进入 `ready` |
| 超时 | `GET /assets/{asset_id}` | 就绪直接复用。未完成才重传同一内容。失败时可以重新登记，原图不可被不同内容覆盖 |
| 保存 | `POST /readings/{reading_id}/notes` | 图片可以无文字。保存时校验附件就绪、归属和文档中的图片引用。读者可以先保存成功的部分 |
| 补图 | `POST /notes/{note_id}/versions` | 携带 `base_version_id`、完整正文和去重后的最终附件列表。只追加记录版本，不新建第二条书摘 |
| 主动识别 | `POST /assets/{asset_id}/recognitions` | 指定原图的 `source_id`、已展示的视觉模型 `binding_id` 和 `consent=once`。返回 202 和任务编号。需另行授权才可把识别文字交给聊天模型 |

例如，图 A 成功、图 B 失败时，保留 A 和文字，界面提示 B 仍未保存。重试 B 后补回原记录。只有一张失败图片且没有文字时保留本地待上传状态，不显示已保存。识别结果和人工校正分别保存。访问原图、缩略图和下载文件时均重新鉴权，不暴露 SeaweedFS 地址或密钥。

## 4. 一次伴读请求的时序

![保存问题、启动一次生成、本人确认和断线恢复](diagrams/companion-api.svg)

1. `POST /threads/{thread_id}/runs` 保存用户原话、场景、模板版本、用途绑定和单次选择。提交时提示本次接收方。成功返回 201、`ai_run_id`、`question_message_id` 和 `pending`。此时还没有发出推理请求。若响应丢失，原键原参数重取该记录。
2. `POST /ai-runs/{ai_run_id}/stream` 以运行编号作为启动依据。服务端复核授权和状态，只有成功把 `pending` 更新为 `running` 的请求可以开始调用。并发的第二次启动返回 409。读者正常发送时由前端自动衔接这两步。
3. 客户端用同源 [Fetch 流式读取](https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API/Using_Fetch)接收 `text/event-stream`，按 [SSE 格式](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events)解析 UTF-8 和空行分帧。网络分块可能拆开汉字或合并多个事件。首版按状态恢复，不承诺逐字重放。
4. A 机按需构建框架输入，通过 [Pydantic AI 适配器](https://pydantic.dev/docs/ai/integrations/ui/ag-ui/)运行伴读。业务请求体由 AfterRead 定义，客户端无需上传完整的 `RunAgentInput`。下行采用 [AG-UI 标准事件](https://docs.ag-ui.com/sdk/js/core/events)和具名扩展。应用仅转发批准展示的字段。
5. 完成后先保存回答、经核对的引用和可选草稿，再通知客户端完成。`GET /ai-runs/{ai_run_id}` 返回已保存结果。`GET /drafts/{draft_id}` 读取编辑内容。前端不从回答文本解析写入命令。

### 哪些信息能用于本轮

`run_source_choices` 保存主动选中和排除的具体材料，二者相交时拒绝请求。`content_grants` 决定对指定模型用途是否有效，`run_inputs` 记录实际采用的历史材料及交付状态。三者不同。选中已被删除、停用或失权的资料时要求重新选择。单次同意仅涵盖当前问题和明确勾选的版本，额外历史与工具补查必须另有授权。

每次准备、补查、外发和写回都核验账号、接收方、阅读进度及排除项。派生摘要、缩略图、相邻消息和引用不能绕开排除。模型不能自行添加授权或改变账号。一次提问的预先取材后最多允许两轮只读补查。失败也占轮次。资料不足时说明能查到的范围。

| 事件 | 页面行为 |
| --- | --- |
| `RUN_STARTED` | 核对 `threadId`、`runId` 与当前讨论和运行一致 |
| `CUSTOM / afterread.progress` | 显示准备、补查、组织或核对阶段。`round` 为 0、1 或 2，不传原始工具参数 |
| `TEXT_MESSAGE_START`、`TEXT_MESSAGE_CONTENT`、`TEXT_MESSAGE_END` | 同一 `messageId` 按顺序追加非空 `delta`。文本结束仍可能有出处或草稿 |
| `CUSTOM / afterread.citation` | 显示已核验的来源入口，点击时再查 `GET /sources/{source_id}` |
| `CUSTOM / afterread.draft` | 仅告知待审类型和草稿编号。重复事件按编号去重，不能执行确认 |
| `RUN_FINISHED` 或 `RUN_ERROR` | 一次正常结束的流只出现一个终止事件。连接先断开时转为查询状态，不能推断已经完成 |

完整成功流和中断流都放在 `streamRun` 的 `text/event-stream` 示例中。`x-data-schema` 是本项目的扩展，指向单帧 `data` 内的 JSON 结构 `ReadingEvent`。通用 OpenAPI 客户端仍需单独实现流解析。

## 5. 停止、断线和结果未知

| 读者遇到的情况 | 应用怎么做 | 明确禁止 |
| --- | --- | --- |
| 已保存问题，启动前关闭页面 | 下次显示「尚未发送」，本人可以继续或取消 | 恢复页面后自动提交给模型 |
| 流式响应中断 | 读取 `getRun`，以已保存消息替换页面临时片段。仍在运行时短时查询，超时提供手动刷新 | 自动重发 `streamRun`、拼接重复文字 |
| 点「停止」 | 调用 `cancelRun`，停止后续补查和模型调用，按服务器状态保留已保存片段 | 只关闭浏览器连接就宣称上游已停止 |
| 网关明确失败 | 标记 `failed`，保留用户问题和原记录。本人可发起新请求 | 自动转给其他接收方 |
| 已发出请求，但无法确认结果 | 标记 `unknown`。提示可能已产生费用，先核实再由本人决定要不要重新发送 | 后台自动补发或推断上游未收到 |
| 已完成但没有收到结束事件 | 用 `done` 状态恢复完整消息、出处和草稿编号 | 从本地片段再次创建草稿或卡片 |

`ai_runs.lease_expires_at` 表示本次执行的有效期。开始时写入，运行中由当前执行者定期续期。执行者失联后，维护任务核查投递记录。能够证明尚未外发的可以记为失败，可能已外发的统一待核实。过期标识不能重新取得执行权。保存结果、取消和终止均以当前状态为条件，先提交的终态生效。撤权、账号停用或切换读者后，旧事件和迟到写回都要丢弃。

## 6. 修订、温习与回访

### 两种确认共用一个入口

`POST /drafts/{draft_id}/confirm` 携带草稿的 `expected_revision` 和本人最终编辑的 `content`。在 [接口文件](api/openapi.yaml)中查找 `confirmDraft`，可看到同一份草稿两个互斥的完整请求及响应示例。

| 选择 | 前端提交 | 服务端检查与结果 |
| --- | --- | --- |
| 修订原卡 | `mode=revise`，带 `target_card_id` 与 `base_version_id` | 锁草稿和原卡，核对基础版本属于该卡且仍是最新。写第 2 版，返回原 `entity_id` 与新 `version_id` |
| 另建卡片 | `mode=create`，移除修订目标和基础版本。可另带 `related_card_version_id` | 创建新卡第 1 版。关联旧卡不复制温习计划或实践 |
| 另一个窗口先改了原卡 | 原请求会带旧基础版本 | 返回 409 `CARD_VERSION_CONFLICT`。保留编辑，读取当前版本对照。本人选择更新基础版并重新确认，或改选另建 |
| 同一草稿已经确认 | 先查询 `getDraft`，查看 `receipt` | 相同决定返回原结果。不同决定返回 `DRAFT_ALREADY_DECIDED`，不能再次生成卡片 |

草稿类型由原记录约束。确认知识时不能偷换成画像或实践。不存在明确目标卡时先选原卡或新建，不依据相似度自行合并。知识、实践和画像可由本人直接手写后确认。未确认的 AI 观察不能用于推荐或个性化。

### 旧答案何时可见

- **第二遍阅读。** 先在本遍写下 `kind=initial` 的本人判断。`compareReadings` 要核对 `initial_note_version_id` 为这位读者在本遍提交的有效原话。点「对照」才展开旧内容。需要 AI 对照时，`scenario=compare` 仍须传本遍判断编号，并单独选择可发送的材料。
- **开始温习。** `startAttempt` 锁定当时的版本与到期日。客户端在作答前只拿 `attempt_id`、安全题面、开始时间和是否用过提示。作答页面不预取旧答案。后端对受保护任务的检索、对照、来源、补查与推荐使用同一限制，旧缓存立即清空。本人主动离开测验回知识库查看资料时，需结束独立作答状态，不能将看过答案的过程标为无提示完成。
- **提交答案。** 本人只交答案。服务端按出题版本保存，首次有效提交后才允许 `compareAnswer`。两个窗口分别作答同一期可以保留两次尝试，日程只推进一次。旧版题目返回 `stale_version`，自主温习返回 `unscheduled`，两者都不推迟原计划。AI 点评使用 `scenario=review_feedback` 并核验本人的已完成 `attempt_id`。
- **创建实践。** 以 `kind=practice` 提交草稿，`source_ids` 至少有一项。可从多本书的记录、已完成消息和知识版本发起。确认时同时写入计划事件。后续 `recordFollowUp` 带 `expected_seq`，拒绝基于过期顺序覆盖新回访。`postpone` 要给下次日期，`attempt` 和 `result` 要给具体描述。计划、尚未尝试和推迟均不计入已实践。

## 7. 错误与降级

流开始前的错误统一用 [RFC 9457 问题详情](https://www.rfc-editor.org/rfc/rfc9457.html)的 `application/problem+json` 返回。成功流开始后不能再切换 HTTP 状态，用 `RUN_ERROR` 或连接中断后的状态查询处理。下面的业务码是建议值，界面需为未知错误保留通用提示和请求编号。

| HTTP | 代表性业务码 | 用户可做什么 |
| --- | --- | --- |
| 401 / 403 | `SESSION_EXPIRED`、`CSRF_INVALID`、`GRANT_REVOKED` | 重新登录或检查授权，保留可恢复的本人输入，不能自动重新外发 |
| 404 | `RESOURCE_UNAVAILABLE` | 资源不存在或当前读者无权查看。跨账号不返回对象详情 |
| 409 | `IDEMPOTENCY_MISMATCH`、`RUN_ALREADY_STARTED`、`READING_ACTIVE` | 核对原操作或进入已有任务。相同操作不换键重试 |
| 409 | `ANSWER_REQUIRED`、`CARD_VERSION_CONFLICT`、`DRAFT_ALREADY_DECIDED`、`REVISION_CONFLICT` | 提示先作答、对照差异或打开原结果。未作答时错误内不带旧版本线索 |
| 413 / 415 / 422 | `FILE_TOO_LARGE`、`UNSUPPORTED_MEDIA`、`INVALID_INPUT` | 标记对应文件或字段，保留其他成功项。选中与排除冲突时要求重新选择 |
| 429 / 503 | `RATE_LIMITED`、`MODEL_UNAVAILABLE`、`STORAGE_UNAVAILABLE` | 展示可用的本地操作。无图片存储时先存文字，无模型时保留问题和手动整理入口 |

**模型和检索。** `GET /models` 只列应用核准的用途、别名、接收方和版本。供应商配置仍在独立 LiteLLM 界面。A 机的管理员只能登记已经核验的绑定。个人设置不扩大授权，接收方变化需要重新授权。切换嵌入模型先经 `rebuildIndex` 完成选定范围重建，成功后再启用偏好。`POST /search` 的精确和全文模式不发送查询到模型。混合模式明确展示嵌入接收方，失败可退回全文并说明原因。Qdrant 不可用时仍能按书、时间和已知标识查业务库。

**后台任务。** `GET /jobs/{job_id}` 返回当前状态、已完成量和 `allowed_actions`。界面只显示适用操作，服务端在点击后再次核验。结果未知的单次识图要回到原图重新授权。导出下载前复核所含资料，任何失权文件都不能通过旧压缩包下载。

## 8. 如何评审和验证

[接口文件](api/openapi.yaml)采用 [OpenAPI 3.1.1](https://spec.openapis.org/oas/v3.1.1.html)。相对服务地址不指向真实服务器，示例使用虚构编号和阅读内容。建议用本地工具打开，避免上传书房资料。已安装 uv 的开发环境可在仓库根目录执行以下命令，首次运行需要获取脚本声明的校验依赖。

```powershell
uv run --no-project --script docs/api/check_contract.py
```

- **已验证的文件行为。** 检查重复键、引用、路径参数、操作编号、会话和防伪头声明。23 份 JSON 请求、成功或错误响应样例按对应结构验证。成功与中断两段 SSE 共 12 帧，逐帧检查本项目白名单和 AG-UI Python 事件类型。另有 33 个边界用例，其中 28 个应被拒绝。
- **仍需联调。** 用两个账号、两个独立数据库连接及真实反向代理测试。覆盖上传中断、两窗口抢先启动、重连丢尾帧、发出后撤权、重读防剧透、并发确认与同一期重复作答。检查浏览器网络记录、应用、Worker 与网关调用次数。单纯的结构校验无法证明权限、模型行为或并发安全。
- **进入实现前。** 按开发阶段为每个操作标注交付批次。实现后对照 FastAPI 导出的请求、响应与状态码做差异检查。SSE、业务前置条件及状态转换单独验收。
