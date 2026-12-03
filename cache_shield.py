"""RP KV-Cache 缓存护盾与提效插件模块（Cache Shield v1.0）。

针对实测发现的 4 大 KV-Cache 掉命中与额度放大元凶提供全链路防护：
1. 静默纯聊护盾（Pure-RP No-Tool Mode）：普通 RP 轮次锁定单次 LLM 往返，禁止模型频繁读/写文件导致 2~3 倍重发上下文；遇到「读档 / 归档 / 记住：」等指令自动智能放行。
2. 模型锁定护盾（Model-Lock Guard）：记录当前 conversation_id 首次建立 KV-Cache 时的绑定模型，防止中途手滑切模型触发 4 万+ Token 缓存雪崩。
3. KV-Cache 热度追踪与智能保活（Warmth Tracker & Auto-Keepalive）：实时计算距上一轮空闲秒数与热度等级（热 / 温 / 临冷 / 已冷），支持手动一键保活或空闲临冷时自动轻量保活（上限保护，避免离机空耗）。
4. 黄金上下文甜蜜区预警（Sweet-Spot Guard）：监控单轮上下文吞吐，超过阈值及时提示一键压缩瘦身，同时量化统计 KV-Cache 累计节省的 Token 与诊断明细。
"""
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

BASE_DIR = Path(__file__).parent
CACHE_SHIELD_CONFIG_FILE = BASE_DIR / "rp_cache_shield.json"

# 服务端隐式 KV-Cache 典型热态窗口（秒）
CACHE_HOT_SEC = 180
CACHE_WARM_SEC = 260
CACHE_TTL_SEC = 300

# 需要读写工作区文件的放行前缀/关键词（命中时不拦截工具调用）
FILE_OP_TRIGGERS = (
    "请先阅读",
    "交接.md",
    "归档",
    "记住：",
    "记住:",
    "更新状态",
    "更新记忆",
    "写入",
    "读档",
    "状态.md",
    "规则.md",
    "剧情摘要",
    "关键事实",
)


def default_shield_config() -> dict:
    return {
        "enabled": True,
        "pure_rp_no_tool": True,       # 日常纯 RP 锁单轮零工具，防 2~3 倍上下文重发
        "model_lock_guard": True,      # 已有热缓存时拦截中途切模型雪崩
        "auto_keepalive": False,       # 临近 300s 过冷时自动轻量保活（默认关闭，用户可按需开启）
        "keepalive_after_sec": 240,    # 触发保活的空闲秒数（180~280）
        "keepalive_max_pings": 2,      # 单次离机最多自动保活次数，防止忘关空烧
        "sweet_spot_tokens": 45000,    # 上下文甜蜜区阈值，超过提示压缩
    }


def load_shield_config() -> dict:
    cfg = default_shield_config()
    if CACHE_SHIELD_CONFIG_FILE.is_file():
        try:
            raw = json.loads(CACHE_SHIELD_CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
                cfg["pure_rp_no_tool"] = bool(raw.get("pure_rp_no_tool", cfg["pure_rp_no_tool"]))
                cfg["model_lock_guard"] = bool(raw.get("model_lock_guard", cfg["model_lock_guard"]))
                cfg["auto_keepalive"] = bool(raw.get("auto_keepalive", cfg["auto_keepalive"]))
                try:
                    ka = int(raw.get("keepalive_after_sec", cfg["keepalive_after_sec"]))
                    cfg["keepalive_after_sec"] = max(120, min(285, ka))
                except (TypeError, ValueError):
                    pass
                try:
                    mp = int(raw.get("keepalive_max_pings", cfg["keepalive_max_pings"]))
                    cfg["keepalive_max_pings"] = max(1, min(5, mp))
                except (TypeError, ValueError):
                    pass
                try:
                    st = int(raw.get("sweet_spot_tokens", cfg["sweet_spot_tokens"]))
                    cfg["sweet_spot_tokens"] = max(20000, min(120000, st))
                except (TypeError, ValueError):
                    pass
        except Exception:
            pass
    return cfg


def save_shield_config(cfg: dict) -> dict:
    clean = default_shield_config()
    clean.update(cfg)
    clean["keepalive_after_sec"] = max(120, min(285, int(clean.get("keepalive_after_sec", 240))))
    clean["keepalive_max_pings"] = max(1, min(5, int(clean.get("keepalive_max_pings", 2))))
    clean["sweet_spot_tokens"] = max(20000, min(120000, int(clean.get("sweet_spot_tokens", 45000))))
    tmp = CACHE_SHIELD_CONFIG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CACHE_SHIELD_CONFIG_FILE)
    return clean


