# AI Agent 自动化部署指南（`INSTALL_FOR_AI.md`）

> 本文档面向 **Antigravity / Claude Code / Codex / Cursor** 等 AI 编程助手编写，包含严格的依赖检查、部署步骤、手机端局域网放行检查与健康验证清单。
> 普通用户只需把本仓库链接发给你的 AI 并说：**「请阅读 `INSTALL_FOR_AI.md` 帮我在本机搭建并启动 Antigravity RP Studio」** 即可。

---

## 0. 约束与边界

- **仅使用官方 CLI**：本项目完全依赖本机已登录的官方 `agy` CLI（`agy -p --output-format stream-json` 与 `agy usage --json`）。严禁绕过鉴权、提取凭证或读取宿主私有数据库。
- **不要提交运行态文件**：`rp_sessions.json`、`rp_quota_log.json`、`rp_ooc_chat.json`、`rp_cache_shield.json`、`rp_workspaces.json`、`workspaces/`、`wallpapers/` 均已加入 `.gitignore`。

---

## 1. 环境预检（必须按顺序验证）

执行以下命令检查宿主环境：

```bash
python --version      # 需要 Python 3.10+（macOS/Linux 可用 python3）
agy --version         # 需要已安装官方 Antigravity CLI
agy usage --json      # 验证已登录且能正常返回 JSON 额度数据
```

- 若 `agy` 不在 `PATH` 中，Windows 默认安装路径为 `%LOCALAPPDATA%\agy\bin\agy.exe`；macOS/Linux 常见路径为 `~/.local/bin/agy` 或 `/usr/local/bin/agy`。
- 若 `agy usage --json` 报未登录错误，请停止自动部署并引导用户先在终端完成 `agy` 登录。

---

## 2. 安装 Python 依赖

在项目根目录执行：

```bash
pip install -r requirements.txt
```

- 仅强制要求 `aiohttp>=3.9.0`。
- 若用户在 Windows 上需要额外使用 `/terminal` 内置网页终端，可按需安装可选依赖：`pip install pywinpty`；未安装时主 RP 页面完全不受影响（后端会自动隐藏终端入口）。

---

## 3. 工作区选择策略

询问或确认用户的角色扮演工作区路径（默认使用仓库内置的 `./example-workspace`）：

- 若用户已有工作区（包含 `规则.md`、`交接.md`、`设定/`）：直接将该目录传给 `--workspace`。
- 若用户指定空文件夹：直接传入即可，打开网页后会自动弹出三选一初始化向导（**导入酒馆角色卡 / AI 一键建人设 / 空白模板**）。
- 用户也可在启动后随时在网页左侧栏「📁 选工作区」动态切换或新建任意角色文件夹。

---

## 4. 启动服务

### 4.1 仅本机电脑访问（无需密码）

```bash
python server.py --host 127.0.0.1 --port 7681 --workspace "./example-workspace"
```

### 4.2 手机 + 电脑局域网访问（强烈建议设置访问密码）

**Windows (PowerShell)：**
```powershell
powershell -ExecutionPolicy Bypass -File ".\start.ps1" -Port 7681 -Username "admin" -Password "<强密码>" -Workspace ".\example-workspace"
```

**macOS / Linux：**
```bash
chmod +x ./start.sh
PORT=7681 RP_USER=admin RP_PASS="<强密码>" ./start.sh ./example-workspace
```

**或直接运行 Python：**
```bash
python server.py --host 0.0.0.0 --port 7681 --credential "admin:<强密码>" --workspace "./example-workspace"
```

---

## 5. 手机端局域网前置条件检查

若用户需要通过手机浏览器访问，请核对并协助确认以下 4 项：

1. **同一局域网**：获取电脑局域网 IPv4（排除 Loopback / WSL / vEthernet / 虚拟代理网卡）：
   - Windows: `Get-NetIPAddress -AddressFamily IPv4`
   - macOS/Linux: `ip addr` 或 `ifconfig`
2. **端口绑定**：确认启动参数包含 `--host 0.0.0.0`。
3. **防火墙放行（Windows 最常见问题）**：
   - 如手机无法打开 `http://<LAN_IP>:7681`，引导用户在**管理员权限 PowerShell** 中放行对应 TCP 端口：
     ```powershell
     New-NetFirewallRule -DisplayName "Antigravity RP Studio 7681" -Direction Inbound -Protocol TCP -LocalPort 7681 -Action Allow
     ```
4. **代理与路由器隔离**：
   - 若电脑开启了代理 TUN 模式，提醒用户确保局域网段（`192.168.0.0/16`、`10.0.0.0/8`）直连不走代理。
   - 若处于开启 AP 隔离的公共 Wi-Fi / 校园网，建议改用手机热点或 Tailscale / ZeroTier 组网。

---

## 6. 健康检查（部署完成判定标准）

启动服务后，对以下接口执行冒烟测试，全部返回 HTTP `200` 且 JSON `ok: true` 即视为部署成功：

1. `GET http://127.0.0.1:7681/` -> `200 OK`（HTML 页面）
2. `GET http://127.0.0.1:7681/static/rp.css` 与 `/static/rp.js` -> `200 OK`
3. `GET http://127.0.0.1:7681/api/rp/bootstrap` -> `200 OK`
4. `GET http://127.0.0.1:7681/api/rp/quota/status` -> `200 OK`（`ok: true`）
5. `GET http://127.0.0.1:7681/api/rp/cache/status` -> `200 OK`（`ok: true`）
6. `GET http://127.0.0.1:7681/api/rp/workspaces` -> `200 OK`（`ok: true`）

> 若设置了 `--credential "admin:<密码>"`，验证请求需携带 Basic Auth 请求头。

完成后，向用户清晰汇报：
- 本机访问地址 `http://127.0.0.1:<PORT>`
- 手机局域网访问地址 `http://<LAN_IP>:<PORT>`
- 登录账号与密码（如已设置）
- 当前挂载的工作区路径
