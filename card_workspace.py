"""酒馆角色卡解析、多工作区收纳管理与 AI 人设向导生成模块。

核心能力：
1. 酒馆角色卡导入：支持 SillyTavern PNG (v1/v2/v3 `ccv3`/`chara` tEXt/iTXt/zTXt)、
   JSON (v1/v2/v3) 与 CharX (`.charx`/`.zip`)，自动在独立目录生成标准 Antigravity RP 工作区。
2. 多工作区管理：支持独立角色文件夹收纳、本机目录浏览、自由切换/新建工作区与状态检测。
3. AI 人设向导：当用户选中空文件夹或需要全新角色时，根据自然语言需求一键生成全套
   `AGENTS.md` / `规则.md` / `设定/` / `状态.md` / `交接.md` / `记忆/` 及开场白。
"""
import asyncio
import base64
import io
import json
import os
import re
import string
import struct
import subprocess
import time
import zipfile
import zlib
from pathlib import Path

BASE_DIR = Path(__file__).parent
DEFAULT_WORKSPACES_ROOT = BASE_DIR / "workspaces"
WORKSPACES_REGISTRY_FILE = BASE_DIR / "rp_workspaces.json"
META_FILENAME = "workspace_meta.json"
AVATAR_FILENAME = "card_avatar.png"


def sanitize_folder_name(name: str, fallback: str = "new_character") -> str:
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    clean = clean.strip(". ")
    return clean[:48] or fallback


def _unique_subdir(parent: Path, base_name: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    safe = sanitize_folder_name(base_name)
    cand = parent / safe
    if not cand.exists():
        return cand
    for i in range(2, 100):
        cand2 = parent / f"{safe}_{i}"
        if not cand2.exists():
            return cand2
    return parent / f"{safe}_{int(time.time())}"


# ==============================================================================
# 1. 酒馆角色卡解析（SillyTavern PNG v1/v2/v3, JSON, CharX/ZIP）
# ==============================================================================


def _extract_png_text_chunks(data: bytes) -> dict[str, str]:
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return {}
    pos = 8
    chunks: dict[str, str] = {}
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8].decode("latin1", errors="ignore")
        cdata = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == "tEXt" and b"\x00" in cdata:
            k, v = cdata.split(b"\x00", 1)
            chunks[k.decode("latin1", errors="ignore").lower()] = v.decode("latin1", errors="ignore")
        elif ctype == "zTXt" and b"\x00" in cdata:
            k, rest = cdata.split(b"\x00", 1)
            if len(rest) >= 2:
                try:
                    raw = zlib.decompress(rest[1:])
                    chunks[k.decode("latin1", errors="ignore").lower()] = raw.decode("utf-8", errors="replace")
                except Exception:
                    pass
        elif ctype == "iTXt" and b"\x00" in cdata:
            try:
                parts = cdata.split(b"\x00", 5)
                if len(parts) >= 6:
                    k = parts[0].decode("latin1", errors="ignore").lower()
                    comp_flag = parts[1][0] if parts[1] else 0
                    raw_val = zlib.decompress(parts[5]) if comp_flag else parts[5]
                    chunks[k] = raw_val.decode("utf-8", errors="replace")
            except Exception:
                pass
        elif ctype == "IEND":
            break
    return chunks


def _decode_card_payload(raw_str: str) -> dict | None:
    s = (raw_str or "").strip()
    if not s:
        return None
    # 先尝试直接 JSON
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    # 再尝试 Base64 解码（SillyTavern 标准）
    try:
        padded = s + "=" * ((4 - len(s) % 4) % 4)
        decoded = base64.b64decode(padded).decode("utf-8", errors="replace")
        obj = json.loads(decoded)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    return None


