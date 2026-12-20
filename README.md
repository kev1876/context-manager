# 人机交互上下文管理器

一个面向 Codex 的中文 Skill。每个项目有自己的桌面 HTML 手册，在同一页查看做到哪一步、已经定了什么、每步交付了什么。

- 在左侧目录或模块关系图中定位任务，按阶段和子步骤查看做法、预期交付和验收方法。
- 展开步骤，连续查看图解、实例和实际结果。用变更时间线回看决定，并跳转到相关步骤。
- 接手已有项目时先列出状态草案与依据。确认草案前保留原状态。

## 安装

选择一种方式即可。安装前请核对 [Skill 指令](plugins/context-manager/skills/context-manager/SKILL.md) 和 [离线工具](plugins/context-manager/skills/context-manager/scripts/project.py)。

### 直接安装 Skill

[下载并解压仓库](https://github.com/kev1876/context-manager/archive/refs/heads/main.zip)，复制 [context-manager 目录](plugins/context-manager/skills/context-manager) 到本机的 `~/.codex/skills/`。如果配置了 `CODEX_HOME`，请使用该目录下的 `skills/`。已有同名目录时先检查其内容，避免覆盖本地修改。

也可以直接在 Codex 中说「请用 skill-installer 安装 https://github.com/kev1876/context-manager/tree/main/plugins/context-manager/skills/context-manager 」。

使用默认路径安装后应能看到 `~/.codex/skills/context-manager/SKILL.md`。

### 通过 Codex CLI 安装插件

在支持插件的 Codex CLI 中运行以下两条命令。

```sh
codex plugin marketplace add kev1876/context-manager
codex plugin add context-manager@context-manager-tools
```

## 第一次使用

在项目目录打开新的 Codex 对话，选择 `context-manager`（插件版为 `context-manager:context-manager`），输入以下需求。

> 我要整理一份阅读清单。请先建立项目手册，列出目标、阶段、子步骤、每步交付物和验证方法。等我确认后再执行。

打开回复里的固定链接。新项目默认入口是 `人机交互上下文管理器/index.html`，老项目沿用已有入口。勾选只表示认可方案，在聊天中授权执行，核对成果后再通过聊天验收。

## 数据与边界

- 手册支持桌面浏览器离线查看。批注和勾选保存在当前浏览器，需将反馈复制到聊天中才会同步给助手。
- 通用模板不保存项目数据。分享自己的项目页之前，请检查其中的历史、链接与交付物。
- 项目数据采用 [JSON Schema](plugins/context-manager/skills/context-manager/references/project.schema.json)。可选建页和检查工具使用 Python 3.9 或更高版本的标准库，在 Skill 目录下运行 `python3 scripts/project.py --help` 查看用法。
