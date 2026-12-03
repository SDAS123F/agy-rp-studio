"""RP 上下文压缩与本地落盘模块（通用开源版）。

将过长的 RP 会话压缩为高保真结构化记忆文档，并持久化到工作区本地文件：
1. 原始完整对话备份：`{workspace}/对话记录/第XXX次对话.md`
2. 压缩快照文档：`{workspace}/压缩记忆/压缩_YYYYMMDD_HHMMSS.md`（并同步 `最新压缩快照.md`）
3. 可选同步更新：`{workspace}/记忆/剧情摘要.md`、`{workspace}/记忆/关键事实.md`、`{workspace}/交接.md`

压缩后可重置 `conversation_id`，在下一句发送时自动注入紧凑的压缩续接上下文，
既彻底甩掉膨胀历史、降低 Token 与额度消耗，又保证剧情不断片、不丢设定。
"""
import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path


COMPACT_DIR_NAME = "压缩记忆"
LATEST_COMPACT_NAME = "最新压缩快照.md"


def get_compact_dir(workspace: str) -> Path:
    d = Path(workspace).resolve() / COMPACT_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_compact_file(workspace: str, filename: str) -> Path | None:
    if (
        not filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or Path(filename).name != filename
        or not filename.lower().endswith(".md")
    ):
        return None
    root = get_compact_dir(workspace)
    target = (root / filename).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def list_compact_files(workspace: str) -> list[dict]:
    cdir = get_compact_dir(workspace)
    items = []
    for p in sorted(cdir.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file():
            continue
        if p.name == LATEST_COMPACT_NAME:
            continue
        items.append(
            {
                "filename": p.name,
                "rel_path": f"{COMPACT_DIR_NAME}/{p.name}",
                "size": p.stat().st_size,
                "mtime": int(p.stat().st_mtime),
            }
        )
    return items


def estimate_messages_chars_and_tokens(messages: list[dict]) -> dict:
    """估算当前会话文本字符数、轮数及近似上下文 Token。"""
    chat_msgs = [m for m in (messages or []) if m.get("role") in ("user", "assistant")]
    total_chars = sum(len(str(m.get("content") or "")) for m in chat_msgs)
    est_text_tokens = int(round(total_chars * 0.72))

    last_context_tokens = None
    for m in reversed(chat_msgs):
        if m.get("role") == "assistant" and isinstance(m.get("usage"), dict):
            u = m["usage"]
            pt = u.get("prompt_total_tokens")
            if isinstance(pt, (int, float)) and pt > 0:
                last_context_tokens = int(pt)
                break

    return {
        "message_count": len(chat_msgs),
        "turn_count": sum(1 for m in chat_msgs if m.get("role") == "assistant"),
        "total_chars": total_chars,
        "est_text_tokens": est_text_tokens,
        "last_context_tokens": last_context_tokens,
    }


def _next_archive_path(workspace: str) -> tuple[Path, int, str]:
    arc_dir = Path(workspace).resolve() / "对话记录"
    arc_dir.mkdir(parents=True, exist_ok=True)
    max_num = 0
    for f in arc_dir.glob("*.md"):
        m = re.search(r"第(\d+)次对话", f.name)
        if m:
            max_num = max(max_num, int(m.group(1)))
    next_num = max_num + 1
    filename = f"第{next_num:03d}次对话.md"
    return arc_dir / filename, next_num, filename


def backup_raw_transcript(
    workspace: str,
    session_title: str,
    messages: list[dict],
    *,
    user_name: str = "玩家",
    character_name: str = "角色",
) -> dict:
    """将完整未删减对话备份写入 `{workspace}/对话记录/第XXX次对话.md`。"""
    chat_msgs = [m for m in (messages or []) if m.get("role") in ("user", "assistant")]
    out_path, next_num, filename = _next_archive_path(workspace)
    lines = [
        f"# 第 {next_num:03d} 次对话记录（{session_title or 'RP 存档'} · 压缩前完整备份）",
        "",
        f"- **备份时间**：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **消息条数**：{len(chat_msgs)}",
        "",
        "---",
        "",
    ]
    for m in chat_msgs:
        speaker = user_name if m.get("role") == "user" else character_name
        lines.append(f"**【{speaker}】**")
        lines.append(str(m.get("content") or "").strip())
        lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return {
        "filename": filename,
        "rel_path": f"对话记录/{filename}",
        "abs_path": str(out_path),
    }


def _format_dialogue_block(
    messages: list[dict],
    *,
    user_name: str = "玩家",
    character_name: str = "角色",
    max_chars: int = 42000,
) -> str:
    """将消息列表整理为紧凑纯文本供压缩提炼。"""
    parts = []
    for idx, m in enumerate(messages, 1):
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        who = user_name if role == "user" else character_name
        body = str(m.get("content") or "").strip()
        if body:
            parts.append(f"[{idx}] 【{who}】\n{body}")
    full = "\n\n".join(parts)
    if len(full) <= max_chars:
        return full
    head = full[: int(max_chars * 0.25)]
    tail = full[-int(max_chars * 0.72) :]
    return f"{head}\n\n...（中间部分过长已省略，重点保留近期剧情）...\n\n{tail}"


def _build_local_fallback_summary(
    older_msgs: list[dict],
    recent_msgs: list[dict],
    status_info: dict,
    *,
    user_name: str = "玩家",
    character_name: str = "角色",
) -> dict:
    """不调用模型的本地极速结构化提炼（0 Token，也作为 AI 压缩异常时的可靠兜底）。"""
    timeline = []
    for m in older_msgs:
        role = m.get("role")
        content = str(m.get("content") or "").replace("\n", " ").strip()
        if not content:
            continue
        if role == "user":
            snippet = content[:85] + ("…" if len(content) > 85 else "")
            timeline.append(f"- {user_name}：{snippet}")
        elif role == "assistant":
            quotes = re.findall(r"“([^”]{2,60})”|「([^」]{2,60})」", content)
            first_q = next((q[0] or q[1] for q in quotes if (q[0] or q[1])), "")
            q_part = f"（对白：“{first_q}”）" if first_q else ""
            snippet = content[:95] + ("…" if len(content) > 95 else "")
            timeline.append(f"- {character_name}：{snippet}{q_part}")

    if len(timeline) > 24:
        timeline = timeline[:6] + [f"- …（中间共略去 {len(timeline) - 22} 条日常过渡，完整原文见对话备份）…"] + timeline[-16:]

    last_ai = next((str(m.get("content") or "").strip() for m in reversed(recent_msgs or older_msgs) if m.get("role") == "assistant"), "")
    last_user = next((str(m.get("content") or "").strip() for m in reversed(recent_msgs or older_msgs) if m.get("role") == "user"), "")

    scene_time = status_info.get("time") or "承接当前时间线"
    scene_loc = status_info.get("location") or "承接当前地点"
    hook = (last_ai[-120:].replace("\n", " ") if last_ai else (last_user[-100:].replace("\n", " ") if last_user else "承接上一轮现场继续"))

    return {
        "mode_used": "local",
        "title": f"剧情压缩快照（{time.strftime('%m-%d %H:%M')}）",
        "time_and_place": f"{scene_time} · {scene_loc}",
        "current_scene": f"承接上一幕实时状态，{user_name}最后互动：「{last_user[:80]}」，{character_name}回应停留在当前瞬间。",
        "plot_summary": "\n".join(timeline) if timeline else "（本段对话轮数较少，主要内容已完整保留在下方近期原文中。）",
        "key_facts": [],
        "next_hook": hook,
    }


async def _run_ai_compress(
    *,
    agy_exe: str,
    workspace: str,
    model_id: str,
    older_msgs: list[dict],
    recent_msgs: list[dict],
    status_info: dict,
    user_name: str = "玩家",
    character_name: str = "角色",
    timeout: float = 90.0,
) -> dict | None:
    """发起一次干净无历史包袱的轻量 `agy -p` 调用，精准提炼结构化上下文压缩摘要。"""
    source_msgs = older_msgs if older_msgs else recent_msgs
    dialogue_text = _format_dialogue_block(
        source_msgs, user_name=user_name, character_name=character_name, max_chars=36000
    )
    recent_preview = (
        _format_dialogue_block(
            recent_msgs[-4:], user_name=user_name, character_name=character_name, max_chars=6000
        )
        if recent_msgs
        else ""
    )

    prompt = (
        f"你现在是 RP 记忆归档助手，请把下面这段「{user_name}」与「{character_name}」的对话历史，"
        "无损提炼为高密度的上下文压缩 JSON，供新会话无缝续接使用。\n"
        "严格要求：\n"
        "1. 不要读取或修改任何工作区文件，不要调用任何工具，直接输出一个合法 JSON 对象，不要加 Markdown 代码块外的多余说明。\n"
        "2. 忠实保留所有剧情因果、时间地点变更、人物动作状态、情绪氛围、物品、约定与未完结的互动钩子，用客观凝练的语言概括即可。\n"
        "3. 输出 JSON 结构必须严格包含以下字段：\n"
        "{\n"
        '  "title": "本段剧情简短标题（12字以内）",\n'
        '  "time_and_place": "当前最新时间与地点",\n'
        '  "current_scene": "当前精确停留在哪一幕、双方所处状态与情绪氛围（80~160字）",\n'
        '  "plot_summary": "按时间顺序分条总结本段核心剧情进展（Markdown 无序列表，200~450字）",\n'
        '  "key_facts": ["新增的重要约定、物品、人物关系或设定事实（没有则为空数组 []）"],\n'
        '  "next_hook": "紧接着下一句需要承接的精确瞬间与互动钩子（50~100字）"\n'
        "}\n\n"
        f"当前已知状态参考：时间={status_info.get('time', '未知')}，地点={status_info.get('location', '未知')}\n\n"
        f"=== 需要压缩的前情对话 ===\n{dialogue_text}\n"
        + (f"\n=== 末尾保留的近期原文参考（用于校准最终状态与钩子） ===\n{recent_preview}\n" if recent_preview else "")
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

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=workspace,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
            limit=10 * 1024 * 1024,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except Exception:
        return None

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
            if su.get("step_type") == "agent_response":
                d = su.get("text_delta")
                if isinstance(d, str) and d:
                    chunks.append(d)
        elif ev.get("event") == "result":
            res = ev.get("result") or {}
            if res.get("response"):
                final_resp = str(res["response"])

    text = "".join(chunks).strip() or final_resp.strip()
    if not text:
        return None

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None

    facts = obj.get("key_facts")
    if isinstance(facts, str):
        facts = [facts.strip()] if facts.strip() else []
    elif isinstance(facts, list):
        facts = [str(x).strip() for x in facts if str(x).strip()]
    else:
        facts = []

    return {
        "mode_used": "ai",
        "title": str(obj.get("title") or f"剧情压缩快照（{time.strftime('%m-%d %H:%M')}）").strip()[:40],
        "time_and_place": str(obj.get("time_and_place") or "").strip(),
        "current_scene": str(obj.get("current_scene") or "").strip(),
        "plot_summary": str(obj.get("plot_summary") or "").strip(),
        "key_facts": facts[:10],
        "next_hook": str(obj.get("next_hook") or "").strip(),
    }


def _sync_workspace_memory_files(
    *,
    workspace: str,
    summary_obj: dict,
    compact_rel_path: str,
    backup_rel_path: str | None,
) -> list[str]:
    """将压缩摘要同步写入工作区的 `记忆/剧情摘要.md`、`记忆/关键事实.md` 与 `交接.md`。"""
    root = Path(workspace).resolve()
    updated_files = []
    now_str = time.strftime("%Y-%m-%d %H:%M")

    plot_file = root / "记忆" / "剧情摘要.md"
    plot_file.parent.mkdir(parents=True, exist_ok=True)
    plot_block = [
        "",
        f"## 【上下文压缩】{summary_obj.get('title') or now_str}（{now_str}）",
        f"- **时间地点**：{summary_obj.get('time_and_place') or '见状态档'}",
        f"- **压缩快照**：`{compact_rel_path}`" + (f" · 原稿备份：`{backup_rel_path}`" if backup_rel_path else ""),
        f"- **当前幕状态**：{summary_obj.get('current_scene') or ''}",
        "",
        summary_obj.get("plot_summary") or "",
        "",
    ]
    existing_plot = plot_file.read_text(encoding="utf-8") if plot_file.is_file() else "# 剧情摘要\n"
    plot_file.write_text(existing_plot.rstrip() + "\n" + "\n".join(plot_block), encoding="utf-8")
    updated_files.append("记忆/剧情摘要.md")

    facts = summary_obj.get("key_facts") or []
    if facts:
        facts_file = root / "记忆" / "关键事实.md"
        facts_file.parent.mkdir(parents=True, exist_ok=True)
        existing_facts = facts_file.read_text(encoding="utf-8") if facts_file.is_file() else "# 关键事实\n"
        new_lines = [f"\n### 压缩提炼（{now_str}）"] + [f"- {f}" for f in facts]
        facts_file.write_text(existing_facts.rstrip() + "\n" + "\n".join(new_lines) + "\n", encoding="utf-8")
        updated_files.append("记忆/关键事实.md")

    handoff_file = root / "交接.md"
    if handoff_file.is_file():
        try:
            raw_ho = handoff_file.read_text(encoding="utf-8")
            snap_block = (
                "## 二、当前交接快照（每次结束对话或压缩上下文后自动更新）\n\n"
                f"- **最新压缩记忆文件**：`{compact_rel_path}`（最新指针：`{COMPACT_DIR_NAME}/{LATEST_COMPACT_NAME}`）\n"
                + (f"- **最新完整对话备份**：`{backup_rel_path}`\n" if backup_rel_path else "")
                + f"- **当前时间与地点**：{summary_obj.get('time_and_place') or '见状态档'}\n"
                + f"- **当前剧情节点**：{summary_obj.get('title') or '上下文压缩节点'} — {summary_obj.get('current_scene') or ''}\n"
                + f"- **待续接点 / 未完事项**：{summary_obj.get('next_hook') or '紧接上一幕继续互动'}\n"
                + f"- **更新时间**：{now_str}\n"
            )
            pattern = re.compile(r"## 二、当前交接快照[\s\S]*?(?=\n---\n|\n## 三、|\Z)")
            if pattern.search(raw_ho):
                new_ho = pattern.sub(snap_block.rstrip(), raw_ho, count=1)
            else:
                new_ho = raw_ho.rstrip() + "\n\n---\n\n" + snap_block
            handoff_file.write_text(new_ho, encoding="utf-8")
            updated_files.append("交接.md")
        except Exception:
            pass

    return updated_files


def build_resume_injection_prompt(
    compact_doc_rel_path: str,
    compact_markdown: str,
    user_message: str,
    *,
    user_name: str = "玩家",
    character_name: str = "角色",
) -> str:
    """为压缩后的第一条消息构造紧凑、高保真的无缝续接引导头。"""
    trimmed_md = compact_markdown.strip()
    if len(trimmed_md) > 4500:
        trimmed_md = trimmed_md[:4500] + "\n…（更多细节已存于本地压缩文件）"
    return (
        "【系统：上下文已压缩，请以轻装状态无缝接续剧情】\n"
        f"请遵循工作区中的规则与角色设定档案（如 `规则.md`、`设定/`、`状态.md`），保持「{character_name}」的一致口吻与人设。"
        f"以下为刚刚写入本地 `{compact_doc_rel_path}` 的高保真压缩记忆与末尾热尾原文，请直接承接它回复下方「{user_name}」的这一句，不要复述压缩说明，直接入戏续演：\n\n"
        f"<COMPACTED_CONTEXT>\n{trimmed_md}\n</COMPACTED_CONTEXT>\n\n"
        f"【{user_name}的新输入】\n{user_message}"
    )


async def compress_session_to_local_files(
    *,
    workspace: str,
    session_title: str,
    messages: list[dict],
    status_info: dict,
    agy_exe: str | None,
    model_id: str = "",
    mode: str = "ai",
    keep_recent_turns: int = 4,
    backup_transcript: bool = True,
    sync_memory_files: bool = True,
    user_name: str = "玩家",
    character_name: str = "角色",
) -> dict:
    """执行 RP 上下文压缩，将结果写入工作区本地文件，并返回完整压缩报告。"""
    chat_msgs = [m for m in (messages or []) if m.get("role") in ("user", "assistant")]
    if not chat_msgs:
        raise ValueError("当前会话还没有可压缩的聊天记录")

    before_stats = estimate_messages_chars_and_tokens(chat_msgs)

    backup_info = None
    if backup_transcript:
        backup_info = backup_raw_transcript(
            workspace, session_title, chat_msgs, user_name=user_name, character_name=character_name
        )

    keep_turns = max(1, min(10, int(keep_recent_turns)))
    keep_msg_count = min(len(chat_msgs), keep_turns * 2)
    older_msgs = chat_msgs[:-keep_msg_count] if len(chat_msgs) > keep_msg_count else []
    recent_msgs = chat_msgs[-keep_msg_count:] if keep_msg_count > 0 else []

    summary_obj = None
    if mode == "ai" and agy_exe:
        summary_obj = await _run_ai_compress(
            agy_exe=agy_exe,
            workspace=workspace,
            model_id=model_id,
            older_msgs=older_msgs,
            recent_msgs=recent_msgs,
            status_info=status_info,
            user_name=user_name,
            character_name=character_name,
        )
    if not summary_obj:
        summary_obj = _build_local_fallback_summary(
            older_msgs, recent_msgs, status_info, user_name=user_name, character_name=character_name
        )

    now_tag = time.strftime("%Y%m%d_%H%M%S")
    now_human = time.strftime("%Y-%m-%d %H:%M:%S")
    compact_filename = f"压缩_{now_tag}.md"
    compact_dir = get_compact_dir(workspace)
    compact_path = compact_dir / compact_filename
    compact_rel_path = f"{COMPACT_DIR_NAME}/{compact_filename}"

    facts_md = (
        "\n".join(f"- {f}" for f in summary_obj.get("key_facts") or [])
        if summary_obj.get("key_facts")
        else "- （本段暂无新增独立关键事实）"
    )

    recent_lines = []
    for m in recent_msgs:
        who = user_name if m.get("role") == "user" else character_name
        recent_lines.append(f"**【{who}】**\n{str(m.get('content') or '').strip()}\n")
    recent_md = "\n".join(recent_lines).strip() or "（无）"

    md_lines = [
        f"# 上下文压缩快照 · {summary_obj.get('title') or now_tag}",
        "",
        f"- **压缩时间**：{now_human}",
        f"- **来源会话**：{session_title or '未命名会话'}",
        f"- **压缩方式**：{'AI 精炼压缩' if summary_obj.get('mode_used') == 'ai' else '本地极速归档（0 Token）'}",
        f"- **原对话规模**：{before_stats['message_count']} 条消息 / {before_stats['total_chars']} 字"
        + (f"（原上下文约 {before_stats['last_context_tokens']:,} tok）" if before_stats["last_context_tokens"] else ""),
        f"- **热尾保留**：最近 {len(recent_msgs)} 条原文",
    ]
    if backup_info:
        md_lines.append(f"- **完整原稿备份**：`{backup_info['rel_path']}`")
    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 一、当前时间、地点与实时状态",
            f"- **时间与地点**：{summary_obj.get('time_and_place') or '承接当前场景'}",
            f"- **现场状态**：{summary_obj.get('current_scene') or '承接上一幕实时状态'}",
            f"- **待续接钩子**：{summary_obj.get('next_hook') or '紧接末尾原文继续互动'}",
            "",
            "## 二、前情高保真压缩摘要",
            summary_obj.get("plot_summary") or "（已全部保留在下方热尾原文中）",
            "",
            "## 三、新增关键事实与约定",
            facts_md,
            "",
            f"## 四、末尾热尾原文（保留最近 {len(recent_msgs)} 条，直接续接）",
            "",
            recent_md,
            "",
        ]
    )

    compact_md = "\n".join(md_lines)
    compact_path.write_text(compact_md, encoding="utf-8")

    latest_path = compact_dir / LATEST_COMPACT_NAME
    latest_path.write_text(compact_md, encoding="utf-8")

    synced_files = [compact_rel_path, f"{COMPACT_DIR_NAME}/{LATEST_COMPACT_NAME}"]
    if backup_info:
        synced_files.append(backup_info["rel_path"])
    if sync_memory_files:
        synced_files.extend(
            _sync_workspace_memory_files(
                workspace=workspace,
                summary_obj=summary_obj,
                compact_rel_path=compact_rel_path,
                backup_rel_path=backup_info["rel_path"] if backup_info else None,
            )
        )

    after_chars = len(compact_md)
    after_est_tokens = int(round(after_chars * 0.72))
    before_base = before_stats["last_context_tokens"] or max(1, before_stats["est_text_tokens"])
    saved_pct = round(max(0.0, (1.0 - after_est_tokens / max(1, before_base)) * 100.0), 1)

    return {
        "ok": True,
        "mode_used": summary_obj.get("mode_used", "local"),
        "title": summary_obj.get("title") or now_tag,
        "compact_filename": compact_filename,
        "compact_rel_path": compact_rel_path,
        "compact_abs_path": str(compact_path),
        "backup_rel_path": backup_info["rel_path"] if backup_info else None,
        "synced_files": synced_files,
        "before_stats": before_stats,
        "after_chars": after_chars,
        "after_est_tokens": after_est_tokens,
        "saved_pct": saved_pct,
        "kept_recent_messages": len(recent_msgs),
        "compact_markdown": compact_md,
        "summary": summary_obj,
    }