def _normalize_card_dict(raw_obj: dict) -> dict:
    """将 SillyTavern v1 / v2 / v3 角色卡统一归一化为标准结构。"""
    spec = str(raw_obj.get("spec") or "chara_card_v1")
    d = raw_obj.get("data") if isinstance(raw_obj.get("data"), dict) else raw_obj

    name = str(d.get("name") or raw_obj.get("name") or "未命名角色").strip()
    description = str(d.get("description") or raw_obj.get("description") or "").strip()
    personality = str(d.get("personality") or raw_obj.get("personality") or "").strip()
    scenario = str(d.get("scenario") or raw_obj.get("scenario") or "").strip()
    first_mes = str(d.get("first_mes") or raw_obj.get("first_mes") or "").strip()
    mes_example = str(d.get("mes_example") or raw_obj.get("mes_example") or "").strip()
    system_prompt = str(d.get("system_prompt") or "").strip()
    post_history = str(d.get("post_history_instructions") or "").strip()
    creator_notes = str(d.get("creator_notes") or "").strip()
    creator = str(d.get("creator") or "").strip()
    tags_raw = d.get("tags") if isinstance(d.get("tags"), list) else []
    tags = [str(t).strip() for t in tags_raw if str(t).strip()]
    alt_raw = d.get("alternate_greetings") if isinstance(d.get("alternate_greetings"), list) else []
    alt_greetings = [str(g).strip() for g in alt_raw if str(g).strip()]

    # 提取内嵌世界书（character_book）
    lorebook_entries = []
    lorebook_name = ""
    cb = d.get("character_book")
    if isinstance(cb, dict):
        lorebook_name = str(cb.get("name") or "").strip()
        raw_entries = cb.get("entries")
        if isinstance(raw_entries, dict):
            raw_entries = list(raw_entries.values())
        if isinstance(raw_entries, list):
            for idx, entry in enumerate(raw_entries):
                if not isinstance(entry, dict):
                    continue
                if entry.get("enabled") is False:
                    continue
                content = str(entry.get("content") or "").strip()
                if not content:
                    continue
                keys = entry.get("keys") if isinstance(entry.get("keys"), list) else []
                sec_keys = entry.get("secondary_keys") if isinstance(entry.get("secondary_keys"), list) else []
                lorebook_entries.append(
                    {
                        "title": str(entry.get("comment") or entry.get("name") or f"条目 {idx + 1}").strip(),
                        "keys": [str(k).strip() for k in (keys + sec_keys) if str(k).strip()],
                        "content": content,
                        "order": int(entry.get("insertion_order") or entry.get("order") or idx),
                    }
                )
            lorebook_entries.sort(key=lambda x: x["order"])

    return {
        "spec": spec,
        "name": name,
        "description": description,
        "personality": personality,
        "scenario": scenario,
        "first_mes": first_mes,
        "mes_example": mes_example,
        "system_prompt": system_prompt,
        "post_history_instructions": post_history,
        "creator_notes": creator_notes,
        "creator": creator,
        "tags": tags,
        "alternate_greetings": alt_greetings,
        "lorebook_name": lorebook_name,
        "lorebook_entries": lorebook_entries,
    }


def parse_tavern_card(file_bytes: bytes, filename: str = "") -> dict:
    """解析上传的酒馆角色卡（PNG / JSON / CharX）。

    若 PNG 不含 `chara`/`ccv3` 元数据，返回 `has_card_data=False` 与清晰诊断信息，
    前端可直接引导用户将其作为封面图进入「AI 创建人设向导」。
    """
    ext = Path(filename or "").suffix.lower()
    avatar_bytes: bytes | None = None
    card_obj: dict | None = None

    # 1. PNG 角色卡
    if file_bytes[:8] == b"\x89PNG\r\n\x1a\n" or ext == ".png":
        avatar_bytes = file_bytes
        chunks = _extract_png_text_chunks(file_bytes)
        for key in ("ccv3", "chara"):
            if key in chunks:
                card_obj = _decode_card_payload(chunks[key])
                if card_obj:
                    break
        if not card_obj:
            return {
                "ok": False,
                "has_card_data": False,
                "is_image_only": True,
                "error": (
                    "未在这张 PNG 图片中检测到酒馆角色卡元数据（chara / ccv3）。"
                    "常见原因是图片经由聊天软件或浏览器预览转存时被剥离了 PNG 元数据；"
                    "请下载原始 PNG / JSON 角色卡，或直接使用这张图作为封面通过「AI 人设向导」一键创建工作区！"
                ),
            }

    # 2. CharX / ZIP 角色卡
    elif file_bytes[:4] == b"PK\x03\x04" or ext in (".charx", ".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                names = zf.namelist()
                card_json_name = next((n for n in names if n.lower().endswith("card.json")), None)
                if not card_json_name:
                    card_json_name = next((n for n in names if n.lower().endswith(".json")), None)
                if card_json_name:
                    card_obj = json.loads(zf.read(card_json_name).decode("utf-8", errors="replace"))
                img_name = next(
                    (n for n in names if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))),
                    None,
                )
                if img_name:
                    avatar_bytes = zf.read(img_name)
        except Exception as exc:
            return {"ok": False, "has_card_data": False, "error": f"解析 CharX/ZIP 角色卡失败：{exc}"}
        if not isinstance(card_obj, dict):
            return {"ok": False, "has_card_data": False, "error": "压缩包内未找到有效的角色卡 JSON"}

    # 3. JSON 角色卡
    else:
        try:
            card_obj = json.loads(file_bytes.decode("utf-8", errors="replace"))
        except Exception as exc:
            return {"ok": False, "has_card_data": False, "error": f"无法解析角色卡文件（仅支持 PNG / JSON / CharX）：{exc}"}
        if not isinstance(card_obj, dict):
            return {"ok": False, "has_card_data": False, "error": "JSON 根节点必须为对象"}

    card = _normalize_card_dict(card_obj)
    return {
        "ok": True,
        "has_card_data": True,
        "card": card,
        "avatar_bytes": avatar_bytes,
    }


