# M0 · 工程与运行环境实施计划

> **给执行者**　实施时使用 `superpowers:executing-plans` 逐项推进。若选择子代理分工，则使用 `superpowers:subagent-driven-development`。完成验证后再勾选步骤。

**目标**　在开发机用独立测试数据跑通网页、API、业务库和 Worker，断开模型服务仍可启动。

**架构**　API 与 Worker 共用后端包。迁移进程先执行，网页只连接同源入口。

**技术栈**　Python、uv、FastAPI、PostgreSQL、Alembic、Oban for Python、React 19、Vite、Caddy

**依据**　[代码组织](../../architecture.md) · [服务与启动](../../deployment.md) · [任务设计](../specs/2026-12-16-background-jobs-design.md)

## 全局约束

- 阅读[实施总览](../../implementation.md)、[接口约定](../../api.md)和[数据库设计](../../database.md)。本文件列出将创建或修改的文件，执行命令从仓库根目录开始。
- 私人资料从当前会话和事务取得归属。只保存时不调用模型。本人确认后才能写入长期知识、画像与实践。测试只使用虚构账号和隔离环境。
- PC 单一阅读流程。A 机持有业务数据，B 机独立管理模型。读者浏览器不得直连供应商、网关管理面、对象存储或数据库。
- 下方片段验证最小规则。验收还要经过列出的接口、数据库、浏览器或环境用例。每项完成后独立提交。未经授权不接触正式环境。

---

## 文件与交付范围

| 任务 | 规则或验收入口 | 联调重点 |
| --- | --- | --- |
| M0.1 · 单仓库与最小可用的 A 机 | `backend/src/afterread/api/health.py` | 内部能力与验收 |
| M0.2 · 迁移与任务同事务验证 | `backend/tests/checks/dispatch.py` | 内部能力与验收 |
| M0.3 · 同源工作区和持续校验 | `backend/src/afterread/api/errors.py` | 内部能力与验收 |

首次启动先在 M0.1 建立最小的 `backend/pyproject.toml`，配置可安装的 `src/afterread` 包及 pytest 的 `pythonpath = ["src", "tests"]`，将 pytest 加入开发依赖，再运行首个失败测试。以 [OpenAPI](../../api/openapi.yaml) 对应操作的请求和成功响应为交接类型，以 [DBML](../../database/afterread.dbml) 对应表为字段依据。标为 `checks` 的文件只放测试辅助逻辑。

### M0.1 · 单仓库与最小可用的 A 机

已完成于 `7342e54`。M0.2 引入迁移后，空库必须完成迁移才能就绪。

- 依赖　已确认的评审稿和隔离开发环境
- 新建　`backend/src/afterread/api/health.py`、`backend/pyproject.toml`、`backend/uv.lock`、`backend/src/afterread/api/main.py`、`backend/src/afterread/settings.py`、`deploy/afterread/compose.dev.yaml`、`deploy/afterread/Dockerfile`、`.gitignore`、`backend/tests/test_health.py`
- 规则接口　`ready(db_ok: bool, migrations_ok: bool) -> bool`

本项通过内部组件和验收结果交付，不增加对读者开放的 API。

- [x] **先写失败用例**　放入 `backend/tests/test_health.py`。

```python
from afterread.api.health import ready


def test_ready():
    assert ready(True, True)
    assert not ready(True, False)
    assert not ready(False, True)
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_health.py -q`。首次应因缺少 `ready` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/src/afterread/api/health.py`。

```python
def ready(db_ok: bool, migrations_ok: bool) -> bool:
    return db_ok and migrations_ok
```

- [x] 用 uv 创建 Python 后端包，锁定 FastAPI、pytest 和 PostgreSQL 驱动。把环境配置和示例分开，忽略本地凭据、依赖、缓存及测试卷。开发环境仅绑定回环地址，使用独立库名。
- [x] 从 `create_app() -> FastAPI` 注册内部健康探针 `GET /health/live` 和 `GET /health/ready`。存活探针只检查进程，就绪探针短时检查业务库与迁移版本，失败返回 503。没有迁移时允许空基线。两个探针都不创建模型客户端。
- [x] **验证实际行为**　分别模拟空配置、缺业务库、缺网关。缺库就绪返回 503，存活仍为 200，网关不可用时就绪仍为 200。日志不出现连接串。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_health.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/api/health.py backend/pyproject.toml backend/uv.lock backend/src/afterread/api/main.py backend/src/afterread/settings.py deploy/afterread/compose.dev.yaml deploy/afterread/Dockerfile .gitignore backend/tests/test_health.py
git diff --cached --check
git commit --only -m "feat: M0.1 单仓库与最小可用的 A 机" -- backend/src/afterread/api/health.py backend/pyproject.toml backend/uv.lock backend/src/afterread/api/main.py backend/src/afterread/settings.py deploy/afterread/compose.dev.yaml deploy/afterread/Dockerfile .gitignore backend/tests/test_health.py
```

