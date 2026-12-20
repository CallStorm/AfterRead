# M4 · 受控伴读与图片识别实施计划

> **给执行者**　实施时使用 `superpowers:executing-plans` 逐项推进。若选择子代理分工，则使用 `superpowers:subagent-driven-development`。完成验证后再勾选步骤。

**目标**　由读者主动选择材料，收到有出处的回答和待审草稿，断线后能查回已经保存的部分。

**架构**　A 机管理用途、权限、运行与 Pydantic AI。B 机统一调用供应商，AG-UI 只发送允许展示的字段。

**技术栈**　Pydantic AI、AG-UI、FastAPI、LiteLLM Proxy、Oban、OpenTelemetry

**依据**　[伴读时序](../../api.md) · [Agent 边界](../specs/2026-12-16-reading-agent-design.md) · [回答详情](../specs/2026-12-17-ai-observability-discussion.md)

## 全局约束

- 阅读[实施总览](../../implementation.md)、[接口约定](../../api.md)和[数据库设计](../../database.md)。本文件列出将创建或修改的文件，执行命令从仓库根目录开始。
- 私人资料从当前会话和事务取得归属。只保存时不调用模型。本人确认后才能写入长期知识、画像与实践。测试只使用虚构账号和隔离环境。
- PC 单一阅读流程。A 机持有业务数据，B 机独立管理模型。读者浏览器不得直连供应商、网关管理面、对象存储或数据库。
- 下方片段验证最小规则。验收还要经过列出的接口、数据库、浏览器或环境用例。每项完成后独立提交。未经授权不接触正式环境。

---

## 文件与交付范围

| 任务 | 规则或验收入口 | 联调重点 |
| --- | --- | --- |
| M4.1 · 网关用途与个人偏好 | `backend/src/afterread/modules/models/bindings.py` | 5 个接口操作 |
| M4.2 · 会话、资料选择与单次授权 | `backend/src/afterread/modules/conversations/scope.py` | 8 个接口操作 |
| M4.3 · AG-UI 事件、停止与断线恢复 | `backend/tests/checks/stream.py` | 2 个接口操作 |
| M4.4 · 主动识图与人工纠错 | `backend/src/afterread/modules/files/recognition.py` | 3 个接口操作 |
| M4.5 · 回答详情与七天诊断 | `backend/src/afterread/telemetry/details.py` | 2 个接口操作 |

本阶段从 [M3 · 知识、温习与实践](2026-12-17-m3-knowledge.md) 的验收版本开始。以 [OpenAPI](../../api/openapi.yaml) 对应操作的请求和成功响应为交接类型，以 [DBML](../../database/afterread.dbml) 对应表为字段依据。标为 `checks` 的文件只放测试辅助逻辑。

### M4.1 · 网关用途与个人偏好

- 依赖　M3.4
- 新建　`backend/src/afterread/modules/models/bindings.py`、`backend/migrations/versions/0401_bindings.py`、`backend/src/afterread/adapters/litellm.py`、`backend/src/afterread/api/models.py`、`web/src/features/settings/ModelPreferences.tsx`、`backend/tests/integration/test_gateway.py`、`backend/tests/test_bindings.py`
- 初建表　`model_bindings`、`model_defaults`、`model_preferences`
- 规则接口　`permitted_binding(expected: tuple[str, str, int], resolved: tuple[str, str, int], enabled: bool) -> bool`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `listBindings` | `GET /models` | 200 | 加载已获准的模型用途、接收方与默认值 |
| `setModelPreference` | `PUT /me/model-preferences` | 204 | 设置个人某用途覆盖，省略绑定时恢复系统默认 |
| `registerBinding` | `POST /admin/model-bindings` | 201 | 管理员核验网关别名并登记新的接收方版本 |
| `setBindingStatus` | `PUT /admin/model-bindings/{binding_id}/status` | 200 | 管理员启停已核验映射 |
| `setDefaultBinding` | `PUT /admin/model-defaults` | 200 | 管理员指定一个用途的系统默认绑定 |

- [x] **先写失败用例**　放入 `backend/tests/test_bindings.py`。

