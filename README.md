# Antigravity RP Studio

一个专为 **Antigravity CLI (`agy`)** 打造的轻量、沉浸式、**Google Material You / Gemini 风格** 角色扮演（SillyTavern-like）前端与 **实时额度监控 / KV-Cache 缓存护盾 / 本地上下文压缩 / OOC 导演台 / 酒馆角色卡导入** 一体化套件。

> **零 GPU 依赖 · 仅需 `aiohttp` · 桌面 + 手机双端自适应 · 纯官方 `agy` CLI 直连**
> 不碰任何私有数据库、不提取凭证、不走第三方中转；完全基于官方 `agy -p --output-format stream-json` 与 `agy usage --json` 运行。

---

## ✨ 核心功能

### 1. 📊 实时 Token、缓存命中率与官方额度监控插件 (`quota_monitor.py`)
- **精确单轮增量做差**：自动识别 `agy --conversation` 返回的会话累计用量，按同会话相邻两轮精准做差，准确展示**本轮新增未命中输入、缓存读取、输出（含思考占比）与单轮真实缓存命中率**。
- **官方高精度额度差值**：每轮前后调用官方 `agy usage --json`（精度 `0.0001%`），精确计算**本轮实际扣除的 5 小时限额 % 与周限额 %**，自动区分 `Gemini Models` 与 `Claude and GPT models` 池。
- **续航预估与可视化**：顶栏紧凑实时状态芯片 + 每条角色回复内嵌角标 + 仪表盘抽屉（双池进度条、刷新倒计时、按近期实测均耗估算周额度剩余可聊轮数）。

### 2. ⚡ KV-Cache 缓存护盾与提效插件 (`cache_shield.py`)
- **🔇 静默纯聊护盾**：日常 RP 自动使用 `--mode plan` 锁定单次 LLM 往返，防止模型每聊两句就顺手调工具写文件导致整套上下文 2~3 倍重发；遇到「读档 / 归档 / 记住：」等指令自动智能放行文件工具。
- **🔒 模型防误切护盾**：自动锁定当前会话建立热缓存的模型，中途手滑切模型前弹窗预警拦截，杜绝瞬间清零数万 Token 缓存。
- **🔥 热态倒计时 + 手动/自动轻量保活**：实时显示 5 分钟 KV-Cache 热度倒计时（热 / 温 / 临冷 / 已冷），支持手动一键保活或后台智能自动保活（上下文 ≥15k 且离机最多保活 2 次，防空烧）。
- **📏 上下文甜蜜区预警**：超过 `30k / 45k / 60k` 阈值高亮提示一键压缩，并统计缓存累计省下的全价输入 Token。

### 3. 🗜 一键上下文压缩与本地落盘 (`context_compactor.py`)
- **双模式压缩**：✨ AI 低思考精炼（干净独立请求，不带膨胀历史包袱，失败自动降级） / ⚡ 本地极速归档（0 Token）。
- **本地全套落盘**：自动备份完整原稿到 `{workspace}/对话记录/第XXX次对话.md`、写入高保真压缩快照与热尾原文（近 2 / 4 / 6 轮）到 `{workspace}/压缩记忆/压缩_*.md`，并同步更新 `记忆/剧情摘要.md`、`关键事实.md` 与 `交接.md`。
- **轻装无缝续聊**：保留屏幕聊天记录并插入压缩里程碑卡片，重置膨胀的旧 `conversation_id`，下句对话自动携带紧凑压缩记忆与热尾原文无缝续演。

### 4. 🎬 与模型本体对话（OOC 导演台）
- 独立于主剧情的场外窗口，不让角色出戏、不污染主聊天流。
- **🔗 同会话调教 (OOC)**：直连当前 RP 会话（共享缓存），改文风、控字数、禁套话，下一句 RP 立刻生效，也可直接要求写入 `规则.md`。
- **🧠 独立设定管家**：使用独立干净会话专管修改规则、角色卡、状态与记忆档案，不碰当前 RP 缓存。

