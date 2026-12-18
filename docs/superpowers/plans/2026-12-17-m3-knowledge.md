# M3 · 知识、温习与实践实施计划

> **给执行者**　实施时使用 `superpowers:executing-plans` 逐项推进。若选择子代理分工，则使用 `superpowers:subagent-driven-development`。完成验证后再勾选步骤。

**目标**　模型服务关闭时也能独立整理、温习、实践、回访并重读修订。

**架构**　日程属于卡片，出题绑定具体版本，计划和结果分别记录。来源始终回到当时材料。

**技术栈**　React、FastAPI、PostgreSQL、Playwright

**依据**　[重读版本](../../database.md) · [温习和实践](../../product.md) · [确认接口](../../api.md)

## 全局约束

- 阅读[实施总览](../../implementation.md)、[接口约定](../../api.md)和[数据库设计](../../database.md)。本文件列出将创建或修改的文件，执行命令从仓库根目录开始。
- 私人资料从当前会话和事务取得归属。只保存时不调用模型。本人确认后才能写入长期知识、画像与实践。测试只使用虚构账号和隔离环境。
- PC 单一阅读流程。A 机持有业务数据，B 机独立管理模型。读者浏览器不得直连供应商、网关管理面、对象存储或数据库。
- 下方片段验证最小规则。验收还要经过列出的接口、数据库、浏览器或环境用例。每项完成后独立提交。未经授权不接触正式环境。

---

## 文件与交付范围

| 任务 | 规则或验收入口 | 联调重点 |
| --- | --- | --- |
| M3.1 · 待审草稿、确认与知识版本 | `backend/src/afterread/modules/knowledge/confirm.py` | 12 个接口操作 |
| M3.2 · 合书温习与到期计划 | `backend/src/afterread/modules/reviews/schedule.py` | 8 个接口操作 |
| M3.3 · 多书实践、回访和成长统计 | `backend/src/afterread/modules/practice/history.py` | 6 个接口操作 |
| M3.4 · 重读与无模型完整验收 | `backend/src/afterread/modules/reading/comparison.py` | 1 个接口操作 |

本阶段从 [M2 · 书架、图片与速记](2026-12-17-m2-reading.md) 的验收版本开始。以 [OpenAPI](../../api/openapi.yaml) 对应操作的请求和成功响应为交接类型，以 [DBML](../../database/afterread.dbml) 对应表为字段依据。标为 `checks` 的文件只放测试辅助逻辑。

### M3.1 · 待审草稿、确认与知识版本

- 依赖　M2.4
- 新建　`backend/src/afterread/modules/knowledge/confirm.py`、`backend/migrations/versions/0301_cards.py`、`backend/src/afterread/api/drafts.py`、`backend/src/afterread/api/cards.py`、`web/src/features/knowledge/DraftEditor.tsx`、`web/src/features/knowledge/Cards.tsx`、`backend/tests/integration/test_confirm_race.py`、`backend/tests/test_confirm.py`
- 修改　`backend/src/afterread/modules/reading/sources.py`
- 初建表　`cards`、`card_versions`、`drafts`、`draft_sources`
- 补齐外键　`sources.card_version_id` → `card_versions`
- 规则接口　`decide_card(mode: str, base: str | None, current: str | None) -> str`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `listDrafts` | `GET /drafts` | 200 | 读取本人待审建议或已处理记录 |
| `createDraft` | `POST /drafts` | 201 | 无需模型，手动创建待审草稿 |
| `getDraft` | `GET /drafts/{draft_id}` | 200 | 读取草稿与基础版本 |
| `editDraft` | `PUT /drafts/{draft_id}` | 200 | 保存编辑或在对照后更新基础版本 |
| `setDraftState` | `POST /drafts/{draft_id}/state` | 200 | 搁置、恢复或拒绝草稿 |
| `confirmDraft` | `POST /drafts/{draft_id}/confirm` | 200 | 本人确认最终内容并一次性入库 |
| `listCards` | `GET /cards` | 200 | 按知识身份展示，阅读遍次筛选按版本归属去重 |
| `getCard` | `GET /cards/{card_id}` | 200 | 读取最新有效观点和当前温习计划 |
| `deleteCard` | `DELETE /cards/{card_id}` | 204 | 删除知识，历史引用保留不可用标志 |
| `listCardVersions` | `GET /cards/{card_id}/versions` | 200 | 查看知识演变及历史依据 |
| `getCardVersion` | `GET /cards/{card_id}/versions/{version_id}` | 200 | 打开一版具体观点 |
| `archiveCard` | `PUT /cards/{card_id}/archive` | 200 | 归档时暂停提醒，恢复时不补发 |

- [ ] **先写失败用例**　放入 `backend/tests/test_confirm.py`。