```python
from afterread.modules.models.bindings import permitted_binding


def test_permitted_binding():
    known = ("chat", "provider-a", 1)
    assert permitted_binding(known, known, True)
    assert not permitted_binding(known, ("chat", "provider-b", 2), True)
    assert not permitted_binding(known, known, False)
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_bindings.py -q`。首次应因缺少 `permitted_binding` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/src/afterread/modules/models/bindings.py`。

```python
def permitted_binding(expected: tuple[str, str, int], resolved: tuple[str, str, int],
                      enabled: bool) -> bool:
    return enabled and expected == resolved
```

- [x] 在 `backend/migrations/versions/0401_bindings.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。从空库和上一迁移各验证一次。
- [x] 以模拟网关覆盖模型目录、文字、视觉、嵌入和可选重排。管理员核验别名、能力、实际接收方及版本后才可启用。每用途分别设默认值，浏览器仅能访问 A 机，密钥不经前端。
- [x] 选择模型时核对读者偏好和获准用途。已选绑定停用或接收方改变时中止并重新授权，禁止静默转交。嵌入模型切换要等 M5 的索引重建。B 机配置仍在 LiteLLM 界面完成。
- [x] **验证实际行为**　模拟网关拒绝访问、同别名换接收方、维度变化及错误用途。没有越权外发、没有直连供应商、没有影响已保存的书摘。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_bindings.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/models/bindings.py backend/migrations/versions/0401_bindings.py backend/src/afterread/adapters/litellm.py backend/src/afterread/api/models.py web/src/features/settings/ModelPreferences.tsx backend/tests/integration/test_gateway.py backend/tests/test_bindings.py
git diff --cached --check
git commit --only -m "feat: M4.1 网关用途与个人偏好" -- backend/src/afterread/modules/models/bindings.py backend/migrations/versions/0401_bindings.py backend/src/afterread/adapters/litellm.py backend/src/afterread/api/models.py web/src/features/settings/ModelPreferences.tsx backend/tests/integration/test_gateway.py backend/tests/test_bindings.py
```

### M4.2 · 会话、资料选择与单次授权

- 依赖　M4.1
- 新建　`backend/src/afterread/modules/conversations/scope.py`、`backend/migrations/versions/0402_runs.py`、`backend/src/afterread/api/threads.py`、`backend/src/afterread/api/grants.py`、`backend/src/afterread/companion/context.py`、`web/src/features/companion/SourcePicker.tsx`、`backend/tests/integration/test_run_scope.py`、`backend/tests/test_scope.py`
- 初建表　`threads`、`prompt_versions`、`ai_runs`、`messages`、`content_grants`、`run_source_choices`、`run_inputs`
- 补齐外键　`sources.message_id` → `messages`、`drafts.ai_run_id` → `ai_runs`、`jobs.ai_run_id` → `ai_runs`
- 规则接口　`selected_sources(chosen: set[str], excluded: set[str], allowed: set[str]) -> set[str]`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `listThreads` | `GET /threads` | 200 | 查看本人讨论 |
| `openThread` | `POST /threads` | 201 | 为本遍或本人书房新建讨论 |
| `listMessages` | `GET /threads/{thread_id}/messages` | 200 | 重新加载会话，标明未完成消息 |
| `prepareRun` | `POST /threads/{thread_id}/runs` | 201 | 保存问题并为本次讨论建立待执行记录 |
| `getRun` | `GET /ai-runs/{ai_run_id}` | 200 | 断线后读取当前状态、已保存回答和草稿 |
| `listGrants` | `GET /grants` | 200 | 列出本人材料的模型使用授权 |
| `grantSources` | `POST /grants` | 201 | 明确授权具体版本给指定用途和接收方 |
| `revokeGrant` | `DELETE /grants/{grant_id}` | 204 | 撤回该项模型使用授权，保留本人原文 |

- [x] **先写失败用例**　放入 `backend/tests/test_scope.py`。

```python
from afterread.modules.conversations.scope import selected_sources