### 5. 📥 酒馆角色卡直导 + 📁 多工作区收纳 + ✨ AI 人设向导 (`card_workspace.py`)
- **酒馆角色卡一键导入**：支持拖拽上传或输入本机路径导入 **SillyTavern PNG (v1/v2/v3 `ccv3`/`chara`)、JSON、CharX (`.charx`/`.zip`)**，自动提取内嵌世界书（`设定/世界书.md`）、替换 `{{char}}`/`{{user}}` 宏、保留角色封面与开场白，并为每张卡在 `workspaces/<角色名>/` 独立建文件夹收纳。
  > ⚠️ **PNG 角色卡提醒**：下载 PNG 角色卡时请务必保存**原图文件**（经微信非原图转发或浏览器右键复制图片会剥离 PNG 的 `chara`/`ccv3` 元数据）。若上传的是纯图片，导入器会自动给出提示并支持一键带图转入「AI 人设向导」作为封面。
- **空文件夹 AI 一键建人设**：选中空白文件夹时自动展示初始化向导，用几句话描述角色、世界观与文风，一键生成全套 `AGENTS.md` / `规则.md` / `设定/` / `状态.md` / `交接.md` / `记忆/` 与第一幕开场白（也可 0 Token 使用通用模板）。
- **可视化多工作区切换与目录浏览**：内置已收纳角色卡片列表与本机文件夹浏览器，支持随时切换或新建独立工作区，多角色零串戏。

### 6. 🎨 Google Material You / Gemini 风格 + 桌面/手机双端适配
- **明暗双主题**：默认 Gemini 深色，一键切换 Google 浅色主题；启用弥散壁纸后自动切换可控透明度毛玻璃（支持双指捏合 / `Alt + 滚轮` 局部缩放与纯赏图模式）。
- **双端布局重构**：桌面端（`>= 920px`）采用可折叠左侧导航栏 + 居中 `840px` 阅读列 + 永不截断的自动换行输入工具栏；移动端（`< 920px`）自动切换滑出式抽屉 + 底部「＋ 更多」3×4 完整工具网格。

---

## 🤖 让 AI 帮我一键搭建（懒人推荐）

如果你正在使用 **Antigravity / Claude Code / Codex / Cursor**，直接把本仓库地址发给 AI，并发送下面这句话即可全自动完成环境检查、依赖安装与启动：

```text
请克隆这个仓库，严格按照里面的 INSTALL_FOR_AI.md 帮我在本机完成搭建、检查防火墙与启动服务，然后把电脑访问地址和手机局域网访问地址发给我。
```

面向 AI Agent 的标准部署说明书见：[INSTALL_FOR_AI.md](INSTALL_FOR_AI.md)。

---

## 🛠️ 手动搭建指南（Windows / macOS / Linux）

### 第一步：准备前置环境

1. **安装 Python `3.10+`**
   ```bash
   python --version
   ```
2. **安装并登录官方 Antigravity CLI (`agy`)**
   在终端运行以下命令确认已就绪且账号在线：
   ```bash
   agy --version
   agy usage --json
   ```
   > 只要 `agy usage --json` 能正常返回 JSON 格式的剩余额度，就说明底层 CLI 环境完全 OK。

### 第二步：获取代码并安装依赖

```bash
git clone https://github.com/SDAS123F/agy-rp-studio.git
cd agy-rp-studio
pip install -r requirements.txt
```

> 仅需安装 `aiohttp`。如果在 Windows 上还希望使用 `/terminal` 网页终端，可额外安装可选依赖：`pip install pywinpty`。

### 第三步：启动服务

**Windows (PowerShell)：**
```powershell
# 1. 使用内置示例工作区直接启动（按提示设置访问密码或回车自动生成）
powershell -ExecutionPolicy Bypass -File .\start.ps1

# 2. 或直接指定自己的工作区、端口与密码
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Workspace "D:\my-rp" -Port 7681 -Password "your-strong-pass"
```