```python
from afterread.modules.knowledge.confirm import decide_card


def test_decide_card():
    assert decide_card("create", None, None) == "new"
    assert decide_card("revise", "v1", "v1") == "append"
    assert decide_card("revise", "v1", "v2") == "conflict"
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_confirm.py -q`。首次应因缺少 `decide_card` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/modules/knowledge/confirm.py`。

```python
def decide_card(mode: str, base: str | None, current: str | None) -> str:
    if mode == "create" and base is None:
        return "new"
    if mode == "revise" and base is not None and base == current:
        return "append"
    return "conflict"
```

- [ ] 在 `backend/migrations/versions/0301_cards.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。本次扩展的列与复合外键同事务生效。同时重建仅允许一个来源非空的检查和唯一索引。从空库和上一迁移各验证一次。
- [ ] 引入 card_version_id 来源和草稿来源关系。先支持知识草稿，其他类型按对应任务启用。允许手动起草、编辑、搁置、拒绝。草稿类型一经创建不得切换，修订和另建按互斥字段校验。
- [ ] 确认事务按读者、请求键、草稿、目标卡和来源的固定顺序锁定。复核草稿修订标记、基础版本和权限，写卡片版本、关系、确认回执。重复相同决定返回原结果。过期基础版返回 409 并保留编辑，不复活已删除资料。
- [ ] **验证实际行为**　两个连接抢同一草稿只产生一个结果。两个不同草稿改同一张卡时，一个成功另一个收到版本冲突。归档后不再出现在常用列表，旧关系仍按当时版本展开。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_confirm.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/knowledge/confirm.py backend/migrations/versions/0301_cards.py backend/src/afterread/api/drafts.py backend/src/afterread/api/cards.py backend/src/afterread/modules/reading/sources.py web/src/features/knowledge/DraftEditor.tsx web/src/features/knowledge/Cards.tsx backend/tests/integration/test_confirm_race.py backend/tests/test_confirm.py
git diff --cached --check
git commit --only -m "feat: M3.1 待审草稿、确认与知识版本" -- backend/src/afterread/modules/knowledge/confirm.py backend/migrations/versions/0301_cards.py backend/src/afterread/api/drafts.py backend/src/afterread/api/cards.py backend/src/afterread/modules/reading/sources.py web/src/features/knowledge/DraftEditor.tsx web/src/features/knowledge/Cards.tsx backend/tests/integration/test_confirm_race.py backend/tests/test_confirm.py
```

### M3.2 · 合书温习与到期计划

- 依赖　M3.1
- 新建　`backend/src/afterread/modules/reviews/schedule.py`、`backend/migrations/versions/0302_reviews.py`、`backend/src/afterread/api/reviews.py`、`backend/src/afterread/modules/reading/visibility.py`、`web/src/features/knowledge/Review.tsx`、`web/src/features/home/Today.tsx`、`backend/tests/integration/test_answer_race.py`、`backend/tests/test_schedule.py`
- 初建表　`review_schedules`、`review_attempts`
- 补齐外键　`sources.attempt_id` → `review_attempts`
- 规则接口　`can_advance(active: bool, issued: str, latest: str, scheduled: str | None, due: str | None) -> bool`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `setSchedule` | `PUT /cards/{card_id}/schedule` | 200 | 设置、推迟、暂停或停止温习计划 |
| `getToday` | `GET /today` | 200 | 读取本人已到期温习与回访，按事项去重 |
| `startAttempt` | `POST /cards/{card_id}/attempts` | 201 | 出题时固定当前版本与日程 |
| `getQuestion` | `GET /attempts/{attempt_id}` | 200 | 恢复题面，始终只返回安全字段 |
| `requestHint` | `POST /attempts/{attempt_id}/hint` | 200 | 本人主动请求有限提示 |
| `answerQuestion` | `PUT /attempts/{attempt_id}/answer` | 200 | 保存本人答案，核对是否能推进原日程 |
| `compareAnswer` | `GET /attempts/{attempt_id}/comparison` | 200 | 作答后主动对照出题时的版本 |
| `listAnswers` | `GET /cards/{card_id}/answers` | 200 | 查询该卡已完成的历史作答 |

- [ ] **先写失败用例**　放入 `backend/tests/test_schedule.py`。

```python
from afterread.modules.reviews.schedule import can_advance


def test_can_advance():
    assert can_advance(True, "v1", "v1", "d1", "d1")
    assert not can_advance(True, "v1", "v2", "d1", "d1")
    assert not can_advance(True, "v2", "v2", None, "d1")
    assert not can_advance(True, "v2", "v2", "d1", "d2")
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_schedule.py -q`。首次应因缺少 `can_advance` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/modules/reviews/schedule.py`。

```python
def can_advance(active: bool, issued: str, latest: str,
                scheduled: str | None, due: str | None) -> bool:
    return active and issued == latest and scheduled is not None and scheduled == due
```