def _replace_macros(text: str, char_name: str, user_name: str) -> str:
    if not text:
        return ""
    out = re.sub(r"\{\{\s*char\s*\}\}", char_name, text, flags=re.IGNORECASE)
    out = re.sub(r"\{\{\s*user\s*\}\}", user_name, out, flags=re.IGNORECASE)
    return out


# ==============================================================================
# 2. 将角色卡 / 模板 / AI 人设写入独立工作区文件夹
# ==============================================================================


def _write_agents_md(root: Path) -> None:
    content = """# 角色扮演工作区规则（纯文字 RP 模式）

1. **禁止随意调用无关工具**：
   - 本工作区专门用于文字角色扮演，严禁主动读取或调用与剧情无关的外部技能、MCP 工具、终端命令或网页搜索。
2. **精简上下文读写**：
   - 新开对话或读档时，按 `交接.md` 清单读取 `规则.md`、`设定/`、`状态.md` 与 `记忆/`。
   - 日常对话直接用文字推进剧情，避免每轮频繁修改文件导致额外往返开销；仅在状态切换、玩家明确说「记住：」或归档交接时更新档案。
"""
    (root / "AGENTS.md").write_text(content, encoding="utf-8")


def save_workspace_meta(root: Path, meta: dict) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    p = root / META_FILENAME
    tmp = root / f"{META_FILENAME}.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return meta


def load_workspace_meta(root: Path) -> dict:
    p = root / META_FILENAME
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
    return {}