**macOS / Linux：**
```bash
chmod +x start.sh
./start.sh ./example-workspace
```

**直接运行 Python（全平台通用）：**
```bash
# 仅本机访问（无需密码）
python server.py --host 127.0.0.1 --port 7681 --workspace "./example-workspace"

# 局域网手机 + 电脑共同访问（强烈建议设置 --credential 密码）
python server.py --host 0.0.0.0 --port 7681 --credential "admin:your-strong-pass" --workspace "./example-workspace"
```

启动后打开终端打印的 `http://127.0.0.1:7681` 即可开始使用！

---

## 📱 手机端访问前置条件与排障清单

想在手机浏览器里随时躺着玩（和电脑共用同一套本地档案与官方 `agy`），请确认满足以下 **4 个前置条件**：

| 前置条件 | 检查要点 | 常见问题与解决方法 |
| :--- | :--- | :--- |
| **1. 同一局域网（或组网）** | 手机和电脑连接在**同一个 Wi-Fi / 路由器**下 | 校园网/公共 Wi-Fi 常开启「AP 隔离」导致设备无法互通，可改用**手机开热点给电脑连**，或安装 **Tailscale / ZeroTier** 异地组网。 |
| **2. 服务端绑定 `0.0.0.0`** | 启动参数必须为 `--host 0.0.0.0`（`start.ps1` / `start.sh` 默认已开启） | 若只绑了 `127.0.0.1`，手机一定连不上；且监听 `0.0.0.0` 时务必通过 `--credential` 设置登录密码。 |
| **3. 电脑防火墙放行端口** | 放行入站 TCP 端口（默认 `7681`） | **Windows 手机打不开 90% 是防火墙拦截！** 用**管理员权限**打开 PowerShell 运行下方命令放行即可。 |
| **4. 代理软件不劫持局域网** | 手机/电脑的代理工具放行局域网网段直连 | 若开启了 Clash / Mihomo TUN 等全局代理，请确保 `192.168.0.0/16`、`10.0.0.0/8` 走直连（DIRECT），否则可能连不上局域网 IP。 |

### Windows 防火墙一键放行端口（管理员 PowerShell）

```powershell
# 放行 7681 端口（若改了端口请把 7681 换成你的端口号）
New-NetFirewallRule -DisplayName "Antigravity RP Studio" -Direction Inbound -Protocol TCP -LocalPort 7681 -Action Allow

# 以后不需要时删除规则：
# Remove-NetFirewallRule -DisplayName "Antigravity RP Studio"
```

### 手机端推荐小技巧
- **添加到主屏幕（类原生 App 体验）**：iOS Safari 点底部「分享 → 添加到主屏幕」，Android Chrome 点右上角「菜单 → 添加到主屏幕」，即可全屏无地址栏沉浸游玩。
- **查看电脑局域网 IP**：Windows 运行 `ipconfig` 看无线网卡的 `IPv4 地址`（通常是 `192.168.x.x`），手机访问 `http://192.168.x.x:7681` 即可。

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
├── INSTALL_FOR_AI.md     # 🤖 面向 AI Agent 的标准化自动部署说明
└── example-workspace/    # 开箱即用的通用 RP Markdown 工作区模板
```

---

## 🔒 隐私与安全声明

- `.gitignore` 已默认排除所有运行态数据、个人角色工作区与壁纸（`rp_*.json`、`workspaces/`、`wallpapers/`、`*.log`）。
- 所有对话与额度查询均通过本机官方 `agy` CLI 执行，不保存、不上传任何账号凭证。
- 局域网开放（`0.0.0.0`）时请务必设置强密码，不建议直接暴露到公网裸奔（如需公网远程访问请套 Tailscale / Cloudflare Tunnel / HTTPS 反向代理）。

---

## 📄 License

[MIT License](LICENSE)