- [ ] 在 `backend/migrations/versions/0302_reviews.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。本次扩展的列与复合外键同事务生效。同时重建仅允许一个来源非空的检查和唯一索引。从空库和上一迁移各验证一次。
- [ ] 增加 attempt_id 来源。每卡至多一份计划。出题时保存题面、版本与到期时间。只返回 SafeQuestion 白名单字段，题面包含答案时改用中性问题。作答前禁止对照、历史提示和旧缓存回流。主动提示记录 hint_used。
- [ ] 只接收本人答案。锁卡后按版本和到期时间条件推进，首答 7 天、下次 30 天。按实际效果返回 schedule_effect，旧版、自主温习和已推进的日程仍可留答。已归档或暂停不提醒，今日按到期状态查询。
- [ ] **验证实际行为**　冻结时间到期后开两个窗口答题，保留两次尝试但只推进一次。先出题再修订，旧答案仍指向原版且不延后提醒。检查浏览器响应正文无原卡标题、答案或出处。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_schedule.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/reviews/schedule.py backend/migrations/versions/0302_reviews.py backend/src/afterread/api/reviews.py backend/src/afterread/modules/reading/visibility.py web/src/features/knowledge/Review.tsx web/src/features/home/Today.tsx backend/tests/integration/test_answer_race.py backend/tests/test_schedule.py
git diff --cached --check
git commit --only -m "feat: M3.2 合书温习与到期计划" -- backend/src/afterread/modules/reviews/schedule.py backend/migrations/versions/0302_reviews.py backend/src/afterread/api/reviews.py backend/src/afterread/modules/reading/visibility.py web/src/features/knowledge/Review.tsx web/src/features/home/Today.tsx backend/tests/integration/test_answer_race.py backend/tests/test_schedule.py
```

### M3.3 · 多书实践、回访和成长统计

- 依赖　M3.1、M3.2
- 新建　`backend/src/afterread/modules/practice/history.py`、`backend/migrations/versions/0303_practices.py`、`backend/src/afterread/api/practices.py`、`web/src/features/growth/Practice.tsx`、`web/src/features/growth/BookProgress.tsx`、`e2e/test_practice.py`、`backend/tests/test_history.py`
- 修改　`backend/src/afterread/api/reviews.py`、`backend/src/afterread/modules/knowledge/confirm.py`
- 初建表　`practices`、`practice_events`
- 补齐外键　`sources.event_id` → `practice_events`
- 规则接口　`tried_count(events: list[tuple[str, str]]) -> int`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `listPractices` | `GET /practices` | 200 | 按书、卡片或状态查看关联行动 |
| `getPractice` | `GET /practices/{practice_id}` | 200 | 打开当前状态与最初计划 |
| `deletePractice` | `DELETE /practices/{practice_id}` | 204 | 删除实践及相关事件内容 |
| `listPracticeEvents` | `GET /practices/{practice_id}/events` | 200 | 回查每次尝试、回访和当时的依据 |
| `recordFollowUp` | `POST /practices/{practice_id}/events` | 201 | 记录尝试、结果、未尝试、推迟、调整或停止 |
| `getBookProgress` | `GET /books/{book_id}/progress` | 200 | 分别汇总阅读天数、知识、修订与行动 |

- [ ] **先写失败用例**　放入 `backend/tests/test_history.py`。

```python
from afterread.modules.practice.history import tried_count


def test_tried_count():
    events = [("p1", "plan"), ("p1", "postpone"), ("p2", "not_yet")]
    assert tried_count(events) == 0
    assert tried_count(events + [("p1", "attempt"), ("p1", "result")]) == 1
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_history.py -q`。首次应因缺少 `tried_count` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/modules/practice/history.py`。

```python
def tried_count(events: list[tuple[str, str]]) -> int:
    return len({p for p, kind in events if kind in {"attempt", "result"}})