### M0.2 · 迁移与任务同事务验证

已完成于 `8b7eb41` 和 `d8f8284`。采用同一事务入队，禁止自动提交连接。测试覆盖任务正常完成后重启。执行中崩溃后的业务去重由 M2.4 验收。

- 依赖　M0.1
- 新建　`backend/tests/checks/dispatch.py`、`backend/alembic.ini`、`backend/migrations/env.py`、`backend/migrations/versions/0000_baseline.py`、`backend/src/afterread/adapters/postgres.py`、`backend/src/afterread/jobs/worker.py`、`backend/tests/integration/test_enqueue.py`、`backend/src/afterread/jobs/dispatch.py`、`backend/tests/test_dispatch.py`
- 修改　`deploy/afterread/compose.dev.yaml`
- 规则接口　`dispatch_mode(shared_transaction: bool) -> str`

本项通过内部组件和验收结果交付，不增加对读者开放的 API。

- [x] **先写失败用例**　放入 `backend/tests/test_dispatch.py`。

```python
from checks.dispatch import dispatch_mode


def test_dispatch_mode():
    assert dispatch_mode(True) == "transaction"
    assert dispatch_mode(False) == "outbox"
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_dispatch.py -q`。首次应因缺少 `dispatch_mode` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/tests/checks/dispatch.py`。

```python
def dispatch_mode(shared_transaction: bool) -> str:
    return "transaction" if shared_transaction else "outbox"
```

- [x] 在 `backend/migrations/versions/0000_baseline.py` 建立业务空基线。首次从空库升级，重复执行后版本不变。业务表从 M1 起按依赖顺序创建。
- [x] 用 SQLAlchemy 2、psycopg 和 Alembic 连接隔离 PostgreSQL，区分迁移角色与受限业务角色。业务空基线和 Oban 自带表分开维护，worker 复用 API 镜像。迁移未到最新时拦截就绪。
- [x] 在测试库写一条临时业务标记并用同一事务入队，在提交前注入异常。用第二个连接检查回滚。只有业务写入和 Oban 可一起提交或回滚才选直接入队。否则选择同事务保存待投递行，按业务键幂等投递，M2.4 由 `jobs` 实现。选择结果写入配置，禁止运行中猜测切换。
- [x] **验证实际行为**　运行 `uv run --project backend pytest backend/tests/integration/test_enqueue.py -q`。回滚时另一连接既查不到标记也看不到可消费任务。提交后可处理一次，重启 Worker 不重复产生业务结果。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_dispatch.py -q`，预期全部通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/tests/checks/dispatch.py backend/alembic.ini backend/migrations/env.py backend/migrations/versions/0000_baseline.py backend/src/afterread/adapters/postgres.py backend/src/afterread/jobs/worker.py backend/tests/integration/test_enqueue.py deploy/afterread/compose.dev.yaml backend/src/afterread/jobs/dispatch.py backend/tests/test_dispatch.py
git diff --cached --check
git commit --only -m "feat: M0.2 迁移与任务同事务验证" -- backend/tests/checks/dispatch.py backend/alembic.ini backend/migrations/env.py backend/migrations/versions/0000_baseline.py backend/src/afterread/adapters/postgres.py backend/src/afterread/jobs/worker.py backend/tests/integration/test_enqueue.py deploy/afterread/compose.dev.yaml backend/src/afterread/jobs/dispatch.py backend/tests/test_dispatch.py
```

### M0.3 · 同源工作区和持续校验

已完成于 `8fbad7f`。[本地开发与验收记录](../../local-development.md)列出启动和测试命令。远程工作流未触发，实际伴读流留到 M4.3 验收。

- 依赖　M0.1、M0.2
- 新建　`backend/src/afterread/api/errors.py`、`web/package.json`、`web/package-lock.json`、`web/index.html`、`web/vite.config.ts`、`web/tsconfig.json`、`web/src/main.tsx`、`web/src/app/App.tsx`、`web/src/clients/http.ts`、`deploy/afterread/Caddyfile`、`e2e/conftest.py`、`e2e/test_boot.py`、`.github/workflows/checks.yml`、`backend/tests/test_errors.py`
- 修改　`deploy/afterread/compose.dev.yaml`、`backend/pyproject.toml`、`backend/uv.lock`
- 规则接口　`problem(status: int, code: str, request_id: str) -> dict`

本项通过内部组件和验收结果交付，不增加对读者开放的 API。

- [x] **先写失败用例**　放入 `backend/tests/test_errors.py`。

```python
from afterread.api.errors import problem


