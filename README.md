# Antigravity RP Studio

一个专为 **Antigravity CLI (`agy`)** 打造的轻量、沉浸式、移动端/桌面端通用角色扮演（SillyTavern-like）前端与 **实时额度监控 / KV-Cache 缓存护盾 / 本地上下文压缩 / OOC 导演台** 一体化插件套件。

> **零 GPU 依赖 · 仅需 `aiohttp` · 纯官方 `agy` CLI 直连**
> 不碰任何私有数据库、不提取凭证、不走第三方中转；完全基于官方 `agy -p --output-format stream-json` 与 `agy usage --json` 运行。

---

## ✨ 核心功能

### 1. 📊 实时 Token、缓存命中率与官方额度监控插件 (`quota_monitor.py`)
- **精确单轮增量做差**：自动识别 `agy --conversation` 返回的会话累计用量，按同会话相邻两轮做差，准确展示**本轮新增未命中输入、缓存读取、输出（含思考占比）与单轮真实缓存命中率**。
- **官方高精度额度差值**：在每轮对话前后调用官方 `agy usage --json`（精度 `0.0001%`），精确计算**本轮实际扣除的 5 小时限额 % 与周限额 %**，自动区分 `Gemini Models` 与 `Claude and GPT models` 额度池。
- **续航预估与可视化**：顶部迷你实时监控条 + 每条回复气泡内嵌角标（分级预警缓存命中率）+ 完整仪表盘抽屉（双池进度条、刷新倒计时、按近期实测均耗估算周额度还能再聊约多少轮）。

### 2. ⚡ KV-Cache 缓存护盾与提效插件 (`cache_shield.py`)
- **🔇 静默纯聊护盾**：日常 RP 自动使用 `--mode plan` 锁定单次 LLM 往返，防止模型每聊两句就顺手调工具写文件导致整套上下文 2~3 倍重发；遇到「读档 / 归档 / 记住：」等指令自动智能放行文件工具。
- **🔒 模型防误切护盾**：记住当前会话热缓存绑定的模型，中途误切模型前弹窗预警，杜绝手滑瞬间清零数万 Token 缓存。
- **🔥 热态倒计时 + 一键/后台自动保活**：实时显示 5 分钟 KV-Cache 热度倒计时（热 / 温 / 临冷 / 已冷），支持手动一键保活，或按需开启后台自动轻量保活（含上下文下限与离机最大次数上限防空烧）。
- **📏 上下文甜蜜区预警**：超过 `30k / 45k / 60k` 阈值高亮提醒一键去压缩，并统计缓存累计帮你省下的全价输入 Token。

### 3. 🗜 一键上下文压缩与本地落盘 (`context_compactor.py`)
- **双模式压缩**：
  - **✨ AI 精炼压缩**：以独立干净的 `--effort low` 轻量调用无损提炼结构化记忆（不带膨胀历史包袱，异常自动降级本地模式）。
  - **⚡ 本地极速归档（0 Token）**：完全不耗额度，秒级归档。
- **完整落盘到工作区**：
  - 压缩快照：`{workspace}/压缩记忆/压缩_YYYYMMDD_HHMMSS.md`（并同步 `最新压缩快照.md`）
  - 原稿备份：`{workspace}/对话记录/第XXX次对话.md`
  - 自动联动同步 `记忆/剧情摘要.md`、`记忆/关键事实.md` 与 `交接.md`
- **轻装无缝续聊**：保留界面全部聊天泡泡并插入里程碑分隔卡，清空膨胀的旧 `conversation_id`，下句对话自动将压缩记忆 + 末尾热尾原文（近 2 / 4 / 6 轮）注入新会话，不断片且上下文瞬间瘦身。

### 4. 🎬 与模型本体对话（OOC 导演台）
- 独立于主剧情的场外沟通抽屉，彻底避免角色出戏、不污染主聊天流。
- **🔗 同会话调教 (OOC)**：直连当前 RP 会话（共享缓存），改文风、调字数、禁套话，关掉抽屉发的下一句立刻生效，也可直接让模型把新要求写入 `规则.md`。
- **🧠 独立设定管家**：独立干净会话，专管修改规则、角色卡、状态与记忆档案，不碰当前 RP 缓存。