def test_selected_sources():
    assert selected_sources({"n"}, {"m"}, {"m", "n"}) == {"n"}
    try:
        selected_sources({"n"}, {"n"}, {"n"})
    except ValueError:
        pass
    else:
        raise AssertionError("同一来源不能既选中又排除")
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_scope.py -q`。首次应因缺少 `selected_sources` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/src/afterread/modules/conversations/scope.py`。

```python
def selected_sources(chosen: set[str], excluded: set[str], allowed: set[str]) -> set[str]:
    if chosen & excluded or not chosen <= allowed:
        raise ValueError("INVALID_INPUT")
    return chosen - excluded
```

- [x] 在 `backend/migrations/versions/0402_runs.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。本次扩展的列与复合外键同事务生效。同时重建仅允许一个来源非空的检查和唯一索引。从空库和上一迁移各验证一次。
- [x] 为 sources 添加 message_id，给 drafts 和 jobs 添加 ai_run_id 与复合外键。按任务或本人书房建立讨论，保存原话、用途和模板修订、本次选中和排除来源。确认后创建仅本次适用的授权，未启动时不得发起推理。
- [x] 把阅读进度、防剧透、归属、排除、授权、作用域和接收方交集用于上下文准备。排除项沿出处反查派生副本。每步记录材料与投递状态，发送前和写回前重新核对。撤回授权立即失效，清除受影响派生物。
- [x] **验证实际行为**　准备同一问题两次返回同一运行编号且网关请求为零。排除与选中相交时拒绝。切换读者、撤权、使用未作答温习记录或上遍的判断均不能越过限制。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_scope.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/conversations/scope.py backend/migrations/versions/0402_runs.py backend/src/afterread/api/threads.py backend/src/afterread/api/grants.py backend/src/afterread/companion/context.py web/src/features/companion/SourcePicker.tsx backend/tests/integration/test_run_scope.py backend/tests/test_scope.py
git diff --cached --check
git commit --only -m "feat: M4.2 会话、资料选择与单次授权" -- backend/src/afterread/modules/conversations/scope.py backend/migrations/versions/0402_runs.py backend/src/afterread/api/threads.py backend/src/afterread/api/grants.py backend/src/afterread/companion/context.py web/src/features/companion/SourcePicker.tsx backend/tests/integration/test_run_scope.py backend/tests/test_scope.py
```

### M4.3 · AG-UI 事件、停止与断线恢复

- 依赖　M4.2
- 新建　`backend/tests/checks/stream.py`、`backend/src/afterread/api/events.py`、`backend/src/afterread/companion/agent.py`、`backend/src/afterread/companion/tools.py`、`backend/src/afterread/companion/citations.py`、`backend/src/afterread/jobs/expire_runs.py`、`web/src/clients/events.ts`、`web/src/features/companion/Discussion.tsx`、`e2e/test_stream.py`、`backend/tests/test_stream.py`
- 规则接口　`resume_action(state: str) -> str`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `streamRun` | `POST /ai-runs/{ai_run_id}/stream` | 200 | 仅一次启动待执行运行，并接收 AG-UI 事件 |
| `cancelRun` | `POST /ai-runs/{ai_run_id}/cancel` | 200 | 请求停止本次生成，拒绝迟到写回 |

- [x] **先写失败用例**　放入 `backend/tests/test_stream.py`。

```python
from checks.stream import resume_action


def test_resume_action():
    assert resume_action("running") == "poll"
    assert resume_action("done") == "restore"
    assert resume_action("unknown") == "verify"
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_stream.py -q`。首次应因缺少 `resume_action` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/tests/checks/stream.py`。

```python
def resume_action(state: str) -> str:
    return {"pending": "ask", "running": "poll", "done": "restore",
            "unknown": "verify", "failed": "offer_new",
            "cancelled": "stop"}[state]
