# /// script
# requires-python = ">=3.11"
# dependencies = ["PyYAML==6.0.5"]
# ///
"""核对阶段计划与当前接口、数据库设计。只解析文档，不运行其中的命令。"""

import ast
import re
from pathlib import Path

import yaml

base = Path(__file__).resolve().parent
docs = base.parents[1]
api = yaml.safe_load((docs / "api/openapi.yaml").read_text(encoding="utf8"))
schema = (docs / "database/afterread.dbml").read_text(encoding="utf8")
routes = {}
for url, methods in api["paths"].items():
    for method, entry in methods.items():
        success = [str(k) for k in entry["responses"] if str(k).startswith("2")]
        routes[entry["operationId"]] = (method.upper() + " " + url, success)
tables = set(re.findall(r"^Table (\w+)", schema, re.M))
refs = re.findall(r"^Ref: (\w+)\.(.*?) > (\w+)\.", schema, re.M)
tasks, operations, owners, later, samples = {}, {}, {}, {}, set()
created = {}
overview = (docs / "implementation.md").read_text(encoding="utf8")
files = sorted(base.glob("2026-12-17-m[0-6]-*.md"))


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def record(mapping, key, task):
    require(key not in mapping, f"{key} 重复分配给 {mapping.get(key)} 与 {task}")
    mapping[key] = task


def field(body, key):
    match = re.search(rf"^- {key}　(.+)$", body, re.M)
    return match[1] if match else ""


def inspect_sample(blocks, task, body):
    require(len(blocks) == 2, f"{task} 缺少测试或规则")
    test, rule = [ast.parse(s) for s in blocks]
    use, case = test.body
    require(isinstance(use, ast.ImportFrom), f"{task} 缺少示例导入")
    function = rule.body[0].name
    require(use.names[0].name == function and case.name == f"test_{function}", task)
    require(any(isinstance(n, ast.Assert) for n in ast.walk(case)), task)
    target = use.module.replace(".", "/")
    prefix = "backend/tests/" if target.startswith("checks/") else "backend/src/"
    require(prefix + target + ".py" in field(body, "新建"), f"{task} 示例与规划路径不符")
    path = re.search(r"先写失败用例\*\*　放入 `([^`]+)`", body)
    require(path and path[1] not in samples, f"{task} 测试文件缺失或重名")
    require(created.get(path[1]) == task, f"{task} 未列出测试文件 {path[1]}")
    samples.add(path[1])


require(len(files) == 7, "阶段文件不完整")
for i, path in enumerate(files):
    text = path.read_text(encoding="utf8")
    require(path.name.startswith(f"2026-12-17-m{i}-") and text.startswith(f"# M{i} · "), path)
    chunks = re.split(r"^### (M\d+\.\d+) · .+\n", text, flags=re.M)
    require(len(chunks) > 1, path)
    before = (len(tasks), len(operations), len(owners))
    for number, (task, body) in enumerate(zip(chunks[1::2], chunks[2::2]), 1):
        require(task == f"M{i}.{number}", task)
        deps = set(re.findall(r"M\d+\.\d+", field(body, "依赖")))
        require(deps <= tasks.keys(), f"{task} 依赖不存在或排在后面")
        require(bool(deps) or task == "M0.1", f"{task} 缺少依赖")
        tasks[task] = deps.union(*(tasks[d] for d in deps))
        for name in re.findall(r"`([^`]+)`", field(body, "新建")):
            record(created, name, task)
        for name in re.findall(r"`([^`]+)`", field(body, "修改")):
            require(created.get(name) in tasks[task], f"{task} 缺少创建 {name} 的前置任务")
        for table in re.findall(r"`(\w+)`", field(body, "初建表")):
            record(owners, table, task)
        for source, target in re.findall(r"`(\w+\.\w+)` → `(\w+)`", field(body, "补齐外键")):
            record(later, (source, target), task)
        for op, request, status in re.findall(r"^\| `(\w+)` \| `([^`]+)` \| (\d+) \|", body, re.M):
            record(operations, op, task)
            require(
                op in routes and request == routes[op][0] and status in routes[op][1],
                f"{op} 与 OpenAPI 不符",
            )
        inspect_sample(re.findall(r"```python\n(.*?)```", body, re.S), task, body)
    row = re.search(rf"^\| \[M{i} .*?\]\(([^)]+)\) \| (\d+) \| (\d+) \| (\d+) \|", overview, re.M)
    require(row and row[1] == path.relative_to(docs).as_posix(), f"M{i} 总览链接不符")
    counts = (len(tasks), len(operations), len(owners))
    delta = tuple(n - old for n, old in zip(counts, before))
    require(tuple(map(int, row.groups()[1:])) == delta, f"M{i} 总览数量应为 {delta}")

require(f"| 合计 | {len(tasks)} | {len(operations)} | {len(owners)} |" in overview, "总览合计不符")
require(operations.keys() == routes.keys(), f"接口差异 {operations.keys() ^ routes.keys()}")
require(owners.keys() == tables, f"业务表差异 {owners.keys() ^ tables}")
expected = {}
for child, keys, parent in refs:
    start, end = owners[child], owners[parent]
    if start == end or end in tasks[start]:
        continue
    require(start in tasks[end], f"{child} 与 {parent} 之间缺少迁移顺序")
    column = keys.strip("()").split(", ")[-1]
    expected[(child + "." + column, parent)] = end
require(later == expected, f"跨阶段外键差异 {later.items() ^ expected.items()}")
print(
    f"通过 {len(files)} 个阶段，{len(tasks)} 个任务，{len(operations)} 个接口操作，{len(owners)} 张表，{len(refs)} 条外键，其中 {len(later)} 条分步添加。"
)