def test_problem():
    p = problem(503, "DB_UNAVAILABLE", "00000000-0000-4000-8000-000000000001")
    assert p["type"] == "/problems/db-unavailable"
    assert "detail" not in p
```

- [x] 运行 `uv run --project backend pytest backend/tests/test_errors.py -q`。首次应因缺少 `problem` 或断言不满足而失败。若是依赖或数据源错误，先修复环境再重跑。
- [x] **实现最小规则**　放入 `backend/src/afterread/api/errors.py`。

```python
def problem(status: int, code: str, request_id: str) -> dict:
    return {"type": "/problems/" + code.lower().replace("_", "-"),
            "status": status, "title": "请求未完成", "code": code,
            "request_id": request_id}
```

- [x] 创建 React 19、TypeScript、Vite 的空工作区与同源客户端，保留现有原型作视觉参照。FastAPI 统一返回 Problem，前端以请求编号展示故障。Caddy 分离静态资源、API、SSE。探针不向普通用户开放调试信息。
- [x] 建立前端 build、后端 pytest、Playwright 浏览器和现有契约检查。CI 仅使用生成的测试配置与模拟数据。按已实现操作比较方法、路径和响应字段，允许后续阶段尚未注册的接口。缺少本阶段接口须失败。
- [x] **验证实际行为**　执行 `npm --prefix web ci`、`npm --prefix web run build` 和 `uv run --project backend pytest e2e/test_boot.py -q`。网页经同源入口加载，刷新无白屏，模拟数据库不可用时界面提供重试。
- [x] 复跑 `uv run --project backend pytest backend/tests/test_errors.py -q`，预期全部通过。另跑 `uv run --project backend pytest e2e/test_boot.py -q`，确认集成用例通过。仅暂存本任务涉及的文件，核对差异后提交。

```shell
git add -- backend/src/afterread/api/errors.py web/package.json web/package-lock.json web/index.html web/vite.config.ts web/tsconfig.json web/src/main.tsx web/src/app/App.tsx web/src/clients/http.ts deploy/afterread/Caddyfile deploy/afterread/compose.dev.yaml e2e/conftest.py e2e/test_boot.py .github/workflows/checks.yml backend/pyproject.toml backend/uv.lock backend/tests/test_errors.py
git diff --cached --check
git commit --only -m "feat: M0.3 同源工作区和持续校验" -- backend/src/afterread/api/errors.py web/package.json web/package-lock.json web/index.html web/vite.config.ts web/tsconfig.json web/src/main.tsx web/src/app/App.tsx web/src/clients/http.ts deploy/afterread/Caddyfile deploy/afterread/compose.dev.yaml e2e/conftest.py e2e/test_boot.py .github/workflows/checks.yml backend/pyproject.toml backend/uv.lock backend/tests/test_errors.py
```

## 阶段验收

2026 年 12 月 18 日在本机验收。M0 只提供不依赖模型、检索和附件的书房连接页，正文保存从 M2 开始。

- [x] 空库冷启动两次，健康页可见。数据库回滚不遗留队列任务。仅停止模型、检索或文件服务时，纯文字入口仍可用。
- [x] 运行 `uv run --no-project --script docs/api/check_contract.py` 和 `uv run --project backend pytest backend/tests -q`。保存测试结果、提交号与未通过的场景，不能用文档校验代替运行验证。
- [x] 将验收结果写进交付记录，通过后进入 [M1 · 账号与私人书房](2026-12-17-m1-accounts.md)。