```

- [x] 条件更新 pending 到 running 并设置执行有效期，更新成功的请求才能启动。Pydantic AI 限制两轮只读补查。FastAPI 适配层只下发 ReadingEvent 白名单。引用须核对原文，草稿仅在完成保存后发编号。运行心跳续期，过期后不重复启动。
- [x] PC 客户端用同源 POST + Fetch 解析 SSE，按空行分帧并跨块解码 UTF-8。切页或断线后只查询状态，恢复已存消息。主动停止调用 cancelRun。取消、过期和撤权阻止后续补查及迟到写回，可能已外发的异常标记 unknown。
- [x] **验证实际行为**　用两条连接抢同一运行，再切分中文字符、合并两帧、丢终止帧、停止后迟发。只会启动一次，草稿不自动确认，第三轮补查不发出。断线恢复不按字重复拼接。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_stream.py -q`，预期全部通过。另跑 `uv run --project backend pytest e2e/test_stream.py -q`，确认集成用例通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/tests/checks/stream.py backend/src/afterread/api/events.py backend/src/afterread/companion/agent.py backend/src/afterread/companion/tools.py backend/src/afterread/companion/citations.py backend/src/afterread/jobs/expire_runs.py web/src/clients/events.ts web/src/features/companion/Discussion.tsx e2e/test_stream.py backend/tests/test_stream.py
git diff --cached --check
git commit --only -m "feat: M4.3 AG-UI 事件、停止与断线恢复" -- backend/tests/checks/stream.py backend/src/afterread/api/events.py backend/src/afterread/companion/agent.py backend/src/afterread/companion/tools.py backend/src/afterread/companion/citations.py backend/src/afterread/jobs/expire_runs.py web/src/clients/events.ts web/src/features/companion/Discussion.tsx e2e/test_stream.py backend/tests/test_stream.py
```

### M4.4 · 主动识图与人工纠错

- 依赖　M4.2
- 新建　`backend/src/afterread/modules/files/recognition.py`、`backend/migrations/versions/0403_ocr.py`、`backend/src/afterread/jobs/recognize.py`、`web/src/features/reading/Recognition.tsx`、`e2e/test_ocr.py`、`backend/tests/test_recognition.py`
- 修改　`backend/src/afterread/api/assets.py`
- 初建表　`ocr_versions`
- 补齐外键　`sources.ocr_version_id` → `ocr_versions`
- 规则接口　`allow_vision(ready: bool, asset_source: str, granted_source: str, purpose: str, active: bool) -> bool`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `recognizeAsset` | `POST /assets/{asset_id}/recognitions` | 202 | 明确同意后为一张图启动一次识别 |
| `listRecognitions` | `GET /assets/{asset_id}/recognitions` | 200 | 查看识别文字和人工校正版本 |
| `correctRecognition` | `POST /assets/{asset_id}/corrections` | 201 | 保留原识别版本并追加手动校正 |

- [ ] **先写失败用例**　放入 `backend/tests/test_recognition.py`。

```python
from afterread.modules.files.recognition import allow_vision


def test_allow_vision():
    assert allow_vision(True, "A", "A", "vision", True)
    assert not allow_vision(True, "B", "A", "vision", True)
    assert not allow_vision(True, "A", "A", "chat", True)
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_recognition.py -q`。首次应因缺少 `allow_vision` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/modules/files/recognition.py`。

```python
def allow_vision(ready: bool, asset_source: str, granted_source: str,
                 purpose: str, active: bool) -> bool:
    return ready and active and purpose == "vision" and asset_source == granted_source
```