def materialize_card_workspace(
    *,
    card: dict,
    avatar_bytes: bytes | None = None,
    parent_dir: str | None = None,
    folder_name: str | None = None,
    user_name: str = "玩家",
) -> dict:
    """将解析后的酒馆角色卡转换为独立的标准 Antigravity RP 工作区目录。"""
    char_name = str(card.get("name") or "未命名角色").strip()[:40]
    u_name = (user_name or "玩家").strip()[:30]
    parent = Path(parent_dir).resolve() if parent_dir else DEFAULT_WORKSPACES_ROOT.resolve()
    ws_dir = _unique_subdir(parent, folder_name or char_name)
    (ws_dir / "设定").mkdir(parents=True, exist_ok=True)
    (ws_dir / "记忆").mkdir(parents=True, exist_ok=True)
    (ws_dir / "对话记录").mkdir(parents=True, exist_ok=True)
    (ws_dir / "压缩记忆").mkdir(parents=True, exist_ok=True)

    _write_agents_md(ws_dir)

    desc = _replace_macros(card.get("description", ""), char_name, u_name)
    pers = _replace_macros(card.get("personality", ""), char_name, u_name)
    scen = _replace_macros(card.get("scenario", ""), char_name, u_name)
    first_mes = _replace_macros(card.get("first_mes", ""), char_name, u_name)
    mes_ex = _replace_macros(card.get("mes_example", ""), char_name, u_name)
    sys_p = _replace_macros(card.get("system_prompt", ""), char_name, u_name)
    post_h = _replace_macros(card.get("post_history_instructions", ""), char_name, u_name)
    alt_gs = [_replace_macros(g, char_name, u_name) for g in (card.get("alternate_greetings") or [])]

    # 1. 规则.md
    rules_parts = [
        f"# {char_name} · 角色扮演与记忆运行规则",
        "",
        "1. **开场与续演读档**：每次新开对话或读档时，按 `交接.md` 清单读取 `设定/`、`状态.md` 与 `记忆/`。",
        f"2. **角色与视角**：AI 扮演「{char_name}」，用户扮演「{u_name}」。严格保持人设一致性与沉浸感，绝不跳戏或出现 AI 客服腔。",
        "3. **对白与节奏**：对白写在中文双引号 `“”` 内，正面承接玩家的每一个动作与问题，不替玩家做决定，不擅自快进时间或强行拉灯收尾。",
        "4. **三层记忆维护**：场景变动时更新 `状态.md`，重要承诺/物品写入 `记忆/关键事实.md`，阶段剧情写入 `记忆/剧情摘要.md`。",
    ]
    if sys_p:
        rules_parts.extend(["", "## 原角色卡系统指令", "", sys_p])
    if post_h:
        rules_parts.extend(["", "## 补充写作与风格约束", "", post_h])
    (ws_dir / "规则.md").write_text("\n".join(rules_parts) + "\n", encoding="utf-8")

    # 2. 设定/角色卡.md
    char_parts = [f"# 角色设定：{char_name}", ""]
    if card.get("tags"):
        char_parts.append(f"- **标签**：{'、'.join(card['tags'][:12])}")
    if card.get("creator"):
        char_parts.append(f"- **原作者**：{card['creator']}")
    char_parts.append(f"- **来源规格**：{card.get('spec', 'SillyTavern')}")
    char_parts.append("")
    if desc:
        char_parts.extend(["## 角色描述与背景", "", desc, ""])
    if pers:
        char_parts.extend(["## 性格特征", "", pers, ""])
    if scen:
        char_parts.extend(["## 初始场景与关系", "", scen, ""])
    if mes_ex:
        char_parts.extend(["## 对话示例（风格参考）", "", mes_ex, ""])
    if card.get("creator_notes"):
        char_parts.extend(["## 作者备注", "", card["creator_notes"], ""])
    (ws_dir / "设定" / "角色卡.md").write_text("\n".join(char_parts), encoding="utf-8")

    # 3. 设定/世界书.md（如内嵌世界书）
    lore_entries = card.get("lorebook_entries") or []
    if lore_entries:
        lb_lines = [f"# 世界书：{card.get('lorebook_name') or char_name}", ""]
        for ent in lore_entries:
            keys_str = "、".join(ent.get("keys") or [])
            lb_lines.append(f"## {ent['title']}")
            if keys_str:
                lb_lines.append(f"- **关键词**：{keys_str}")
            lb_lines.append("")
            lb_lines.append(_replace_macros(ent["content"], char_name, u_name))
            lb_lines.append("")
        (ws_dir / "设定" / "世界书.md").write_text("\n".join(lb_lines), encoding="utf-8")

    # 4. 状态.md
    scene_brief = (scen.splitlines()[0][:80] if scen else "初始开场场景")
    status_md = (
        "# 当前实时状态\n\n"
        "- **时间**：初始开场\n"
        f"- **地点**：{scene_brief}\n"
        f"- **在场人物**：{char_name}、{u_name}\n"
        f"- **当前状态**：刚刚载入角色卡，等待「{u_name}」回应开场白。\n"
    )
    (ws_dir / "状态.md").write_text(status_md, encoding="utf-8")

    # 5. 记忆/
    (ws_dir / "记忆" / "关键事实.md").write_text("# 关键事实\n\n- （随剧情推进记录重要约定、物品与关系变化）\n", encoding="utf-8")
    (ws_dir / "记忆" / "剧情摘要.md").write_text("# 剧情摘要\n\n- （随剧情推进累计各幕摘要）\n", encoding="utf-8")

    # 6. 交接.md
    handoff_lines = [
        f"# {char_name} · 会话交接文档",
        "",
        "> **读档续聊口令**：`请先阅读 交接.md 完成读档，然后直接接续上次剧情。`",
        "",
        "---",
        "",
        "## 一、读档清单（AI 新开对话必读）",
        "",
        "1. `规则.md` —— 扮演规范与文风约束",
        "2. `设定/角色卡.md` —— 完整角色设定与性格背景",
    ]
    if lore_entries:
        handoff_lines.append("3. `设定/世界书.md` —— 世界观与专有设定条目")
        handoff_lines.append("4. `状态.md` —— 当前时间、地点与在场人物")
        handoff_lines.append("5. `记忆/关键事实.md` & `记忆/剧情摘要.md` —— 长期记忆")
    else:
        handoff_lines.append("3. `状态.md` —— 当前时间、地点与在场人物")
        handoff_lines.append("4. `记忆/关键事实.md` & `记忆/剧情摘要.md` —— 长期记忆")
    handoff_lines.extend(
        [
            "",
            "---",
            "",
            "## 二、当前交接快照（每次结束对话或压缩上下文后自动更新）",
            "",
            f"- **当前时间与地点**：初始开场 · {scene_brief}",
            f"- **当前剧情节点**：角色卡「{char_name}」已载入，开场白已就绪。",
            "- **待续接点 / 未完事项**：承接开场白直接展开互动。",
            f"- **更新时间**：{time.strftime('%Y-%m-%d %H:%M')}",
            "",
        ]
    )
    (ws_dir / "交接.md").write_text("\n".join(handoff_lines), encoding="utf-8")

    # 7. 保存角色立绘封面
    has_avatar = False
    if avatar_bytes:
        try:
            (ws_dir / AVATAR_FILENAME).write_bytes(avatar_bytes)
            has_avatar = True
        except Exception:
            has_avatar = False

    # 8. 保存工作区元数据
    tagline = (pers or desc or scen).replace("\n", " ").strip()[:80]
    meta = save_workspace_meta(
        ws_dir,
        {
            "character_name": char_name,
            "user_name": u_name,
            "tagline": tagline,
            "tags": (card.get("tags") or [])[:8],
            "source": "tavern_card",
            "spec": card.get("spec", ""),
            "has_avatar": has_avatar,
            "first_mes": first_mes,
            "alternate_greetings": alt_gs,
            "lorebook_count": len(lore_entries),
            "created_at": int(time.time()),
        },
    )

    register_workspace(str(ws_dir))
    return {
        "ok": True,
        "workspace": str(ws_dir),
        "character_name": char_name,
        "user_name": u_name,
        "first_mes": first_mes,
        "alternate_greetings": alt_gs,
        "lorebook_count": len(lore_entries),
        "has_avatar": has_avatar,
        "meta": meta,
    }


