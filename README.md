# 掩卷 · AfterRead

AI 驱动的个人阅读与成长平台。个性化荐书、深度伴读、知识沉淀、温故知新、实践回访，让每一次阅读都成为自己的成长。

> 掩卷沉思，读有所获。

**本机开发版已支持图文笔记、知识卡、合书温习、跨书实践和重读对照。** 按[本地启动说明](docs/local-development.md)运行服务，再[创建首位管理员](docs/accounts.md)。登录后可以[记录阅读进度、整理知识、温习和重读](docs/reading.md)。已支持[模型偏好](docs/local-development.md#模型偏好)，可以[准备讨论和管理授权](docs/reading.md#准备讨论和管理授权)。配置兼容网关后可接收流式回答，也可以[识别单张书摘并校正文字](docs/reading.md#识别单张书摘并校正文字)。下图展示的是[离线原型](docs/prototype/阅读秘书.html)，使用模拟数据。

首版分两台服务器部署。A 机运行 AfterRead 和阅读数据服务，B 机独立运行 LiteLLM Proxy。管理员在 LiteLLM 中配置供应商和模型，掩卷通过 API 调用，读者按用途选择可用模型。原型中的供应商管理页仅保留为早期设计示例。

[首版实施计划](docs/implementation.md) · [技术架构设计总稿](docs/architecture.md) · [数据库设计](docs/database.md) · [API 设计](docs/api.md) · [双机部署与恢复](docs/deployment.md) · [系统拓扑图](docs/diagrams/deployment.svg)

![掩卷首页，继续阅读《长安的荔枝》](docs/prototype/preview/01-今日.png)

## 试一遍《长安的荔枝》

将仓库下载或克隆到电脑，用 Chrome 或 Edge 打开 [阅读秘书.html](docs/prototype/阅读秘书.html)。HTML 已内嵌插画和示例数据，无需安装依赖或填写密钥。

1. 选择「继续阅读」，粘贴截图或写一句疑问，点「稍后思考」。
2. 点「今天读到这儿」，选择打算讨论的片段。也可以只保存。
3. 先说出自己的理解，再让阅读秘书整理。由你确认哪一条值得收入知识库。
4. 打开「温故知新」，试着合书回答。想用一次时，从原记录、知识或讨论发起实践。
5. 在「成长回顾」记录实际结果，点开出处，看看最初的判断有没有变化。

试用数据保存在当前浏览器。左下角「原型演示」可以切换到另一份空白书房。

## 设计资料

| 想了解什么 | 从这里开始 |
| --- | --- |
| 分几步交付、从哪里开始、何时可以试读 | [七阶段总览与验收](docs/implementation.md) · [M0 工程与运行环境](docs/superpowers/plans/2026-12-17-m0-foundation.md) · [M3 无模型试读](docs/superpowers/plans/2026-12-17-m3-knowledge.md) |
| 最新产品范围、核心规则和验收情境 | [当前产品说明](docs/product.md) |
| 系统架构、代码组织、数据管理与跨机职责 | [技术架构设计总稿](docs/architecture.md) |
| 重读时如何修订知识、保留旧答案和行动依据 | [数据库设计与生命周期](docs/database.md) · [核心关系图](docs/diagrams/reading-erd.svg) · [完整表结构](docs/database/afterread.dbml) |
| 前后端如何联调、AI 断线如何恢复、草稿如何确认 | [API 评审稿](docs/api.md) · [伴读时序图](docs/diagrams/companion-api.svg) · [OpenAPI 文件](docs/api/openapi.yaml) |
| 容器、资源预算、备份恢复和版本回退 | [双机部署评审稿](docs/deployment.md) |
| 如何邀请成员、找回账号和隔离不同读者的资料 | [内置账号与书房权限设计](docs/superpowers/specs/2026-12-16-account-access-design.md) |
| 阅读工作区如何速记、整理知识、导出 Markdown 和展示 AI 回答 | [React 前端与混合编辑设计](docs/superpowers/specs/2026-12-16-frontend-design.md) |
| 如何找回原话、检索近义笔记和核对引用 | [PostgreSQL 与 Qdrant 检索设计](docs/superpowers/specs/2026-12-16-retrieval-design.md) |
| 阅读秘书能查什么、何时停止、哪些操作要本人确认 | [伴读 Agent 与 AG-UI 交互设计](docs/superpowers/specs/2026-12-16-reading-agent-design.md) |
| 如何查看和纠正 AI 对我的了解，重读前如何隐藏答案 | [长期记忆与上下文设计](docs/superpowers/specs/2026-12-16-reading-memory-design.md) |
| 截图和封面存在哪里，哪些图片会交给 AI，如何备份 | [SeaweedFS 与附件管理设计](docs/superpowers/specs/2026-12-16-attachment-storage-design.md) |
| 如何查看后台任务、恢复索引重建、处理失败和到期提醒 | [Oban 后台任务与任务中心](docs/superpowers/specs/2026-12-16-background-jobs-design.md) |
| 怎样查看回答详情、保护阅读隐私和验证模型变更 | [AI 可观测性与效果评估](docs/superpowers/specs/2026-12-17-ai-observability-discussion.md) |
| 如何试用和查看九张页面预览 | [原型体验指南](docs/prototype/README.md) |
| 导读方法与可配置提示词 | [产品设计第三稿](docs/superpowers/specs/2026-12-15-reading-companion-product-v3.md) |
| 早期讨论 · 导师何时主动提问 | [历史资料与主动提问](docs/superpowers/specs/2026-12-15-reading-context-discussion.md) |
| 历史设计 · 已由 LiteLLM 管理界面取代 | [供应商设置](docs/superpowers/specs/reading-secretary-provider-setup.png) · [模型目录](docs/superpowers/specs/reading-secretary-provider-models.png) |

早期文档沿用「阅读秘书」这个名称。产品定名为「掩卷 · AfterRead」后，阅读秘书指应用里的 AI 伴读助手。