- [ ] 在 `backend/migrations/versions/0403_ocr.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。本次扩展的列与复合外键同事务生效。同时重建仅允许一个来源非空的检查和唯一索引。从空库和上一迁移各验证一次。
- [ ] 引入 ocr_version_id 来源。读者只勾一张图时只授权该图、该用途和一次运行。事务内创建授权、运行和后台任务。Worker 再核对来源就绪、用途与权限，发送时只取选中的图片。
- [ ] 识别文字、人工校正与本人的原话分开。校正校验基础版本后另存。模型调用结果不明时禁止自动补发，读者自行核实再授权。删除原图或撤权后拒绝迟到结果。
- [ ] **验证实际行为**　上传三张图选 B 识别，模拟网关仅收到 B。网络超时后重启 Worker 无新增请求。人工纠错能回看旧版，同时校正的另一窗口收到冲突。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_recognition.py -q`，预期全部通过。另跑 `uv run --project backend pytest e2e/test_ocr.py -q`，确认集成用例通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/files/recognition.py backend/migrations/versions/0403_ocr.py backend/src/afterread/api/assets.py backend/src/afterread/jobs/recognize.py web/src/features/reading/Recognition.tsx e2e/test_ocr.py backend/tests/test_recognition.py
git diff --cached --check
git commit --only -m "feat: M4.4 主动识图与人工纠错" -- backend/src/afterread/modules/files/recognition.py backend/migrations/versions/0403_ocr.py backend/src/afterread/api/assets.py backend/src/afterread/jobs/recognize.py web/src/features/reading/Recognition.tsx e2e/test_ocr.py backend/tests/test_recognition.py
```

### M4.5 · 回答详情与七天诊断

- 依赖　M4.3、M4.4
- 新建　`backend/src/afterread/telemetry/details.py`、`backend/migrations/versions/0404_details.py`、`backend/src/afterread/api/details.py`、`backend/src/afterread/jobs/purge_diagnostics.py`、`web/src/features/companion/AnswerDetails.tsx`、`backend/tests/integration/test_diagnostics.py`、`backend/tests/test_details.py`
- 初建表　`diagnostics`、`answer_feedback`
- 规则接口　`diagnostics_visible(age_seconds: int) -> bool`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `getAnswerDetails` | `GET /messages/{message_id}/details` | 200 | 核对回答依据和七天内诊断 |
| `rateAnswer` | `PUT /messages/{message_id}/feedback` | 204 | 记录本人对助手回答的反馈 |

- [ ] **先写失败用例**　放入 `backend/tests/test_details.py`。

```python
from afterread.telemetry.details import diagnostics_visible


def test_diagnostics_visible():
    assert diagnostics_visible(604799)
    assert not diagnostics_visible(604800)
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_details.py -q`。首次应因缺少 `diagnostics_visible` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/telemetry/details.py`。

```python
def diagnostics_visible(age_seconds: int) -> bool:
    return 0 <= age_seconds < 168 * 3600
```

- [ ] 在 `backend/migrations/versions/0404_details.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。从空库和上一迁移各验证一次。
- [ ] 按请求关联步骤耗时、模型绑定、用量、候选数量、裁剪标志与标准错误码。OpenTelemetry 在采集前限制字段，禁止正文、书名、图片、令牌和模型原始请求。只给本人展示仍有效的出处与依据。
- [ ] 查询按 168 小时直接过滤过期行，定时清理独立执行。个人反馈与对话长期分开保存。网关计量与应用诊断不重复相加，诊断不可用时不补发推理。
- [ ] **验证实际行为**　冻结到第 168 小时，诊断已过期而反馈和允许的原话仍在。将合成标记放入问题、图片说明及密钥字段并扫描日志，必须找不到标记。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_details.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/telemetry/details.py backend/migrations/versions/0404_details.py backend/src/afterread/api/details.py backend/src/afterread/jobs/purge_diagnostics.py web/src/features/companion/AnswerDetails.tsx backend/tests/integration/test_diagnostics.py backend/tests/test_details.py
git diff --cached --check
git commit --only -m "feat: M4.5 回答详情与七天诊断" -- backend/src/afterread/telemetry/details.py backend/migrations/versions/0404_details.py backend/src/afterread/api/details.py backend/src/afterread/jobs/purge_diagnostics.py web/src/features/companion/AnswerDetails.tsx backend/tests/integration/test_diagnostics.py backend/tests/test_details.py
```

## 阶段验收

- [ ] 用合成样本发起讨论，中途断网、停止、撤权及重连。只有第一次启动会执行。确认前没有新卡片，切断网关后 M3 全部可用。
- [ ] 运行 `uv run --no-project --script docs/api/check_contract.py` 和 `uv run --project backend pytest backend/tests -q`。保存测试结果、提交号与未通过的场景，不能用文档校验代替运行验证。
- [ ] 将验收结果写进交付记录，通过后进入 [M5 · 画像、推荐与历史检索](2026-12-17-m5-memory.md)。
