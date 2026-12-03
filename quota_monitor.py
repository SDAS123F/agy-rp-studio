"""反重力 RP 实时 Token、缓存命中率与官方额度消耗监控插件模块。

仅通过官方 `agy usage --json` 与 `agy -p --output-format stream-json` 返回的数据
进行统计、快照比对与持久化记录，不访问任何私有数据库或凭证。

重要说明：
`agy -p --conversation <id> --output-format stream-json` 的 `result.usage` 返回的是
该 `conversation_id` 从开局到当前的**会话累计值**，且语义为：
- `input_tokens`      : 累计未命中缓存的新增输入 Token
- `cache_read_tokens` : 累计命中缓存读取的 Token
- `output_tokens`     : 累计输出 Token（已包含 `thinking_tokens`）
- `thinking_tokens`   : 累计思考 Token（`output_tokens` 的子集）
- `total_tokens`      : `input_tokens + output_tokens`（累计非缓存计费 Token）

因此本模块按 `conversation_id` 保存每轮的原始累计快照，与上一轮做差得到
精确的**单轮增量 Token 与单轮真实缓存命中率**。
"""
import asyncio
import json
import os
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent
QUOTA_LOG_FILE = BASE_DIR / "rp_quota_log.json"
MAX_LOG_ENTRIES = 200

_QUOTA_LOCK: asyncio.Lock | None = None
_QUOTA_CACHE: dict = {"ts": 0.0, "snapshot": None}


def _get_quota_lock() -> asyncio.Lock:
    global _QUOTA_LOCK
    if _QUOTA_LOCK is None:
        _QUOTA_LOCK = asyncio.Lock()
    return _QUOTA_LOCK


def infer_quota_group_key(model_id: str | None) -> str:
    """根据模型 ID 推断所属反重力额度池：'3p'（Claude/GPT）或 'gemini'。"""
    m = (model_id or "").strip().lower()
    if any(k in m for k in ("claude", "opus", "sonnet", "haiku", "gpt", "openai", "o1", "o3")):
        return "3p"
    return "gemini"


def _group_display_name(group_key: str) -> str:
    return "Claude and GPT models" if group_key == "3p" else "Gemini Models"