def init_template_workspace(
    *,
    workspace_dir: str,
    character_name: str = "角色",
    user_name: str = "玩家",
    premise: str = "",
    avatar_bytes: bytes | None = None,
) -> dict:
    """使用清爽通用模板快速初始化一个空工作区（0 Token）。"""
    ws = Path(workspace_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "设定").mkdir(exist_ok=True)
    (ws / "记忆").mkdir(exist_ok=True)
    (ws / "对话记录").mkdir(exist_ok=True)
    (ws / "压缩记忆").mkdir(exist_ok=True)

    c_name = (character_name or "角色").strip()[:30]
    u_name = (user_name or "玩家").strip()[:30]
    _write_agents_md(ws)

    (ws / "规则.md").write_text(
        f"# {c_name} · 角色扮演与记忆规范\n\n"
        f"1. **角色与视角**：AI 扮演「{c_name}」，用户扮演「{u_name}」。\n"
        "2. **对白与节奏**：对白写在中文双引号 `“”` 内，每轮回复 150～300 字，正面承接玩家动作，不替玩家做决定，不强行快进。\n"
        "3. **三层记忆维护**：场景变动更新 `状态.md`，重要事件写入 `记忆/关键事实.md`，阶段剧情写入 `记忆/剧情摘要.md`。\n",
        encoding="utf-8",
    )
    (ws / "设定" / "角色卡.md").write_text(
        f"# 角色设定：{c_name}\n\n"
        f"- **角色名**：{c_name}\n"
        f"- **玩家称呼**：{u_name}\n"
        f"- **核心设定**：{premise.strip() or '（请在此补充角色外貌、性格、关系与世界观设定）'}\n",
        encoding="utf-8",
    )
    (ws / "状态.md").write_text(
        f"# 当前实时状态\n\n- **时间**：开场时刻\n- **地点**：初始场景\n- **在场人物**：{c_name}、{u_name}\n- **当前状态**：故事刚刚开始。\n",
        encoding="utf-8",
    )
    (ws / "记忆" / "关键事实.md").write_text("# 关键事实\n\n- （随剧情推进记录重要事实）\n", encoding="utf-8")
    (ws / "记忆" / "剧情摘要.md").write_text("# 剧情摘要\n\n- （随剧情推进累计剧情摘要）\n", encoding="utf-8")
    (ws / "交接.md").write_text(
        f"# {c_name} · 会话交接文档\n\n"
        "> **读档续聊口令**：`请先阅读 交接.md 完成读档，然后直接接续上次剧情。`\n\n"
        "---\n\n"
        "## 一、读档清单\n\n"
        "1. `规则.md`\n2. `设定/角色卡.md`\n3. `状态.md`\n4. `记忆/关键事实.md` & `记忆/剧情摘要.md`\n\n"
        "---\n\n"
        "## 二、当前交接快照\n\n"
        "- **当前时间与地点**：开场时刻 · 初始场景\n"
        "- **当前剧情节点**：工作区已初始化，等待开演。\n"
        f"- **更新时间**：{time.strftime('%Y-%m-%d %H:%M')}\n",
        encoding="utf-8",
    )
    has_avatar = False
    if avatar_bytes:
        try:
            (ws / AVATAR_FILENAME).write_bytes(avatar_bytes)
            has_avatar = True
        except Exception:
            pass
    meta = save_workspace_meta(
        ws,
        {
            "character_name": c_name,
            "user_name": u_name,
            "tagline": (premise or "通用 RP 角色模板")[:80],
            "source": "template",
            "has_avatar": has_avatar,
            "created_at": int(time.time()),
        },
    )
    register_workspace(str(ws))
    return {"ok": True, "workspace": str(ws), "character_name": c_name, "user_name": u_name, "meta": meta}