# 运行时会话缓存热度状态（按 conversation_id 追踪）
_WARMTH_STATE: dict[str, dict] = {}
_KEEPALIVE_LOCK: asyncio.Lock | None = None


def _get_keepalive_lock() -> asyncio.Lock:
    global _KEEPALIVE_LOCK
    if _KEEPALIVE_LOCK is None:
        _KEEPALIVE_LOCK = asyncio.Lock()
    return _KEEPALIVE_LOCK


def should_allow_file_tools(user_message: str, is_first_turn_or_compact: bool = False) -> bool:
    """判断本轮消息是否需要放行文件读写工具。"""
    if is_first_turn_or_compact:
        return True
    msg = (user_message or "").strip()
    if not msg:
        return False
    return any(k in msg for k in FILE_OP_TRIGGERS)


def record_turn_activity(
    *,
    conversation_id: str | None,
    session_id: str,
    model_id: str,
    context_tokens: int | None = None,
    cache_hit_rate: float | None = None,
    is_keepalive: bool = False,
) -> None:
    """在每轮对话或保活完成后更新 KV-Cache 热度时间戳与绑定模型。"""
    if not conversation_id:
        return
    now = time.time()
    st = _WARMTH_STATE.get(conversation_id) or {
        "conversation_id": conversation_id,
        "session_id": session_id,
        "locked_model": model_id or "",
        "last_active_ts": now,
        "last_user_ts": now,
        "keepalive_count": 0,
        "total_keepalives": 0,
        "last_context_tokens": 0,
        "last_hit_rate": None,
    }
    st["session_id"] = session_id
    st["last_active_ts"] = now
    if model_id and not is_keepalive:
        st["locked_model"] = model_id
    if context_tokens and context_tokens > 0:
        st["last_context_tokens"] = int(context_tokens)
    if cache_hit_rate is not None:
        st["last_hit_rate"] = float(cache_hit_rate)
    if is_keepalive:
        st["keepalive_count"] = int(st.get("keepalive_count", 0)) + 1
        st["total_keepalives"] = int(st.get("total_keepalives", 0)) + 1
    else:
        st["last_user_ts"] = now
        st["keepalive_count"] = 0
    _WARMTH_STATE[conversation_id] = st