def _parse_iso_to_local_str(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        local_dt = dt.astimezone()
        return local_dt.strftime("%m-%d %H:%M")
    except Exception:
        return str(iso_str)


def _calc_reset_countdown(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        delta_sec = int((dt - datetime.now(timezone.utc)).total_seconds())
        if delta_sec <= 0:
            return "即将刷新"
        days = delta_sec // 86400
        hours = (delta_sec % 86400) // 3600
        mins = (delta_sec % 3600) // 60
        if days > 0:
            return f"{days}天{hours}小时后"
        if hours > 0:
            return f"{hours}小时{mins}分后"
        return f"{max(1, mins)}分钟后"
    except Exception:
        return ""


def parse_agy_usage_json(raw_text: str) -> dict | None:
    """解析 `agy usage --json` 输出，提取高精度剩余额度比例。"""
    text = (raw_text or "").strip()
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except Exception:
        return None

    cmd_data = (data.get("command") or {}).get("data") or {}
    groups_raw = cmd_data.get("groups") or []
    if not isinstance(groups_raw, list) or not groups_raw:
        return None

    buckets: dict[str, dict] = {}
    groups_out: list[dict] = []

    for g in groups_raw:
        if not isinstance(g, dict):
            continue
        g_name = str(g.get("name") or "")
        g_key = "3p" if ("claude" in g_name.lower() or "gpt" in g_name.lower()) else "gemini"
        g_buckets = []
        for b in g.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            bid = str(b.get("id") or "")
            window = str(b.get("window") or "")
            try:
                frac = float(b.get("remaining_fraction"))
            except (TypeError, ValueError):
                continue
            frac = max(0.0, min(1.0, frac))
            reset_iso = str(b.get("reset_time") or "")
            b_obj = {
                "id": bid,
                "group_key": g_key,
                "group_name": g_name,
                "window": window,
                "name": str(b.get("name") or ""),
                "remaining_fraction": frac,
                "remaining_pct": round(frac * 100.0, 4),
                "reset_time": reset_iso,
                "reset_local": _parse_iso_to_local_str(reset_iso),
                "reset_in": _calc_reset_countdown(reset_iso),
                "description": str(b.get("description") or ""),
            }
            if bid:
                buckets[bid] = b_obj
            g_buckets.append(b_obj)
        groups_out.append(
            {
                "key": g_key,
                "name": g_name,
                "description": str(g.get("description") or ""),
                "buckets": g_buckets,
            }
        )

    return {
        "captured_at": int(time.time()),
        "description": str(cmd_data.get("description") or ""),
        "groups": groups_out,
        "buckets": buckets,
    }


async def fetch_agy_quota_snapshot(
    agy_exe: str | None,
    *,
    force: bool = False,
    max_age: float = 15.0,
    timeout: float = 15.0,
) -> dict | None:
    """异步调用 `agy usage --json` 获取最新反重力官方额度快照。"""
    if not agy_exe:
        return None
    now = time.time()
    if not force and _QUOTA_CACHE["snapshot"] and (now - _QUOTA_CACHE["ts"] <= max_age):
        return _QUOTA_CACHE["snapshot"]

    lock = _get_quota_lock()
    async with lock:
        now2 = time.time()
        if not force and _QUOTA_CACHE["snapshot"] and (now2 - _QUOTA_CACHE["ts"] <= max_age):
            return _QUOTA_CACHE["snapshot"]
        try:
            env = os.environ.copy()
            agy_bin = os.path.dirname(agy_exe)
            if agy_bin and agy_bin not in env.get("PATH", ""):
                sep = ";" if os.name == "nt" else ":"
                env["PATH"] = f"{agy_bin}{sep}{env.get('PATH', '')}"
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = await asyncio.create_subprocess_exec(
                agy_exe,
                "usage",
                "--json",
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            parsed = parse_agy_usage_json(stdout.decode("utf-8", errors="replace"))
            if parsed:
                _QUOTA_CACHE["snapshot"] = parsed
                _QUOTA_CACHE["ts"] = time.time()
                return parsed
        except Exception:
            pass
    return _QUOTA_CACHE["snapshot"]


def _safe_int(val) -> int:
    try:
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def _extract_raw_usage(raw_usage: dict | None) -> dict:
    u = raw_usage if isinstance(raw_usage, dict) else {}
    return {
        "input_tokens": _safe_int(u.get("input_tokens")),
        "cache_read_tokens": _safe_int(
            u.get("cache_read_tokens")
            if u.get("cache_read_tokens") is not None
            else u.get("cache_read_input_tokens")
        ),
        "cache_creation_tokens": _safe_int(
            u.get("cache_creation_tokens")
            if u.get("cache_creation_tokens") is not None
            else u.get("cache_creation_input_tokens")
        ),
        "output_tokens": _safe_int(u.get("output_tokens")),
        "thinking_tokens": _safe_int(u.get("thinking_tokens")),
        "total_tokens": _safe_int(u.get("total_tokens")),
    }


def _calc_single_usage_view(u: dict) -> dict:
    """将一组（单轮差值或累计）原始字段归一化为标准指标。"""
    input_raw = _safe_int(u.get("input_tokens"))
    cache_read = _safe_int(u.get("cache_read_tokens"))
    cache_write = _safe_int(u.get("cache_creation_tokens"))
    output_tokens = _safe_int(u.get("output_tokens"))
    thinking_tokens = _safe_int(u.get("thinking_tokens"))
    total_raw = _safe_int(u.get("total_tokens"))

    # 实测 agy 语义：
    # total_tokens == input_tokens + output_tokens（其中 output_tokens 已包含 thinking_tokens，
    # 且 input_tokens 为未命中缓存的非缓存输入，不包含 cache_read_tokens）。
    # 若未来版本出现 input_tokens 包含 cache_read 的情况，通过 total_raw 自动兼容。
    if cache_read > 0 and input_raw >= cache_read and total_raw > 0:
        # 仅当 input_raw 明显大于 total_raw - output_tokens 且包含 cache_read 时才按包含口径
        if abs(total_raw - (input_raw + output_tokens)) > abs(total_raw - (input_raw - cache_read + output_tokens)):
            fresh_input = max(0, input_raw - cache_read) + cache_write
            prompt_total = input_raw + cache_write
        else:
            fresh_input = input_raw + cache_write
            prompt_total = input_raw + cache_read + cache_write
    else:
        fresh_input = input_raw + cache_write
        prompt_total = input_raw + cache_read + cache_write

    # output_tokens 已含 thinking_tokens（若某模型分离上报，output < thinking 时再兜底）
    if output_tokens >= thinking_tokens:
        text_output = output_tokens - thinking_tokens
        total_output = output_tokens
    else:
        text_output = output_tokens
        total_output = output_tokens + thinking_tokens

    # 本轮/累计非缓存计费净耗（新增未命中输入 + 总输出含思考）
    billable_new = fresh_input + total_output
    # 总吞吐（含缓存读取）
    context_total = prompt_total + total_output

    if prompt_total > 0 and cache_read > 0:
        cache_hit_rate = round(min(100.0, (cache_read / prompt_total) * 100.0), 1)
    else:
        cache_hit_rate = 0.0

    return {
        "input_tokens": input_raw,
        "prompt_total_tokens": prompt_total,
        "fresh_input_tokens": fresh_input,
        "cache_read_tokens": cache_read,
        "cache_creation_tokens": cache_write,
        "output_tokens": total_output,
        "text_output_tokens": text_output,
        "thinking_tokens": thinking_tokens,
        "total_tokens": context_total,
        "billable_new_tokens": billable_new,
        "cache_hit_rate": cache_hit_rate,
    }


def normalize_usage_metrics(
    raw_usage: dict | None,
    prev_raw_usage: dict | None = None,
    *,
    is_new_conversation: bool = False,
) -> dict:
    """解析单轮 RP 的真实增量 Token 与缓存命中率。

    当同一 `conversation_id` 存在上一轮的 `prev_raw_usage` 且当前累计值单调不减时，
    精准相减得出**本轮单次消耗与本轮真实缓存命中率**；同时附上 `cumulative` 整场累计视图。
    """
    cur_raw = _extract_raw_usage(raw_usage)
    cum_view = _calc_single_usage_view(cur_raw)

    can_diff = False
    if prev_raw_usage and isinstance(prev_raw_usage, dict):
        prev_raw = _extract_raw_usage(prev_raw_usage)
        # 同一会话下，只要任意主要字段增长且核心累计字段未回退，即可精准做差
        if (
            cur_raw["input_tokens"] >= prev_raw["input_tokens"]
            and cur_raw["cache_read_tokens"] >= prev_raw["cache_read_tokens"]
            and cur_raw["output_tokens"] >= prev_raw["output_tokens"]
            and (
                cur_raw["input_tokens"] > prev_raw["input_tokens"]
                or cur_raw["cache_read_tokens"] > prev_raw["cache_read_tokens"]
                or cur_raw["output_tokens"] > prev_raw["output_tokens"]
            )
        ):
            can_diff = True
            diff_raw = {
                "input_tokens": max(0, cur_raw["input_tokens"] - prev_raw["input_tokens"]),
                "cache_read_tokens": max(0, cur_raw["cache_read_tokens"] - prev_raw["cache_read_tokens"]),
                "cache_creation_tokens": max(0, cur_raw["cache_creation_tokens"] - prev_raw["cache_creation_tokens"]),
                "output_tokens": max(0, cur_raw["output_tokens"] - prev_raw["output_tokens"]),
                "thinking_tokens": max(0, cur_raw["thinking_tokens"] - prev_raw["thinking_tokens"]),
                "total_tokens": max(0, cur_raw["total_tokens"] - prev_raw["total_tokens"]),
            }
            turn_view = _calc_single_usage_view(diff_raw)
        else:
            turn_view = dict(cum_view)
    else:
        turn_view = dict(cum_view)

    # is_turn_delta=True 表示确实是精确的单轮消耗（由差值算出，或是全新会话的第 1 轮）
    is_turn_delta = bool(can_diff or is_new_conversation)
    return {
        **turn_view,
        "is_turn_delta": is_turn_delta,
        "raw_cumulative": cur_raw,
        "cumulative": {
            "prompt_total_tokens": cum_view["prompt_total_tokens"],
            "fresh_input_tokens": cum_view["fresh_input_tokens"],
            "cache_read_tokens": cum_view["cache_read_tokens"],
            "output_tokens": cum_view["output_tokens"],
            "thinking_tokens": cum_view["thinking_tokens"],
            "billable_new_tokens": cum_view["billable_new_tokens"],
            "cache_hit_rate": cum_view["cache_hit_rate"],
        },
    }


def find_prev_raw_usage(
    *,
    session_messages: list[dict] | None = None,
    conversation_id: str | None = None,
    session_id: str | None = None,
) -> dict | None:
    """查找同一会话/对话上一轮保存的 `raw_cumulative` 原始累计用量，用于精准做差。"""
    if session_messages:
        for m in reversed(session_messages):
            if m.get("role") != "assistant":
                continue
            u = m.get("usage")
            if isinstance(u, dict):
                rc = u.get("raw_cumulative")
                if isinstance(rc, dict) and (rc.get("input_tokens") or rc.get("cache_read_tokens") or rc.get("output_tokens")):
                    return rc
                # 兼容旧格式（老记录的 usage 顶层就是累计值）
                if u.get("is_turn_delta") is None and (u.get("input_tokens") or u.get("cache_read_tokens")):
                    return _extract_raw_usage(u)

    log_data = load_quota_log()
    for e in log_data.get("entries") or []:
        if conversation_id and e.get("conversation_id") and e.get("conversation_id") != conversation_id:
            continue
        if session_id and e.get("session_id") != session_id:
            continue
        u = e.get("usage")
        if isinstance(u, dict):
            rc = u.get("raw_cumulative")
            if isinstance(rc, dict) and (rc.get("input_tokens") or rc.get("cache_read_tokens") or rc.get("output_tokens")):
                return rc
            if u.get("is_turn_delta") is None and (u.get("input_tokens") or u.get("cache_read_tokens")):
                return _extract_raw_usage(u)
    return None


def compute_quota_delta(
    before_snap: dict | None,
    after_snap: dict | None,
    model_id: str | None = "",
) -> dict | None:
    """根据前后两次高精度 `agy usage --json` 快照，计算本轮 RP 精确消耗的反重力额度百分比。"""
    if not before_snap or not after_snap:
        return None
    b_map = before_snap.get("buckets") or {}
    a_map = after_snap.get("buckets") or {}
    if not b_map or not a_map:
        return None

    def _bucket_delta(bid: str) -> dict | None:
        b0 = b_map.get(bid)
        b1 = a_map.get(bid)
        if not b0 or not b1:
            return None
        f0 = float(b0.get("remaining_fraction", 0.0))
        f1 = float(b1.get("remaining_fraction", 0.0))
        refreshed = f1 > f0 + 1e-6
        used_frac = 0.0 if refreshed else max(0.0, f0 - f1)
        return {
            "bucket_id": bid,
            "before_pct": round(f0 * 100.0, 4),
            "after_pct": round(f1 * 100.0, 4),
            "used_pct": round(used_frac * 100.0, 4),
            "refreshed": refreshed,
            "reset_time": b1.get("reset_time", ""),
            "reset_local": b1.get("reset_local", ""),
            "reset_in": b1.get("reset_in", ""),
        }

    inferred_group = infer_quota_group_key(model_id)
    gem_5h = _bucket_delta("gemini-5h")
    gem_wk = _bucket_delta("gemini-weekly")
    tp_5h = _bucket_delta("3p-5h")
    tp_wk = _bucket_delta("3p-weekly")

    gem_used = (gem_5h["used_pct"] if gem_5h else 0.0) + (gem_wk["used_pct"] if gem_wk else 0.0)
    tp_used = (tp_5h["used_pct"] if tp_5h else 0.0) + (tp_wk["used_pct"] if tp_wk else 0.0)

    if tp_used > 0 and gem_used == 0:
        active_group = "3p"
    elif gem_used > 0 and tp_used == 0:
        active_group = "gemini"
    else:
        active_group = inferred_group

    primary_5h = tp_5h if active_group == "3p" else gem_5h
    primary_wk = tp_wk if active_group == "3p" else gem_wk

    return {
        "group_key": active_group,
        "group_name": _group_display_name(active_group),
        "five_hour": primary_5h,
        "weekly": primary_wk,
        "used_5h_pct": primary_5h["used_pct"] if primary_5h else 0.0,
        "used_weekly_pct": primary_wk["used_pct"] if primary_wk else 0.0,
        "remaining_5h_pct": primary_5h["after_pct"] if primary_5h else None,
        "remaining_weekly_pct": primary_wk["after_pct"] if primary_wk else None,
        "captured_at": after_snap.get("captured_at") or int(time.time()),
    }


def load_quota_log() -> dict:
    """加载持久化 RP 用量监控日志。"""
    if QUOTA_LOG_FILE.is_file():
        try:
            raw = json.loads(QUOTA_LOG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                entries = raw.get("entries")
                if not isinstance(entries, list):
                    entries = []
                return {
                    "entries": entries[:MAX_LOG_ENTRIES],
                    "last_snapshot": raw.get("last_snapshot"),
                }
        except Exception:
            pass
    return {"entries": [], "last_snapshot": None}


def save_quota_log(data: dict) -> None:
    tmp = QUOTA_LOG_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, QUOTA_LOG_FILE)


def record_quota_turn(
    *,
    session_id: str,
    conversation_id: str | None = None,
    message_id: str,
    model_id: str,
    effort: str,
    duration_sec: float | None,
    prompt_preview: str,
    reply_preview: str,
    usage_metrics: dict,
    quota_delta: dict | None,
    after_snapshot: dict | None,
) -> dict:
    """记录一轮 RP 的 Token、缓存命中率与反重力额度消耗。"""
    entry = {
        "id": f"q_{uuid.uuid4().hex[:10]}",
        "ts": int(time.time()),
        "session_id": session_id,
        "conversation_id": conversation_id or "",
        "message_id": message_id,
        "model": model_id or "default",
        "effort": effort or "",
        "duration": round(float(duration_sec), 1) if isinstance(duration_sec, (int, float)) else None,
        "prompt_preview": (prompt_preview or "").replace("\n", " ").strip()[:48],
        "reply_preview": (reply_preview or "").replace("\n", " ").strip()[:60],
        "usage": usage_metrics,
        "quota": quota_delta,
    }
    log_data = load_quota_log()
    entries = log_data.get("entries") or []
    entries.insert(0, entry)
    log_data["entries"] = entries[:MAX_LOG_ENTRIES]
    if after_snapshot:
        log_data["last_snapshot"] = after_snapshot
    save_quota_log(log_data)
    return entry


def clear_quota_log() -> None:
    log_data = load_quota_log()
    log_data["entries"] = []
    save_quota_log(log_data)


def summarize_quota_stats(
    entries: list[dict],
    snapshot: dict | None,
    session_id: str | None = None,
    selected_model: str = "",
) -> dict:
    """聚合当前会话与历史 RP 的单轮增量 Token、缓存命中率、额度消耗及续航估算。"""

    def _agg(items: list[dict]) -> dict:
        turns = len(items)
        # 仅用精确单轮增量记录算均轮 Token 与平均命中率（避免老会话首条累计基线拉偏均值）
        delta_items = [it for it in items if (it.get("usage") or {}).get("is_turn_delta", True)]
        tok_source = delta_items if delta_items else items

        total_tok = 0
        billable_new = 0
        prompt_total = 0
        cache_read = 0
        output_tok = 0
        thinking_tok = 0
        for it in tok_source:
            u = it.get("usage") or {}
            total_tok += _safe_int(u.get("total_tokens"))
            billable_new += _safe_int(u.get("billable_new_tokens"))
            prompt_total += _safe_int(u.get("prompt_total_tokens"))
            cache_read += _safe_int(u.get("cache_read_tokens"))
            output_tok += _safe_int(u.get("output_tokens"))
            thinking_tok += _safe_int(u.get("thinking_tokens"))

        used_5h = 0.0
        used_wk = 0.0
        quota_measured_turns = 0
        for it in items:
            q = it.get("quota")
            if isinstance(q, dict):
                quota_measured_turns += 1
                used_5h += float(q.get("used_5h_pct") or 0.0)
                used_wk += float(q.get("used_weekly_pct") or 0.0)

        tok_n = len(tok_source)
        avg_hit = round((cache_read / prompt_total) * 100.0, 1) if prompt_total > 0 else 0.0
        avg_total_tok = int(round(total_tok / tok_n)) if tok_n > 0 else 0
        avg_new_tok = int(round(billable_new / tok_n)) if tok_n > 0 else 0
        avg_wk_pct = round(used_wk / quota_measured_turns, 4) if quota_measured_turns > 0 else 0.0
        avg_5h_pct = round(used_5h / quota_measured_turns, 4) if quota_measured_turns > 0 else 0.0
        return {
            "turns": turns,
            "delta_turns": len(delta_items),
            "total_tokens": total_tok,
            "billable_new_tokens": billable_new,
            "prompt_total_tokens": prompt_total,
            "cache_read_tokens": cache_read,
            "output_tokens": output_tok,
            "thinking_tokens": thinking_tok,
            "avg_cache_hit_rate": avg_hit,
            "avg_total_tokens": avg_total_tok,
            "avg_new_tokens": avg_new_tok,
            "used_5h_pct": round(used_5h, 4),
            "used_weekly_pct": round(used_wk, 4),
            "avg_5h_pct": avg_5h_pct,
            "avg_weekly_pct": avg_wk_pct,
            "quota_measured_turns": quota_measured_turns,
        }

    all_agg = _agg(entries)
    sess_entries = [e for e in entries if session_id and e.get("session_id") == session_id]
    sess_agg = _agg(sess_entries)

    active_group = infer_quota_group_key(selected_model)
    est_turns_left = None
    group_entries = [
        e
        for e in entries
        if isinstance(e.get("quota"), dict)
        and e["quota"].get("group_key") == active_group
        and float(e["quota"].get("used_weekly_pct") or 0.0) > 0
    ]
    if snapshot and group_entries:
        wk_bid = "3p-weekly" if active_group == "3p" else "gemini-weekly"
        wk_bucket = (snapshot.get("buckets") or {}).get(wk_bid)
        if wk_bucket:
            rem_wk = float(wk_bucket.get("remaining_pct") or 0.0)
            recent = group_entries[:20]
            avg_wk = sum(float(e["quota"].get("used_weekly_pct") or 0.0) for e in recent) / len(recent)
            if avg_wk > 1e-6:
                est_turns_left = int(rem_wk / avg_wk)

    return {
        "snapshot": snapshot,
        "active_group": active_group,
        "active_group_name": _group_display_name(active_group),
        "session_stats": sess_agg,
        "all_stats": all_agg,
        "est_weekly_turns_left": est_turns_left,
        "latest_turn": entries[0] if entries else None,
        "entries": entries[:50],
    }