```

- [ ] 在 `backend/migrations/versions/0303_practices.py` 中按依赖顺序建表和索引。为私人表同步加入读者约束和行级策略。本次扩展的列与复合外键同事务生效。同时重建仅允许一个来源非空的检查和唯一索引。从空库和上一迁移各验证一次。
- [ ] 增加 event_id 来源。启用实践草稿。由原话、书摘或知识版本带入至少一个来源，确认时一起创建实践和第一条计划事件。多个来源按书去重，跨书时保留各自的确切版本。
- [ ] 锁实践校验 expected_seq，按顺序追加调整、尝试、结果、未尝试、推迟或停止事件。同时更新当前状态及下一次回访。今日加入回访，统计按阅读日期、卡片、修订和实践身份分别去重。
- [ ] **验证实际行为**　同一实践从两本书可查，成长总览只计一次。先推迟、再记未尝试都不算已实践。记录一次尝试及结果只计一件做过的事。停跟后今日不再展示。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_history.py -q`，预期全部通过。另跑 `uv run --project backend pytest e2e/test_practice.py -q`，确认集成用例通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/practice/history.py backend/migrations/versions/0303_practices.py backend/src/afterread/api/practices.py backend/src/afterread/api/reviews.py backend/src/afterread/modules/knowledge/confirm.py web/src/features/growth/Practice.tsx web/src/features/growth/BookProgress.tsx e2e/test_practice.py backend/tests/test_history.py
git diff --cached --check
git commit --only -m "feat: M3.3 多书实践、回访和成长统计" -- backend/src/afterread/modules/practice/history.py backend/migrations/versions/0303_practices.py backend/src/afterread/api/practices.py backend/src/afterread/api/reviews.py backend/src/afterread/modules/knowledge/confirm.py web/src/features/growth/Practice.tsx web/src/features/growth/BookProgress.tsx e2e/test_practice.py backend/tests/test_history.py
```

### M3.4 · 重读与无模型完整验收

- 依赖　M3.3
- 新建　`backend/src/afterread/modules/reading/comparison.py`、`web/src/features/reading/Compare.tsx`、`e2e/test_lychee_offline.py`、`backend/tests/test_comparison.py`
- 修改　`backend/src/afterread/api/library.py`、`backend/src/afterread/modules/reading/visibility.py`、`web/src/features/knowledge/DraftEditor.tsx`
- 规则接口　`can_compare(current: str, note_reading: str, kind: str, own: bool) -> bool`

| 操作 | 同源请求 | 成功状态 | 交付行为 |
| --- | --- | --- | --- |
| `compareReadings` | `POST /readings/{reading_id}/comparisons` | 200 | 先保存本遍的独立判断，再主动对照其他遍次 |

- [ ] **先写失败用例**　放入 `backend/tests/test_comparison.py`。

```python
from afterread.modules.reading.comparison import can_compare


def test_can_compare():
    assert can_compare("r2", "r2", "initial", True)
    assert not can_compare("r2", "r1", "initial", True)
    assert not can_compare("r2", "r2", "excerpt", True)
```

- [ ] 运行 `uv run --project backend pytest backend/tests/test_comparison.py -q`。首次应因缺少 `can_compare` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [ ] **实现最小规则**　放入 `backend/src/afterread/modules/reading/comparison.py`。

```python
def can_compare(current: str, note_reading: str, kind: str, own: bool) -> bool:
    return own and current == note_reading and kind == "initial"
```

- [ ] 仅允许本人在当前遍次已经保存且未被删除的独立判断作为对照依据。进入重读页清除上遍缓存。主动请求前旧结论、暗示性标题、摘要和缩略图一并隐藏。手动原卡选择明确时默认修订，模糊匹配时先选目标。
- [ ] 对照面板显示两遍日期、原话、不同依据和当前基础版。选择另建时清掉目标及基础版本，用户可保留相关链接。修订不复制计划，展示原卡和新卡各自结果。补上跨页返回来源定位。
- [ ] **验证实际行为**　运行 `uv run --project backend pytest e2e/test_lychee_offline.py -q`。隔离 B 机后完成总览的八个操作，既有版本、提醒、实践均可打开。分别走修订和另建两个独立样本，模型计数为零。
- [ ] 复跑 `uv run --project backend pytest backend/tests/test_comparison.py -q`，预期全部通过。另跑 `uv run --project backend pytest e2e/test_lychee_offline.py -q`，确认集成用例通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/modules/reading/comparison.py backend/src/afterread/api/library.py backend/src/afterread/modules/reading/visibility.py web/src/features/reading/Compare.tsx web/src/features/knowledge/DraftEditor.tsx e2e/test_lychee_offline.py backend/tests/test_comparison.py
git diff --cached --check
git commit --only -m "feat: M3.4 重读与无模型完整验收" -- backend/src/afterread/modules/reading/comparison.py backend/src/afterread/api/library.py backend/src/afterread/modules/reading/visibility.py web/src/features/reading/Compare.tsx web/src/features/knowledge/DraftEditor.tsx e2e/test_lychee_offline.py backend/tests/test_comparison.py
```

## 阶段验收

- [ ] 一书两遍，一卡两版。第 1 版答案和计划仍可回看。两个窗口只推进一期日程。另建卡时旧卡与日程均不变。
- [ ] 运行 `uv run --no-project --script docs/api/check_contract.py` 和 `uv run --project backend pytest backend/tests -q`。保存测试结果、提交号与未通过的场景，不能用文档校验代替运行验证。
- [ ] 将验收结果写进交付记录，通过后进入 [M4 · 受控伴读与图片识别](2026-12-17-m4-companion.md)。