### 5. 📥 酒馆角色卡直导 + 📁 多工作区收纳 + ✨ AI 人设向导 (`card_workspace.py`)
- **酒馆角色卡一键导入**：支持拖拽/上传 **SillyTavern PNG (v1/v2/v3 `ccv3`/`chara`)、JSON、CharX (`.charx`/`.zip`)**，自动解析内嵌世界书（`character_book` -> `设定/世界书.md`）、替换 `{{char}}`/`{{user}}` 宏、提取开场白，并为每张角色卡在 `workspaces/<角色名>/` 独立建文件夹收纳；如果遇到被聊天软件剥离元数据的纯 PNG 图片，会自动给出清晰诊断并支持一键将该图作为封面转入 AI 人设向导。
- **空文件夹 / 零基础 AI 一键建人设**：选中任意空白目录时自动弹出初始化向导——用几句话描述想要的角色、世界观与文风，一键生成全套 `AGENTS.md` / `规则.md` / `设定/` / `状态.md` / `交接.md` / `记忆/` 与第一幕开场白（也可 0 Token 套用通用模板）。
- **可视化多工作区切换与目录浏览**：内置角色工作区卡片列表与本机目录浏览器，随时切换或新建独立角色文件夹，多角色多世界零串戏。

### 6. 🎨 Google Material You / Gemini 风格 + 真正双端自适应
- **Google Material 3 设计语言**：支持 **Gemini 深色 / Google 浅色** 一键切换；开启弥散壁纸时自动切换为可控透明度毛玻璃，支持双指捏合 / `Alt + 滚轮` 局部缩放与纯赏图模式。
- **桌面 + 移动端双端重构**：
  - 桌面端（`>= 920px`）：标准 Gemini 双栏工作台（可折叠左侧导航栏 + 居中 840px 阅读流 + 自动换行永不截断的悬浮大输入盒）。
  - 移动端（`< 920px`）：单栏沉浸式 App（滑出式导航抽屉 + 底部高频工具 + 「＋ 更多」3×4 网格展开面板，彻底解决窄屏工具栏显示不全问题）。
- **自定义角色与玩家称呼**：在「模型」抽屉顶部随时修改角色名与玩家称呼，全站气泡、归档导出、压缩记忆、OOC 导演台自动同步。

---

## 🚀 快速开始

### 环境要求
- Python `3.10+`
- 已安装并登录官方 **Antigravity CLI (`agy`)**（在终端运行 `agy usage` 正常即可）

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

> 仅需 `aiohttp`。如果在 Windows 上希望同时使用内置的 `/terminal` 网页终端，可额外安装可选依赖：`pip install pywinpty`。

### 2. 一键启动

**Windows (PowerShell)：**

```powershell
# 使用内置示例工作区直接体验
.\start.ps1

# 或指定你自己的角色扮演工作区目录与访问密码
.\start.ps1 -Workspace "D:\my-rp-workspace" -Port 7681 -Password "your-strong-password"
```

**macOS / Linux：**

```bash
chmod +x start.sh
./start.sh ./example-workspace
```

**或直接运行 Python：**

```bash
python server.py --host 0.0.0.0 --port 7681 --credential "admin:yourpass" --workspace "./example-workspace"
```

启动后用电脑或同一局域网手机浏览器访问终端打印出的地址即可开始使用。

---

## 📁 项目结构

```text
agy-rp-studio/
├── server.py             # 核心 aiohttp 服务（流式桥接、会话/档案/壁纸/OOC/插件/工作区路由）
├── card_workspace.py     # 📥 酒馆角色卡解析、多工作区收纳与 AI 人设向导模块
├── quota_monitor.py      # 📊 官方实时额度快照与单轮 Token / 缓存命中率监控模块
├── cache_shield.py       # ⚡ KV-Cache 缓存护盾、模型锁与后台保活模块
├── context_compactor.py  # 🗜 上下文压缩、本地落盘与无缝续接模块
├── rp.html               # Google Material 3 双端自适应单页骨架
├── static/
│   ├── rp.css            # Google Material You 双主题与双端响应式样式
│   ├── rp.js             # 模块化前端交互控制器
│   └── xterm*            # 可选终端前端资源
├── index.html            # 可选内置网页终端前端（需 pywinpty）
├── start.ps1 / start.sh  # Windows & macOS/Linux 一键启动脚本
├── requirements.txt      # 依赖清单
└── example-workspace/    # 开箱即用的通用 RP Markdown 工作区模板
```

---

## 🔒 隐私与安全说明

- `.gitignore` 已默认排除所有本地会话数据（`rp_sessions.json`、`rp_quota_log.json`、`rp_ooc_chat.json`、`rp_cache_shield.json`、`wallpapers/`、`*.log`），不会误提交个人剧情或壁纸。
- 所有模型调用与额度查询均通过本机官方 `agy` CLI 完成，不存储、不转发任何账号凭证。
- 若监听局域网（`0.0.0.0`），请务必设置访问密码（Basic Auth）；仅本机使用时可绑定 `--host 127.0.0.1`。

---

## 📄 License

[MIT License](LICENSE)
