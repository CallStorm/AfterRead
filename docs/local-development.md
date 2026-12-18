# 掩卷 · 本地开发与 M0 验收

M0 提供可启动的书房首页与连接检查。刷新页面可以重新检查服务。数据库不可用时，页面会提示重试。此时还没有用户账号、阅读记录和 AI 服务。想体验完整阅读流程，请打开[离线原型](prototype/阅读秘书.html)，它只使用浏览器中的示例数据。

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
uv run --locked --project backend pytest e2e/test_boot.py -q
```

运行中的应用只使用受限数据库角色。Alembic 负责业务版本，Oban 的表使用独立 schema。API 与后台工作进程使用同一个镜像，任务通过 [Oban 事务入队](https://oban.pro/docs/py/enqueueing_jobs.html)写入业务连接。Windows 下从 Python API 使用 Oban，Linux 镜像保留 `uvloop` 依赖。

M0 的业务操作数为零。契约测试会比较已实现接口的方法、路径、成功状态与响应字段，新增业务任务时应一起更新对应清单和测试。

## 本地验收记录

| 改动 | 实测结果 |
| --- | --- |
| M0.1 · `7342e54` | 业务库未配置或停机时，进程存活返回 200，就绪返回 503。恢复数据库后就绪返回 200。错误响应和测试日志没有暴露测试连接串 |
| M0.2 · `8b7eb41` | PostgreSQL 17 迁移到 `0000`，重复执行仍为同一版本。业务账号不能建表或改写版本。独立连接在回滚后看不到测试记录和队列任务，提交后两者各一条。重启后两个已提交任务各完成一次 |
| 自动提交保护 · `d8f8284` | 即使 SQLAlchemy 显示正在事务中，若底层 psycopg 连接开启了自动提交，仍拒绝入队。另一个连接确认队列为空 |
| M0.3 · `8fbad7f` | 网页、接口和浏览器请求使用同一个本机地址。测试停库返回 503，页面显示请求编号前八位。恢复数据库后按回车重试成功，保留键盘焦点 |
| 整体验收 | 从 Git 导出应用代码，在不带原有依赖和配置的副本中从空卷冷启动两次，每次都验证数据库停止、网页仍能打开、就绪检查失败和服务恢复。Chrome 在 1440、390、320 像素宽度下没有横向溢出，未向站外发起请求 |

在 Windows 本机执行时，22 项后端测试和 3 项浏览器测试通过。TypeScript、Vite 构建及接口与计划检查均通过。已写入 [GitHub Actions 工作流](../.github/workflows/checks.yml)，尚未运行远程 CI。本机另行检查了 Caddy 解析后的路由顺序和立即转发设置。现有浏览器测试只验证流式路径进入 API，实际流式时延和中断恢复留到 M4.3 验收。

测试只使用合成数据，未连接 LiteLLM、检索服务、对象存储和正式服务器。验证范围止于任务正常完成后重启。若进程在写入业务结果和确认任务完成之间退出，业务去重仍由 M2.4 实现和验收。

下一步按 [M1 账号与私人书房](superpowers/plans/2026-12-17-m1-accounts.md)验证登录、退出、跨读者隔离和连接复用。业务接口的交付顺序见[实施总览](implementation.md)。