def get_session_warmth(
    *,
    sess: dict | None,
    quota_entries: list[dict] | None = None,
    selected_model: str = "",
) -> dict:
    """汇总当前活跃 RP 会话的 KV-Cache 热度、绑定模型、异常诊断与省流统计。"""
    cfg = load_shield_config()
    conv_id = (sess or {}).get("conversation_id") if isinstance(sess, dict) else None
    sid = (sess or {}).get("id") if isinstance(sess, dict) else None
    msgs = (sess or {}).get("messages") or []

    # 从历史消息与日志恢复最后一次活跃时间、绑定模型和最近上下文体积（重启服务也能无缝续上）
    st = dict(_WARMTH_STATE.get(conv_id) or {}) if conv_id else {}
    last_ai = next((m for m in reversed(msgs) if m.get("role") == "assistant"), None)
    if last_ai:
        if not st.get("last_active_ts") and last_ai.get("created_at"):
            st["last_active_ts"] = float(last_ai["created_at"])
        if not st.get("locked_model") and last_ai.get("model"):
            st["locked_model"] = str(last_ai["model"])
        u = last_ai.get("usage")
        if isinstance(u, dict):
            if not st.get("last_context_tokens") and u.get("prompt_total_tokens"):
                st["last_context_tokens"] = int(u["prompt_total_tokens"])
            if st.get("last_hit_rate") is None and u.get("cache_hit_rate") is not None:
                st["last_hit_rate"] = float(u["cache_hit_rate"])

    now = time.time()
    last_ts = float(st.get("last_active_ts") or 0)
    idle_sec = int(max(0, now - last_ts)) if (conv_id and last_ts > 0) else None

    if not conv_id or idle_sec is None:
        warmth_level = "none"
        warmth_label = "未建缓存"
        remaining_hot_sec = 0
    elif idle_sec < CACHE_HOT_SEC:
        warmth_level = "hot"
        warmth_label = "🔥 热态命中"
        remaining_hot_sec = max(0, CACHE_TTL_SEC - idle_sec)
    elif idle_sec < CACHE_WARM_SEC:
        warmth_level = "warm"
        warmth_label = "🌤 微温（注意及时续聊）"
        remaining_hot_sec = max(0, CACHE_TTL_SEC - idle_sec)
    elif idle_sec < CACHE_TTL_SEC:
        warmth_level = "cooling"
        warmth_label = "⚠️ 即将过期冷却"
        remaining_hot_sec = max(0, CACHE_TTL_SEC - idle_sec)
    else:
        warmth_level = "cold"
        warmth_label = "🧊 已过热窗（下轮将重建缓存）"
        remaining_hot_sec = 0

    locked_model = str(st.get("locked_model") or "")
    cur_model = str(selected_model or "")
    model_mismatch = bool(
        conv_id
        and locked_model
        and cur_model != locked_model
        and warmth_level in ("hot", "warm", "cooling")
    )

    last_ctx_tok = int(st.get("last_context_tokens") or 0)
    over_sweet_spot = bool(last_ctx_tok >= cfg["sweet_spot_tokens"])

    # 分析最近记录，量化缓存健康评分、累计省下的全价输入 Token 与诊断项
    entries = quota_entries or []
    sess_delta_entries = [
        e
        for e in entries
        if (not sid or e.get("session_id") == sid)
        and isinstance(e.get("usage"), dict)
        and e["usage"].get("is_turn_delta", True)
    ]
    all_delta_entries = [
        e
        for e in entries
        if isinstance(e.get("usage"), dict) and e["usage"].get("is_turn_delta", True)
    ]

    total_saved_cache_tokens = sum(int(e["usage"].get("cache_read_tokens") or 0) for e in all_delta_entries)
    sess_saved_cache_tokens = sum(int(e["usage"].get("cache_read_tokens") or 0) for e in sess_delta_entries)

    recent_hits = [float(e["usage"].get("cache_hit_rate") or 0.0) for e in sess_delta_entries[:10]]
    avg_recent_hit = round(sum(recent_hits) / len(recent_hits), 1) if recent_hits else None

    # 识别最近 10 轮里的异常损耗事件（切模型雪崩 / 多轮工具重发）
    diagnostics = []
    if model_mismatch:
        diagnostics.append(
            {
                "level": "danger",
                "title": "检测到模型与当前热缓存不一致",
                "detail": f"当前会话缓存锁定在 `{locked_model}`，而你选了 `{cur_model or '默认模型'}`；直接发送会触发缓存清零雪崩。",
            }
        )
    if warmth_level == "cooling":
        diagnostics.append(
            {
                "level": "warn",
                "title": f"KV-Cache 距冷却仅剩约 {remaining_hot_sec} 秒",
                "detail": "可点「🔥 立即保活」或发一句 RP 续命，避免下一轮重算整套前缀。",
            }
        )
    if over_sweet_spot:
        diagnostics.append(
            {
                "level": "warn",
                "title": f"上下文已达 {last_ctx_tok:,} tok（超出 {cfg['sweet_spot_tokens']:,} 甜蜜区）",
                "detail": "上下文越长，尾部未固化段与工具往返开销越大；建议点「🗜 压缩上下文」轻装减负。",
            }
        )
    # 检查最近 5 轮是否有疑似工具多轮重发（prompt_total_tokens 突增超过前轮 1.5 倍）
    multi_round_hits = 0
    for i in range(min(5, len(sess_delta_entries) - 1)):
        pt_cur = int(sess_delta_entries[i]["usage"].get("prompt_total_tokens") or 0)
        pt_prev = int(sess_delta_entries[i + 1]["usage"].get("prompt_total_tokens") or 0)
        if pt_prev > 15000 and pt_cur > pt_prev * 1.55:
            multi_round_hits += 1
    if multi_round_hits > 0 and not cfg["pure_rp_no_tool"]:
        diagnostics.append(
            {
                "level": "warn",
                "title": f"近 5 轮出现 {multi_round_hits} 次多轮工具往返翻倍扣费",
                "detail": "建议开启「静默纯聊护盾」，平时聊天锁死 1 次往返，仅在读档/记住/归档时读写文件。",
            }
        )
    if not diagnostics:
        diagnostics.append(
            {
                "level": "good",
                "title": "KV-Cache 护盾运行健康",
                "detail": "保持单一模型 + 纯聊单轮往返 + 定期压缩，可将单轮命中率稳在 92%–96%+。",
            }
        )

    # 计算 0~100 综合健康分
    score = 90
    if avg_recent_hit is not None:
        score = int(round(avg_recent_hit))
    if model_mismatch:
        score = max(20, score - 35)
    elif warmth_level == "cold" and conv_id:
        score = max(40, score - 20)
    elif warmth_level == "cooling":
        score = max(55, score - 12)
    if over_sweet_spot:
        score = max(45, score - 8)
    if cfg["pure_rp_no_tool"]:
        score = min(100, score + 3)

    return {
        "config": cfg,
        "conversation_id": conv_id,
        "locked_model": locked_model,
        "selected_model": cur_model,
        "model_mismatch": model_mismatch,
        "idle_sec": idle_sec,
        "remaining_hot_sec": remaining_hot_sec,
        "warmth_level": warmth_level,
        "warmth_label": warmth_label,
        "last_context_tokens": last_ctx_tok,
        "over_sweet_spot": over_sweet_spot,
        "avg_recent_hit": avg_recent_hit,
        "health_score": score,
        "sess_saved_cache_tokens": sess_saved_cache_tokens,
        "total_saved_cache_tokens": total_saved_cache_tokens,
        "keepalive_count": int(st.get("keepalive_count", 0)),
        "total_keepalives": int(st.get("total_keepalives", 0)),
        "diagnostics": diagnostics,
    }