async def generate_persona_workspace_with_ai(
    *,
    agy_exe: str | None,
    workspace_dir: str,
    requirement: str,
    character_name: str = "",
    user_name: str = "玩家",
    style_pref: str = "",
    model_id: str = "",
    avatar_bytes: bytes | None = None,
    timeout: float = 120.0,
) -> dict:
    """根据用户的自然语言需求，调用官方 agy 一键生成完整人设、世界观、规则、状态、交接与开场白。"""
    if not requirement.strip():
        raise ValueError("请描述你想创建的角色与世界观需求")
    ws = Path(workspace_dir).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    u_name = (user_name or "玩家").strip()[:30]

    if not agy_exe:
        return init_template_workspace(
            workspace_dir=str(ws),
            character_name=character_name or "新角色",
            user_name=u_name,
            premise=requirement,
            avatar_bytes=avatar_bytes,
        )

    prompt = (
        "你是一位资深文字角色扮演（RP）编剧与设定师。请根据用户的需求，一次性创作出一套完整、丰满、立即可玩的角色扮演设定集，"
        "并严格以单个合法 JSON 对象输出（不要调用任何工具，不要输出 JSON 以外的解释文字）：\n\n"
        "JSON 字段定义：\n"
        "{\n"
        '  "character_name": "角色姓名（若用户已指定则严格沿用，否则取一个贴合题材的好名字）",\n'
        '  "tagline": "一句话角色简介（30字以内）",\n'
        '  "tags": ["标签1", "标签2", "标签3"],\n'
        '  "time": "初始剧情时间",\n'
        '  "location": "初始剧情地点",\n'
        '  "rules_md": "定制的扮演规范与文风铁律（Markdown 正文，包含视角、口吻、对白格式、防套话防跳时间规范）",\n'
        '  "character_md": "详尽丰满的角色设定档案（Markdown 正文：外貌特征、性格反差、说话习惯、过往经历、与玩家的关系与雷区/偏好）",\n'
        '  "world_md": "世界观与周边环境/重要配角设定（Markdown 正文）",\n'
        '  "key_facts": ["初始关键事实/信物/约定1", "初始关键事实2"],\n'
        '  "opening_message": "沉浸式第一幕开场白（200~350字，含细腻环境氛围、动作细节、双引号“”对白与留给玩家的自然互动钩子）"\n'
        "}\n\n"
        f"【用户需求】\n{requirement.strip()}\n"
        + (f"\n【指定角色名】{character_name.strip()}\n" if character_name.strip() else "")
        + f"【玩家称呼】{u_name}\n"
        + (f"【文风偏好】{style_pref.strip()}\n" if style_pref.strip() else "")
    )

    cmd = [
        agy_exe,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--mode",
        "plan",
        "--effort",
        "low",
        "--disable-slash-commands",
    ]
    if model_id:
        cmd.extend(["--model", model_id])

    env = os.environ.copy()
    env["BILLION_CONTEXT_NO_WIDGET"] = "1"
    agy_bin = os.path.dirname(agy_exe)
    if agy_bin and agy_bin not in env.get("PATH", ""):
        sep = ";" if os.name == "nt" else ":"
        env["PATH"] = f"{agy_bin}{sep}{env.get('PATH', '')}"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(ws),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=creationflags,
        limit=10 * 1024 * 1024,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)

    chunks = []
    final_resp = ""
    for raw_line in stdout.decode("utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if ev.get("event") == "step_update":
            su = ev.get("step_update") or {}
            if su.get("step_type") == "agent_response" and isinstance(su.get("text_delta"), str):
                chunks.append(su["text_delta"])
        elif ev.get("event") == "result":
            res = ev.get("result") or {}
            if res.get("response"):
                final_resp = str(res["response"])

    raw_text = "".join(chunks).strip() or final_resp.strip()
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise RuntimeError("AI 未返回可解析的 JSON 人设结构，请重试或换一个模型")

    obj = json.loads(raw_text[start : end + 1])
    c_name = str(obj.get("character_name") or character_name or "新角色").strip()[:30]
    tagline = str(obj.get("tagline") or requirement[:60]).strip()[:80]
    tags = [str(x).strip() for x in (obj.get("tags") or []) if str(x).strip()][:8]
    t_str = str(obj.get("time") or "开场时刻").strip()
    loc_str = str(obj.get("location") or "初始场景").strip()
    rules_md = str(obj.get("rules_md") or "").strip()
    char_md = str(obj.get("character_md") or "").strip()
    world_md = str(obj.get("world_md") or "").strip()
    opening = str(obj.get("opening_message") or "").strip()
    facts = [str(x).strip() for x in (obj.get("key_facts") or []) if str(x).strip()]

    (ws / "设定").mkdir(exist_ok=True)
    (ws / "记忆").mkdir(exist_ok=True)
    (ws / "对话记录").mkdir(exist_ok=True)
    (ws / "压缩记忆").mkdir(exist_ok=True)
    _write_agents_md(ws)

    (ws / "规则.md").write_text(
        f"# {c_name} · 角色扮演与文风规范\n\n"
        + (rules_md or f"1. AI 扮演「{c_name}」，用户扮演「{u_name}」。\n2. 保持人设一致，对白使用中文双引号 `“”`。")
        + "\n",
        encoding="utf-8",
    )
    (ws / "设定" / "角色卡.md").write_text(
        f"# 角色设定：{c_name}\n\n{char_md or requirement}\n",
        encoding="utf-8",
    )
    if world_md:
        (ws / "设定" / "世界观.md").write_text(f"# 世界观与背景设定\n\n{world_md}\n", encoding="utf-8")
    (ws / "状态.md").write_text(
        f"# 当前实时状态\n\n- **时间**：{t_str}\n- **地点**：{loc_str}\n- **在场人物**：{c_name}、{u_name}\n- **当前状态**：第一幕开场。\n",
        encoding="utf-8",
    )
    facts_body = "\n".join(f"- {f}" for f in facts) if facts else "- （随剧情推进记录重要约定与物品）"
    (ws / "记忆" / "关键事实.md").write_text(f"# 关键事实\n\n{facts_body}\n", encoding="utf-8")
    (ws / "记忆" / "剧情摘要.md").write_text(f"# 剧情摘要\n\n- **序幕**：{tagline}\n", encoding="utf-8")
    (ws / "交接.md").write_text(
        f"# {c_name} · 会话交接文档\n\n"
        "> **读档续聊口令**：`请先阅读 交接.md 完成读档，然后直接接续上次剧情。`\n\n"
        "---\n\n"
        "## 一、读档清单\n\n"
        "1. `规则.md`\n2. `设定/角色卡.md`\n"
        + ("3. `设定/世界观.md`\n4. `状态.md`\n5. `记忆/关键事实.md` & `记忆/剧情摘要.md`\n\n" if world_md else "3. `状态.md`\n4. `记忆/关键事实.md` & `记忆/剧情摘要.md`\n\n")
        + "---\n\n"
        "## 二、当前交接快照\n\n"
        f"- **当前时间与地点**：{t_str} · {loc_str}\n"
        f"- **当前剧情节点**：{tagline}\n"
        "- **待续接点 / 未完事项**：承接第一幕开场白展开互动。\n"
        f"- **更新时间**：{time.strftime('%Y-%m-%d %H:%M')}\n",
        encoding="utf-8",
    )

    has_avatar = False
    if avatar_bytes:
        try:
            (ws / AVATAR_FILENAME).write_bytes(avatar_bytes)
            has_avatar = True
        except Exception:
            pass

    meta = save_workspace_meta(
        ws,
        {
            "character_name": c_name,
            "user_name": u_name,
            "tagline": tagline,
            "tags": tags,
            "source": "ai_wizard",
            "has_avatar": has_avatar,
            "first_mes": opening,
            "created_at": int(time.time()),
        },
    )
    register_workspace(str(ws))
    return {
        "ok": True,
        "workspace": str(ws),
        "character_name": c_name,
        "user_name": u_name,
        "tagline": tagline,
        "first_mes": opening,
        "has_avatar": has_avatar,
        "meta": meta,
    }


# ==============================================================================
# 3. 多工作区注册、检测与安全目录浏览器
# ==============================================================================


def _load_registry() -> dict:
    if WORKSPACES_REGISTRY_FILE.is_file():
        try:
            raw = json.loads(WORKSPACES_REGISTRY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                paths = [str(p) for p in (raw.get("paths") or []) if isinstance(p, str)]
                return {
                    "active_workspace": raw.get("active_workspace") if isinstance(raw.get("active_workspace"), str) else "",
                    "paths": paths,
                }
        except Exception:
            pass
    return {"active_workspace": "", "paths": []}


def _save_registry(reg: dict) -> None:
    tmp = WORKSPACES_REGISTRY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, WORKSPACES_REGISTRY_FILE)


def register_workspace(path_str: str, set_active: bool = False) -> None:
    try:
        resolved = str(Path(path_str).resolve())
    except Exception:
        return
    reg = _load_registry()
    paths = [p for p in reg["paths"] if p.lower() != resolved.lower()]
    paths.insert(0, resolved)
    reg["paths"] = paths[:40]
    if set_active:
        reg["active_workspace"] = resolved
    _save_registry(reg)


def get_saved_active_workspace() -> str | None:
    reg = _load_registry()
    act = reg.get("active_workspace") or ""
    if act and os.path.isdir(act):
        return act
    return None


def inspect_workspace(path_str: str) -> dict:
    p = Path(path_str).resolve()
    exists = p.is_dir()
    meta = load_workspace_meta(p) if exists else {}
    has_rules = (p / "规则.md").is_file() if exists else False
    has_handoff = (p / "交接.md").is_file() if exists else False
    has_status = (p / "状态.md").is_file() if exists else False
    has_setting = (p / "设定").is_dir() and any((p / "设定").glob("*.md")) if exists else False
    initialized = bool(has_rules or has_handoff or has_setting)
    has_avatar = (p / AVATAR_FILENAME).is_file() if exists else False
    doc_count = sum(1 for _ in p.rglob("*.md") if not any(part.startswith(".") for part in _.relative_to(p).parts)) if exists else 0

    return {
        "path": str(p),
        "name": p.name or str(p),
        "exists": exists,
        "initialized": initialized,
        "has_rules": has_rules,
        "has_handoff": has_handoff,
        "has_status": has_status,
        "has_setting": has_setting,
        "has_avatar": has_avatar,
        "doc_count": doc_count,
        "character_name": str(meta.get("character_name") or "").strip() or (p.name if initialized else ""),
        "user_name": str(meta.get("user_name") or "").strip() or "玩家",
        "tagline": str(meta.get("tagline") or "").strip(),
        "tags": meta.get("tags") or [],
        "source": str(meta.get("source") or ("custom" if initialized else "empty")),
        "first_mes": str(meta.get("first_mes") or ""),
    }


def list_all_workspaces(current_workspace: str) -> list[dict]:
    """扫描已注册工作区 + `workspaces/` 收纳目录 + `example-workspace`，去重返回完整卡片列表。"""
    seen: set[str] = set()
    ordered_paths: list[str] = []

    def add_path(p_str: str):
        try:
            r = str(Path(p_str).resolve())
        except Exception:
            return
        key = r.lower() if os.name == "nt" else r
        if key not in seen and os.path.isdir(r):
            seen.add(key)
            ordered_paths.append(r)

    if current_workspace:
        add_path(current_workspace)
    reg = _load_registry()
    for p in reg.get("paths") or []:
        add_path(p)
    if DEFAULT_WORKSPACES_ROOT.is_dir():
        for sub in sorted(DEFAULT_WORKSPACES_ROOT.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if sub.is_dir() and not sub.name.startswith("."):
                add_path(str(sub))
    example_dir = BASE_DIR / "example-workspace"
    if example_dir.is_dir():
        add_path(str(example_dir))

    cur_norm = str(Path(current_workspace).resolve()).lower() if (current_workspace and os.name == "nt") else str(Path(current_workspace).resolve()) if current_workspace else ""
    result = []
    for idx, p in enumerate(ordered_paths):
        info = inspect_workspace(p)
        p_norm = p.lower() if os.name == "nt" else p
        info["is_active"] = (p_norm == cur_norm)
        info["id"] = f"ws_{idx}"
        result.append(info)
    return result


def browse_filesystem(target_path: str = "") -> dict:
    """安全的本机目录浏览器，用于前端可视化选择或新建工作区文件夹。"""
    drives = []
    if os.name == "nt":
        for ch in string.ascii_uppercase:
            d = f"{ch}:\\"
            if os.path.isdir(d):
                drives.append(d)
    else:
        drives = ["/"]

    if not target_path or not os.path.isdir(target_path):
        cur = Path(DEFAULT_WORKSPACES_ROOT.resolve() if DEFAULT_WORKSPACES_ROOT.is_dir() else BASE_DIR.resolve())
    else:
        cur = Path(target_path).resolve()

    parent = str(cur.parent) if cur.parent != cur else ""
    subdirs = []
    try:
        for entry in sorted(cur.iterdir(), key=lambda x: x.name.lower()):
            if not entry.is_dir() or entry.name.startswith(".") or entry.name in ("$RECYCLE.BIN", "System Volume Information"):
                continue
            has_rp = (entry / "规则.md").is_file() or (entry / "交接.md").is_file() or (entry / META_FILENAME).is_file()
            subdirs.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "is_rp_workspace": has_rp,
                }
            )
    except PermissionError:
        pass

    return {
        "current_path": str(cur),
        "parent_path": parent,
        "drives": drives,
        "subdirs": subdirs[:200],
        "current_info": inspect_workspace(str(cur)),
    }