async def run_cache_keepalive_ping(
    *,
    agy_exe: str | None,
    workspace: str,
    conversation_id: str,
    session_id: str,
    model_id: str,
    timeout: float = 35.0,
) -> dict:
    """向已有会话发送一次极轻量的静默保活请求，刷新服务端 KV-Cache TTL 而不干扰剧情。"""
    if not agy_exe:
        raise RuntimeError("未找到 agy.exe")
    if not conversation_id:
        raise ValueError("当前会话尚未建立上下文缓存，无需保活")

    lock = _get_keepalive_lock()
    async with lock:
        ping_prompt = (
            "[SYSTEM CACHE KEEPALIVE - DO NOT CONTINUE STORY, DO NOT CALL TOOLS] "
            "Reply with a single dot `.` only to keep KV-Cache warm."
        )
        cmd = [
            agy_exe,
            "-p",
            ping_prompt,
            "--conversation",
            conversation_id,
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

        t0 = time.perf_counter()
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
        elapsed = round(time.perf_counter() - t0, 1)

        raw_usage = {}
        for raw_line in stdout.decode("utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("event") == "result":
                res = ev.get("result") or {}
                if isinstance(res.get("usage"), dict):
                    raw_usage = res["usage"]

        record_turn_activity(
            conversation_id=conversation_id,
            session_id=session_id,
            model_id=model_id,
            is_keepalive=True,
        )
        return {
            "ok": True,
            "elapsed": elapsed,
            "conversation_id": conversation_id,
            "model": model_id,
            "raw_usage": raw_usage,
        }
