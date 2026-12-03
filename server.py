"""Antigravity RP Studio — 通用沉浸式角色扮演前端与缓存/额度/压缩/OOC 插件套件。"""
import argparse
import asyncio
import base64
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from aiohttp import web, WSMsgType
try:
    from winpty import PtyProcess
except ImportError:
    PtyProcess = None
import cache_shield
import card_workspace
import context_compactor
import quota_monitor

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
INDEX_HTML_PATH = BASE_DIR / "index.html"
RP_HTML_PATH = BASE_DIR / "rp.html"
WALLPAPERS_DIR = BASE_DIR / "wallpapers"
WALLPAPERS_META = WALLPAPERS_DIR / "index.json"
RP_SESSIONS_FILE = BASE_DIR / "rp_sessions.json"
OOC_CHAT_FILE = BASE_DIR / "rp_ooc_chat.json"

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}
VALID_FIT_MODES = {"ambient", "cover", "contain", "fill"}
DEFAULT_AMBIENT_POS_Y = 50
DEFAULT_AMBIENT_BLUR = 28
DEFAULT_AMBIENT_FEATHER = 8
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
MAX_NAME_LEN = 60


def default_meta() -> dict:
    """返回默认壁纸库元数据。"""
    return {
        "active_id": None,
        "dim": 0.58,
        "fit_mode": "ambient",
        "ambient_pos_y": DEFAULT_AMBIENT_POS_Y,
        "ambient_blur": DEFAULT_AMBIENT_BLUR,
        "ambient_feather": DEFAULT_AMBIENT_FEATHER,
        "items": [],
    }


def save_wallpaper_meta(meta: dict) -> None:
    """原子写入壁纸库元数据文件，避免中途写入损坏。"""
    WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = WALLPAPERS_META.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, WALLPAPERS_META)


def _clamp_dim(value) -> float:
    try:
        dim = float(value)
    except (TypeError, ValueError):
        return 0.58
    return round(max(0.0, min(0.90, dim)), 2)


def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        val = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, val))


def load_wallpaper_meta() -> dict:
    """读取壁纸库元数据并与磁盘目录内容自动同步。"""
    WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
    changed = False

    if WALLPAPERS_META.is_file():
        try:
            raw = json.loads(WALLPAPERS_META.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raw = default_meta()
                changed = True
        except Exception:
            raw = default_meta()
            changed = True
    else:
        raw = default_meta()
        changed = True

    meta = {
        "active_id": raw.get("active_id") if isinstance(raw.get("active_id"), str) else None,
        "dim": _clamp_dim(raw.get("dim", 0.58)),
        "fit_mode": raw.get("fit_mode") if raw.get("fit_mode") in VALID_FIT_MODES else "ambient",
        "ambient_pos_y": _clamp_int(raw.get("ambient_pos_y", DEFAULT_AMBIENT_POS_Y), 0, 100, DEFAULT_AMBIENT_POS_Y),
        "ambient_blur": _clamp_int(raw.get("ambient_blur", DEFAULT_AMBIENT_BLUR), 0, 80, DEFAULT_AMBIENT_BLUR),
        "ambient_feather": _clamp_int(raw.get("ambient_feather", DEFAULT_AMBIENT_FEATHER), 0, 30, DEFAULT_AMBIENT_FEATHER),
        "items": [],
    }
    if (
        raw.get("dim") != meta["dim"]
        or raw.get("fit_mode") != meta["fit_mode"]
        or raw.get("ambient_pos_y") != meta["ambient_pos_y"]
        or raw.get("ambient_blur") != meta["ambient_blur"]
        or raw.get("ambient_feather") != meta["ambient_feather"]
    ):
        changed = True

    raw_items = raw.get("items") if isinstance(raw.get("items"), list) else []
    seen_files = set()
    seen_ids = set()

    for entry in raw_items:
        if not isinstance(entry, dict):
            changed = True
            continue
        item_id = entry.get("id")
        filename = entry.get("filename")
        name = entry.get("name")
        if (
            not isinstance(item_id, str)
            or not item_id
            or not isinstance(filename, str)
            or not filename
            or Path(filename).name != filename
        ):
            changed = True
            continue
        file_path = WALLPAPERS_DIR / filename
        if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_EXTS:
            changed = True
            continue
        if filename in seen_files or item_id in seen_ids:
            changed = True
            continue

        seen_files.add(filename)
        seen_ids.add(item_id)
        clean_name = (str(name).strip() if name else "") or file_path.stem or "未命名壁纸"
        clean_name = clean_name[:MAX_NAME_LEN]
        meta["items"].append(
            {
                "id": item_id,
                "name": clean_name,
                "filename": filename,
                "created_at": entry.get("created_at") or int(file_path.stat().st_mtime),
            }
        )

    # 扫描目录中未登记的图片文件（支持用户在电脑文件夹里直接拖入图片）
    for file_path in sorted(WALLPAPERS_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not file_path.is_file():
            continue
        if file_path.suffix.lower() not in ALLOWED_EXTS:
            continue
        if file_path.name in seen_files:
            continue
        new_id = f"wp_{uuid.uuid4().hex[:12]}"
        while new_id in seen_ids:
            new_id = f"wp_{uuid.uuid4().hex[:12]}"
        seen_ids.add(new_id)
        seen_files.add(file_path.name)
        meta["items"].append(
            {
                "id": new_id,
                "name": (file_path.stem.strip() or "未命名壁纸")[:MAX_NAME_LEN],
                "filename": file_path.name,
                "created_at": int(file_path.stat().st_mtime),
            }
        )
        changed = True

    if meta["active_id"] and meta["active_id"] not in seen_ids:
        meta["active_id"] = None
        changed = True

    if changed:
        save_wallpaper_meta(meta)

    return meta


def format_meta_response(meta: dict) -> dict:
    """构造返回给前端的壁纸库状态数据（附加访问 URL）。"""
    return {
        "active_id": meta["active_id"],
        "dim": meta["dim"],
        "fit_mode": meta["fit_mode"],
        "ambient_pos_y": meta["ambient_pos_y"],
        "ambient_blur": meta["ambient_blur"],
        "ambient_feather": meta["ambient_feather"],
        "items": [
            {
                **item,
                "url": f"/wallpapers/{item['filename']}",
            }
            for item in meta["items"]
        ],
    }


def check_auth(request: web.Request, expected_b64: str) -> bool:
    if not expected_b64:
        return True
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Basic "):
        return False
    return auth[6:].strip() == expected_b64


def unauthorized_response() -> web.Response:
    return web.Response(
        status=401,
        headers={"WWW-Authenticate": 'Basic realm="Antigravity Mobile"'},
        text="Unauthorized",
    )


async def handle_rp_index(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    target = RP_HTML_PATH if RP_HTML_PATH.is_file() else INDEX_HTML_PATH
    if not target.is_file():
        return web.Response(status=500, text="frontend html not found")
    return web.Response(
        text=target.read_text(encoding="utf-8"),
        content_type="text/html",
        charset="utf-8",
    )


async def handle_index(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    if not INDEX_HTML_PATH.is_file():
        return web.Response(status=500, text="index.html not found")
    return web.Response(
        text=INDEX_HTML_PATH.read_text(encoding="utf-8"),
        content_type="text/html",
        charset="utf-8",
    )


async def handle_list_wallpapers(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    meta = load_wallpaper_meta()
    return web.json_response(format_meta_response(meta))


async def handle_upload_wallpaper(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    try:
        reader = await request.multipart()
    except Exception:
        return web.json_response({"error": "需要 multipart/form-data 上传格式"}, status=400)

    file_bytes = None
    orig_filename = ""
    content_type = ""
    custom_name = ""
    activate_flag = True

    while True:
        part = await reader.next()
        if part is None:
            break
        field_name = part.name
        if field_name == "file":
            orig_filename = part.filename or ""
            content_type = (part.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            chunks = []
            total = 0
            while True:
                chunk = await part.read_chunk(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    return web.json_response({"error": "图片体积不能超过 30 MB"}, status=413)
                chunks.append(chunk)
            file_bytes = b"".join(chunks)
        elif field_name == "name":
            custom_name = (await part.text()).strip()
        elif field_name == "activate":
            val = (await part.text()).strip().lower()
            activate_flag = val not in {"0", "false", "no"}

    if not file_bytes:
        return web.json_response({"error": "未上传有效图片内容"}, status=400)

    ext = Path(orig_filename).suffix.lower() if orig_filename else ""
    if ext not in ALLOWED_EXTS:
        ext = CONTENT_TYPE_EXT.get(content_type, "")
    if ext not in ALLOWED_EXTS:
        return web.json_response({"error": "不支持的图片格式，请上传 JPG/PNG/WEBP/GIF/BMP"}, status=400)

    meta = load_wallpaper_meta()
    existing_ids = {item["id"] for item in meta["items"]}
    item_id = f"wp_{uuid.uuid4().hex[:12]}"
    while item_id in existing_ids:
        item_id = f"wp_{uuid.uuid4().hex[:12]}"

    filename = f"{item_id}{ext}"
    target_path = WALLPAPERS_DIR / filename
    target_path.write_bytes(file_bytes)

    orig_stem = Path(orig_filename).stem.strip() if orig_filename else ""
    display_name = (custom_name or orig_stem or "未命名壁纸")[:MAX_NAME_LEN]
    new_item = {
        "id": item_id,
        "name": display_name,
        "filename": filename,
        "created_at": int(time.time()),
    }
    meta["items"].insert(0, new_item)
    if activate_flag:
        meta["active_id"] = item_id
    save_wallpaper_meta(meta)

    return web.json_response(
        {
            "item": {**new_item, "url": f"/wallpapers/{filename}"},
            "state": format_meta_response(meta),
        }
    )


async def handle_rename_wallpaper(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    item_id = request.match_info.get("id", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)

    if not isinstance(body, dict) or "name" not in body:
        return web.json_response({"error": "缺少 name 字段"}, status=400)

    new_name = str(body.get("name", "")).strip()
    if not new_name:
        return web.json_response({"error": "壁纸名称不能为空"}, status=400)
    if len(new_name) > MAX_NAME_LEN:
        return web.json_response({"error": f"壁纸名称不能超过 {MAX_NAME_LEN} 个字符"}, status=400)

    meta = load_wallpaper_meta()
    target = next((item for item in meta["items"] if item["id"] == item_id), None)
    if target is None:
        return web.json_response({"error": "壁纸不存在"}, status=404)

    target["name"] = new_name
    save_wallpaper_meta(meta)
    return web.json_response(format_meta_response(meta))


async def handle_delete_wallpaper(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    item_id = request.match_info.get("id", "")
    meta = load_wallpaper_meta()
    target = next((item for item in meta["items"] if item["id"] == item_id), None)
    if target is None:
        return web.json_response({"error": "壁纸不存在"}, status=404)

    file_path = WALLPAPERS_DIR / target["filename"]
    try:
        if file_path.is_file():
            file_path.unlink()
    except OSError:
        pass

    meta["items"] = [item for item in meta["items"] if item["id"] != item_id]
    if meta["active_id"] == item_id:
        meta["active_id"] = None
    save_wallpaper_meta(meta)
    return web.json_response(format_meta_response(meta))


async def handle_update_wallpaper_settings(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)

    if not isinstance(body, dict):
        return web.json_response({"error": "请求体必须为 JSON 对象"}, status=400)

    meta = load_wallpaper_meta()
    valid_ids = {item["id"] for item in meta["items"]}

    if "active_id" in body:
        active_id = body["active_id"]
        if active_id is None or active_id == "":
            meta["active_id"] = None
        elif isinstance(active_id, str) and active_id in valid_ids:
            meta["active_id"] = active_id
        else:
            return web.json_response({"error": "指定的壁纸 ID 不存在"}, status=400)

    if "dim" in body:
        try:
            dim_val = float(body["dim"])
        except (TypeError, ValueError):
            return web.json_response({"error": "dim 参数无效"}, status=400)
        meta["dim"] = round(max(0.0, min(0.90, dim_val)), 2)

    if "fit_mode" in body:
        fit_mode = body["fit_mode"]
        if fit_mode not in VALID_FIT_MODES:
            return web.json_response({"error": "fit_mode 仅支持 ambient / cover / contain / fill"}, status=400)
        meta["fit_mode"] = fit_mode

    if "ambient_pos_y" in body:
        try:
            pos_y = int(round(float(body["ambient_pos_y"])))
        except (TypeError, ValueError):
            return web.json_response({"error": "ambient_pos_y 参数无效"}, status=400)
        meta["ambient_pos_y"] = max(0, min(100, pos_y))

    if "ambient_blur" in body:
        try:
            blur_val = int(round(float(body["ambient_blur"])))
        except (TypeError, ValueError):
            return web.json_response({"error": "ambient_blur 参数无效"}, status=400)
        meta["ambient_blur"] = max(0, min(80, blur_val))

    if "ambient_feather" in body:
        try:
            feather_val = int(round(float(body["ambient_feather"])))
        except (TypeError, ValueError):
            return web.json_response({"error": "ambient_feather 参数无效"}, status=400)
        meta["ambient_feather"] = max(0, min(30, feather_val))

    save_wallpaper_meta(meta)
    return web.json_response(format_meta_response(meta))


async def handle_get_wallpaper_file(request: web.Request) -> web.StreamResponse:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    filename = request.match_info.get("filename", "")
    if (
        not filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or Path(filename).name != filename
    ):
        return web.Response(status=400, text="Invalid filename")

    WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
    root_resolved = WALLPAPERS_DIR.resolve()
    file_path = (WALLPAPERS_DIR / filename).resolve()
    try:
        file_path.relative_to(root_resolved)
    except ValueError:
        return web.Response(status=400, text="Invalid path")

    if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_EXTS:
        return web.Response(status=404, text="Not found")

    return web.FileResponse(
        file_path,
        headers={"Cache-Control": "private, max-age=86400"},
    )


async def handle_ws(request: web.Request) -> web.WebSocketResponse:
    if not check_auth(request, request.app["auth_b64"]):
        return web.Response(status=401, text="Unauthorized")
    if PtyProcess is None:
        return web.Response(status=501, text="Terminal requires pywinpty on Windows")

    ws = web.WebSocketResponse()
    await ws.prepare(request)

    env = os.environ.copy()
    agy_bin = os.path.join(os.environ.get("LOCALAPPDATA", ""), "agy", "bin")
    if os.path.isdir(agy_bin) and agy_bin not in env.get("PATH", ""):
        env["PATH"] = f"{agy_bin};{env.get('PATH', '')}"

    cwd = request.app["workspace"]
    pty = PtyProcess.spawn("powershell.exe", cwd=cwd, env=env, dimensions=(24, 80))

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    async def read_pty():
        try:
            while not stop_event.is_set() and pty.isalive():
                data = await loop.run_in_executor(None, pty.read, 4096)
                if data:
                    await ws.send_str(data)
                else:
                    await asyncio.sleep(0.02)
        except EOFError:
            pass
        except Exception:
            pass
        finally:
            if not ws.closed:
                await ws.close()

    reader_task = asyncio.create_task(read_pty())

    try:
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    payload = json.loads(msg.data)
                    if payload.get("type") == "input":
                        pty.write(payload.get("data", ""))
                    elif payload.get("type") == "resize":
                        cols = max(10, int(payload.get("cols", 80)))
                        rows = max(5, int(payload.get("rows", 24)))
                        pty.setwinsize(rows, cols)
                except Exception:
                    pass
            elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                break
    finally:
        stop_event.set()
        if pty.isalive():
            pty.terminate(force=True)
        reader_task.cancel()

    return ws


# ==============================================================================
# RP 沉浸式手机前端：会话管理、agy stream-json 流式桥接与工作区档案接口
# ==============================================================================

_MODELS_CACHE = {"ts": 0.0, "models": []}


def find_agy_executable() -> str | None:
    """跨平台定位本机 agy 可执行文件。"""
    found = shutil.which("agy")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
        Path.home() / ".local" / "bin" / "agy",
        Path("/usr/local/bin/agy"),
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _new_session_dict(title: str = "新对话") -> dict:
    now = int(time.time())
    return {
        "id": f"sess_{uuid.uuid4().hex[:10]}",
        "title": title[:60],
        "conversation_id": None,
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }


VALID_EFFORTS = {"", "low", "medium", "high", "xhigh", "max"}
DEFAULT_CHARACTER_NAME = "角色"
DEFAULT_USER_NAME = "玩家"


def load_rp_store() -> dict:
    """加载 RP 会话存储；不存在时创建默认空会话。"""
    raw = None
    if RP_SESSIONS_FILE.is_file():
        try:
            raw = json.loads(RP_SESSIONS_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = None

    if not isinstance(raw, dict):
        raw = {}

    sessions = raw.get("sessions")
    if not isinstance(sessions, list):
        sessions = []
    valid_sessions = [s for s in sessions if isinstance(s, dict) and isinstance(s.get("id"), str)]

    if not valid_sessions:
        first = _new_session_dict("新角色扮演会话")
        valid_sessions = [first]

    active_id = raw.get("active_session_id")
    if not any(s["id"] == active_id for s in valid_sessions):
        active_id = valid_sessions[0]["id"]

    effort_val = raw.get("selected_effort") if isinstance(raw.get("selected_effort"), str) else ""
    if effort_val not in VALID_EFFORTS:
        effort_val = ""

    char_name = str(raw.get("character_name") or "").strip()[:30] or DEFAULT_CHARACTER_NAME
    user_name = str(raw.get("user_name") or "").strip()[:30] or DEFAULT_USER_NAME

    return {
        "active_session_id": active_id,
        "selected_model": raw.get("selected_model") if isinstance(raw.get("selected_model"), str) else "",
        "selected_effort": effort_val,
        "character_name": char_name,
        "user_name": user_name,
        "sessions": valid_sessions,
    }


def save_rp_store(store: dict) -> None:
    """原子保存 RP 会话存储。"""
    tmp = RP_SESSIONS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, RP_SESSIONS_FILE)


def _summarize_status_md(workspace: str) -> dict:
    """从工作区的 状态.md 提取简短时间/地点摘要，供顶部栏展示。"""
    info = {"time": "", "location": "", "raw": ""}
    status_file = Path(workspace) / "状态.md"
    if not status_file.is_file():
        return info
    try:
        text = status_file.read_text(encoding="utf-8")
        info["raw"] = text
        for line in text.splitlines():
            clean = line.strip()
            if "时间" in clean and "：" in clean and not info["time"]:
                info["time"] = clean.split("：", 1)[1].strip()
            elif "地点" in clean and "：" in clean and not info["location"]:
                info["location"] = clean.split("：", 1)[1].strip()
    except Exception:
        pass
    return info


def _session_summary(sess: dict) -> dict:
    msgs = sess.get("messages") or []
    last_preview = ""
    if msgs:
        last_preview = str(msgs[-1].get("content") or "").replace("\n", " ").strip()[:60]
    return {
        "id": sess["id"],
        "title": sess.get("title") or "未命名对话",
        "conversation_id": sess.get("conversation_id"),
        "created_at": sess.get("created_at", 0),
        "updated_at": sess.get("updated_at", 0),
        "message_count": len(msgs),
        "last_preview": last_preview,
    }


def _describe_step_status(step_type: str) -> str:
    st = (step_type or "").lower()
    if not st or st in {"user_input", "system_message", "agent_response", "finish"}:
        return ""
    if any(k in st for k in ("view", "read", "list", "find", "grep", "search")):
        return "正在翻阅记忆与档案…"
    if any(k in st for k in ("write", "replace", "edit", "sed")):
        return "正在更新状态与记忆档案…"
    if "think" in st or "reason" in st:
        return "思忖片刻…"
    if "command" in st or "tool" in st:
        return "正在整理线索…"
    return ""


async def _sse_send(resp: web.StreamResponse, event: str, data: dict) -> None:
    payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    await resp.write(payload.encode("utf-8"))


async def handle_rp_bootstrap(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    store = load_rp_store()
    save_rp_store(store)
    active = next((s for s in store["sessions"] if s["id"] == store["active_session_id"]), store["sessions"][0])
    workspace = request.app["workspace"]
    ws_info = card_workspace.inspect_workspace(workspace)
    return web.json_response(
        {
            "workspace": workspace,
            "workspace_info": ws_info,
            "workspaces_root": str(card_workspace.DEFAULT_WORKSPACES_ROOT.resolve()),
            "agy_available": bool(find_agy_executable()),
            "terminal_available": bool(PtyProcess is not None),
            "active_session_id": active["id"],
            "selected_model": store.get("selected_model", ""),
            "selected_effort": store.get("selected_effort", ""),
            "character_name": store.get("character_name", DEFAULT_CHARACTER_NAME),
            "user_name": store.get("user_name", DEFAULT_USER_NAME),
            "active_session": active,
            "sessions": [_session_summary(s) for s in store["sessions"]],
            "status_info": _summarize_status_md(workspace),
        }
    )


async def handle_rp_update_settings(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "请求体必须为 JSON 对象"}, status=400)

    store = load_rp_store()
    if "selected_model" in body:
        store["selected_model"] = str(body.get("selected_model") or "").strip()[:120]
    if "selected_effort" in body:
        eff = str(body.get("selected_effort") or "").strip().lower()
        if eff not in VALID_EFFORTS:
            return web.json_response({"error": "selected_effort 无效"}, status=400)
        store["selected_effort"] = eff
    if "character_name" in body:
        cn = str(body.get("character_name") or "").strip()[:30]
        if cn:
            store["character_name"] = cn
    if "user_name" in body:
        un = str(body.get("user_name") or "").strip()[:30]
        if un:
            store["user_name"] = un
    save_rp_store(store)
    return web.json_response(
        {
            "selected_model": store["selected_model"],
            "selected_effort": store["selected_effort"],
            "character_name": store["character_name"],
            "user_name": store["user_name"],
        }
    )


async def handle_rp_models(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    force = request.query.get("refresh") == "1"
    now = time.time()
    if not force and _MODELS_CACHE["models"] and (now - _MODELS_CACHE["ts"] < 600):
        return web.json_response({"models": _MODELS_CACHE["models"]})

    agy_exe = find_agy_executable()
    if not agy_exe:
        return web.json_response({"models": [], "error": "未找到 agy.exe"})

    try:
        proc = await asyncio.create_subprocess_exec(
            agy_exe,
            "models",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
        models = []
        for line in stdout.decode("utf-8", errors="replace").splitlines():
            if "\t" in line:
                mid, mname = line.split("\t", 1)
                mid = mid.strip()
                mname = mname.strip()
                if mid:
                    models.append({"id": mid, "name": mname or mid})
        if models:
            _MODELS_CACHE["models"] = models
            _MODELS_CACHE["ts"] = now
        return web.json_response({"models": models})
    except Exception as exc:
        return web.json_response({"models": _MODELS_CACHE["models"], "error": str(exc)})


async def handle_rp_create_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        body = {}
    title = str(body.get("title") or "").strip() if isinstance(body, dict) else ""
    if not title:
        title = f"新会话 · {time.strftime('%m-%d %H:%M')}"

    store = load_rp_store()
    sess = _new_session_dict(title)
    store["sessions"].insert(0, sess)
    store["active_session_id"] = sess["id"]
    save_rp_store(store)
    return web.json_response(
        {
            "active_session_id": sess["id"],
            "active_session": sess,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_activate_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    store = load_rp_store()
    target = next((s for s in store["sessions"] if s["id"] == sid), None)
    if target is None:
        return web.json_response({"error": "会话不存在"}, status=404)
    store["active_session_id"] = sid
    save_rp_store(store)
    return web.json_response(
        {
            "active_session_id": sid,
            "active_session": target,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_delete_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    store = load_rp_store()
    store["sessions"] = [s for s in store["sessions"] if s["id"] != sid]
    if not store["sessions"]:
        store["sessions"] = [_new_session_dict("新角色扮演会话")]
    if not any(s["id"] == store["active_session_id"] for s in store["sessions"]):
        store["active_session_id"] = store["sessions"][0]["id"]
    save_rp_store(store)
    active = next(s for s in store["sessions"] if s["id"] == store["active_session_id"])
    return web.json_response(
        {
            "active_session_id": active["id"],
            "active_session": active,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_delete_message(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    mid = request.match_info.get("mid", "")
    store = load_rp_store()
    target = next((s for s in store["sessions"] if s["id"] == sid), None)
    if target is None:
        return web.json_response({"error": "会话不存在"}, status=404)
    target["messages"] = [m for m in target.get("messages", []) if m.get("id") != mid]
    target["updated_at"] = int(time.time())
    save_rp_store(store)
    return web.json_response({"active_session": target})


async def handle_rp_stop(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        body = {}
    sid = body.get("session_id") if isinstance(body, dict) else None
    procs: dict = request.app["active_rp_procs"]
    stopped = False
    if sid and sid in procs:
        proc = procs.get(sid)
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                stopped = True
            except Exception:
                pass
    elif not sid:
        for proc in list(procs.values()):
            if proc and proc.returncode is None:
                try:
                    proc.terminate()
                    stopped = True
                except Exception:
                    pass
    return web.json_response({"stopped": stopped})


async def handle_rp_chat_stream(request: web.Request) -> web.StreamResponse:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)

    if not isinstance(body, dict):
        return web.json_response({"error": "请求体格式错误"}, status=400)

    message = str(body.get("message") or "").strip()
    if not message:
        return web.json_response({"error": "消息不能为空"}, status=400)

    agy_exe = find_agy_executable()
    if not agy_exe:
        return web.json_response({"error": "未在本机找到 agy.exe，请检查 Antigravity CLI 安装"}, status=500)

    store = load_rp_store()
    sid = body.get("session_id") or store["active_session_id"]
    sess = next((s for s in store["sessions"] if s["id"] == sid), None)
    if sess is None:
        return web.json_response({"error": "会话不存在"}, status=404)

    procs: dict = request.app["active_rp_procs"]
    existing_proc = procs.get(sid)
    if existing_proc and existing_proc.returncode is None:
        return web.json_response({"error": "当前会话仍在回复中，请稍候或先点停止"}, status=409)

    model = str(body.get("model") or "").strip() if "model" in body else store.get("selected_model", "")
    effort = str(body.get("effort") or "").strip().lower() if "effort" in body else store.get("selected_effort", "")
    if effort not in VALID_EFFORTS:
        effort = ""
    skip_user_append = bool(body.get("skip_user_append", False))
    store["selected_model"] = model
    store["selected_effort"] = effort
    store["active_session_id"] = sid

    now = int(time.time())
    user_msg = None
    if not skip_user_append:
        user_msg = {
            "id": f"msg_{uuid.uuid4().hex[:10]}",
            "role": "user",
            "content": message,
            "created_at": now,
        }
        sess.setdefault("messages", []).append(user_msg)
        # 首条非口令消息自动润色会话标题
        if len(sess["messages"]) == 1 and not message.startswith("请先阅读"):
            sess["title"] = message.replace("\n", " ")[:22]
        sess["updated_at"] = now
        save_rp_store(store)

    resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await resp.prepare(request)

    if user_msg:
        await _sse_send(resp, "user_saved", {"message": user_msg})

    # 若当前会话刚执行过「上下文压缩」且已重置 conversation_id，自动把压缩记忆作为轻装续接上下文注入首轮
    effective_prompt = message
    used_compact_ctx = None
    pending_ctx = sess.get("pending_compact_context")
    if isinstance(pending_ctx, dict) and not sess.get("conversation_id"):
        rel_p = str(pending_ctx.get("rel_path") or "").strip()
        fname = str(pending_ctx.get("filename") or "").strip()
        compact_md = ""
        if fname:
            cf = context_compactor.safe_compact_file(request.app["workspace"], fname)
            if cf and cf.is_file():
                try:
                    compact_md = cf.read_text(encoding="utf-8")
                except Exception:
                    compact_md = ""
        if not compact_md and pending_ctx.get("fallback_md"):
            compact_md = str(pending_ctx.get("fallback_md"))
        if compact_md:
            effective_prompt = context_compactor.build_resume_injection_prompt(
                rel_p or f"压缩记忆/{fname}",
                compact_md,
                message,
                user_name=store.get("user_name", DEFAULT_USER_NAME),
                character_name=store.get("character_name", DEFAULT_CHARACTER_NAME),
            )
            used_compact_ctx = rel_p or fname
    elif sess.get("pending_opening_sync") and not sess.get("conversation_id"):
        # 刚导入角色卡/AI建人设且已展示开场白：首轮自动引导模型读取工作区设定并承接开场白
        opening_txt = str(sess.get("opening_message") or "").strip()
        effective_prompt = (
            "【系统初始化】请先阅读当前工作区中的 `交接.md`、`规则.md`、`设定/` 与 `状态.md` 完成角色读档。\n"
            + (f"以下是你刚才已经说过的第一幕开场白：\n<OPENING>\n{opening_txt}\n</OPENING>\n" if opening_txt else "")
            + f"请完全代入角色，直接承接下方「{store.get('user_name', DEFAULT_USER_NAME)}」的回应继续剧情，不要复述读档过程：\n\n{message}"
        )

    # 缓存护盾：日常纯 RP 启用单轮零写工具模式（防止随手改文件导致 2~3 倍上下文重发），
    # 遇到新会话首轮、压缩续接、读档、归档、记住：等指令时自动智能放行文件工具。
    shield_cfg = cache_shield.load_shield_config()
    allow_file_tools = cache_shield.should_allow_file_tools(
        message,
        is_first_turn_or_compact=(not bool(sess.get("conversation_id")) or bool(used_compact_ctx)),
    )
    agy_mode = (
        "plan"
        if (shield_cfg.get("enabled", True) and shield_cfg.get("pure_rp_no_tool", True) and not allow_file_tools)
        else "accept-edits"
    )

    cmd = [
        agy_exe,
        "-p",
        effective_prompt,
        "--output-format",
        "stream-json",
        "--mode",
        agy_mode,
        "--disable-slash-commands",
    ]
    if sess.get("conversation_id"):
        cmd.extend(["--conversation", sess["conversation_id"]])
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])

    env = os.environ.copy()
    env["BILLION_CONTEXT_NO_WIDGET"] = "1"
    agy_bin = os.path.dirname(agy_exe)
    if agy_bin and agy_bin not in env.get("PATH", ""):
        sep = ";" if os.name == "nt" else ":"
        env["PATH"] = f"{agy_bin}{sep}{env.get('PATH', '')}"

    accumulated = []
    conv_id = sess.get("conversation_id")
    was_new_conv = not bool(conv_id)
    prev_raw_usage = quota_monitor.find_prev_raw_usage(
        session_messages=sess.get("messages") or [],
        conversation_id=conv_id,
        session_id=sid,
    )
    duration_sec = None
    total_tokens = None
    raw_usage: dict = {}
    error_text = ""
    aborted = False

    # 实时额度监控插件：发起 RP 前记录当前官方反重力高精度额度基线
    quota_before_snap = None
    try:
        await _sse_send(resp, "status", {"text": "正在记录反重力额度基线…"})
        quota_before_snap = await quota_monitor.fetch_agy_quota_snapshot(
            agy_exe, force=True, timeout=12.0
        )
    except Exception:
        quota_before_snap = None

    turn_t0 = time.perf_counter()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=request.app["workspace"],
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=10 * 1024 * 1024,
        )
        procs[sid] = proc

        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("event")
            if ev.get("conversation_id") and not conv_id:
                conv_id = ev["conversation_id"]
                await _sse_send(resp, "init", {"conversation_id": conv_id})

            if ev_type == "step_update":
                su = ev.get("step_update") or {}
                if su.get("conversation_id") and not conv_id:
                    conv_id = su["conversation_id"]
                    await _sse_send(resp, "init", {"conversation_id": conv_id})

                step_type = su.get("step_type", "")
                state = su.get("state", "")
                if step_type == "agent_response":
                    delta = su.get("text_delta")
                    if isinstance(delta, str) and delta:
                        accumulated.append(delta)
                        await _sse_send(resp, "delta", {"delta": delta})
                elif state in {"ACTIVE", "RUNNING", "PENDING"}:
                    tip = _describe_step_status(step_type)
                    if tip:
                        await _sse_send(resp, "status", {"text": tip})

            elif ev_type == "result":
                res = ev.get("result") or {}
                if res.get("conversation_id") and not conv_id:
                    conv_id = res["conversation_id"]
                duration_sec = res.get("duration_seconds")
                usage = res.get("usage") or {}
                if isinstance(usage, dict):
                    raw_usage = usage
                total_tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
                status = res.get("status", "SUCCESS")
                final_resp = res.get("response") or ""
                if not accumulated and final_resp:
                    accumulated.append(final_resp)
                    await _sse_send(resp, "delta", {"delta": final_resp})
                if status != "SUCCESS" and not accumulated:
                    error_text = res.get("error") or f"生成未成功（状态：{status}）"

        await proc.wait()
        if proc.returncode not in (0, None):
            stderr_bytes = await proc.stderr.read() if proc.stderr else b""
            stderr_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
            if proc.returncode in (-15, 1, 15) and accumulated:
                aborted = True
            elif not error_text and not accumulated:
                error_text = stderr_msg[:400] or f"agy 退出码 {proc.returncode}"
    except (asyncio.CancelledError, ConnectionResetError):
        aborted = True
        proc = procs.get(sid)
        if proc and proc.returncode is None:
            try:
                proc.terminate()
            except Exception:
                pass
        raise
    except Exception as exc:
        error_text = f"调用 agy 异常：{exc}"
    finally:
        if procs.get(sid) is not None and (procs[sid].returncode is not None or aborted):
            procs.pop(sid, None)

    turn_elapsed = round(time.perf_counter() - turn_t0, 1)
    final_text = "".join(accumulated).strip()
    usage_metrics = (
        quota_monitor.normalize_usage_metrics(
            raw_usage,
            prev_raw_usage=prev_raw_usage,
            is_new_conversation=was_new_conv,
        )
        if raw_usage
        else None
    )

    # 回写会话（确保 conversation_id、回复与单轮真实 token 用量持久化）
    store = load_rp_store()
    sess = next((s for s in store["sessions"] if s["id"] == sid), None)
    saved_assistant = None
    if sess is not None:
        if conv_id:
            sess["conversation_id"] = conv_id
        if used_compact_ctx and final_text:
            sess.pop("pending_compact_context", None)
        if sess.get("pending_opening_sync") and final_text:
            sess.pop("pending_opening_sync", None)
        if final_text:
            saved_assistant = {
                "id": f"msg_{uuid.uuid4().hex[:10]}",
                "role": "assistant",
                "content": final_text,
                "created_at": int(time.time()),
                "model": model,
                "effort": effort,
                "duration": turn_elapsed,
                "tokens": usage_metrics["billable_new_tokens"] if usage_metrics else total_tokens,
                "usage": usage_metrics,
                "quota": None,
                "aborted": aborted,
            }
            sess.setdefault("messages", []).append(saved_assistant)
        sess["updated_at"] = int(time.time())
        save_rp_store(store)

    if error_text and not final_text:
        await _sse_send(resp, "error", {"error": error_text})
    else:
        await _sse_send(
            resp,
            "done",
            {
                "conversation_id": conv_id,
                "message": saved_assistant,
                "aborted": aborted,
                "status_info": _summarize_status_md(request.app["workspace"]),
            },
        )

        # 回复已下发后再抓一次官方高精度额度，算出本轮精确扣除百分比并实时推送给插件
        if saved_assistant:
            try:
                quota_after_snap = await quota_monitor.fetch_agy_quota_snapshot(
                    agy_exe, force=True, timeout=12.0
                )
                quota_delta = quota_monitor.compute_quota_delta(
                    quota_before_snap, quota_after_snap, model_id=model
                )
                if quota_delta:
                    saved_assistant["quota"] = quota_delta
                    latest_store = load_rp_store()
                    latest_sess = next((s for s in latest_store["sessions"] if s["id"] == sid), None)
                    if latest_sess:
                        for m in latest_sess.get("messages") or []:
                            if m.get("id") == saved_assistant["id"]:
                                m["quota"] = quota_delta
                                break
                        save_rp_store(latest_store)

                turn_entry = quota_monitor.record_quota_turn(
                    session_id=sid,
                    conversation_id=conv_id,
                    message_id=saved_assistant["id"],
                    model_id=model,
                    effort=effort,
                    duration_sec=turn_elapsed,
                    prompt_preview=message,
                    reply_preview=final_text,
                    usage_metrics=usage_metrics or quota_monitor.normalize_usage_metrics({}),
                    quota_delta=quota_delta,
                    after_snapshot=quota_after_snap,
                )
                log_data = quota_monitor.load_quota_log()
                summary = quota_monitor.summarize_quota_stats(
                    log_data.get("entries") or [],
                    quota_after_snap or log_data.get("last_snapshot"),
                    session_id=sid,
                    selected_model=model,
                )
                cache_shield.record_turn_activity(
                    conversation_id=conv_id,
                    session_id=sid,
                    model_id=model,
                    context_tokens=(usage_metrics or {}).get("prompt_total_tokens"),
                    cache_hit_rate=(usage_metrics or {}).get("cache_hit_rate"),
                    is_keepalive=False,
                )
                latest_store2 = load_rp_store()
                latest_sess2 = next((s for s in latest_store2["sessions"] if s["id"] == sid), None)
                shield_state = cache_shield.get_session_warmth(
                    sess=latest_sess2,
                    quota_entries=log_data.get("entries") or [],
                    selected_model=model,
                )
                await _sse_send(
                    resp,
                    "quota",
                    {
                        "message_id": saved_assistant["id"],
                        "entry": turn_entry,
                        "summary": summary,
                        "shield": shield_state,
                    },
                )
            except Exception:
                pass

    await resp.write_eof()
    return resp


def _safe_resolve_md(workspace: str, rel_path: str) -> Path | None:
    if not rel_path or rel_path.startswith(("/", "\\")) or ".." in rel_path.split("/"):
        return None
    root = Path(workspace).resolve()
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if target.suffix.lower() != ".md":
        return None
    return target


async def handle_rp_list_docs(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    root = Path(request.app["workspace"]).resolve()
    priority = {
        "状态.md": 0,
        "交接.md": 1,
        "规则.md": 2,
        "记忆/关键事实.md": 3,
        "记忆/剧情摘要.md": 4,
        "设定/角色卡.md": 5,
        "设定/世界观.md": 6,
    }
    docs = []
    if root.is_dir():
        for p in root.rglob("*.md"):
            if any(part.startswith(".") or part == "node_modules" for part in p.relative_to(root).parts):
                continue
            rel = p.relative_to(root).as_posix()
            if rel == "AGENTS.md":
                continue
            docs.append(
                {
                    "path": rel,
                    "name": p.name,
                    "group": p.parent.relative_to(root).as_posix() if p.parent != root else "核心",
                    "size": p.stat().st_size,
                    "mtime": int(p.stat().st_mtime),
                    "_order": priority.get(rel, 50 if not rel.startswith("对话记录/") else 100),
                }
            )
    docs.sort(key=lambda d: (d["_order"], -d["mtime"] if d["path"].startswith("对话记录/") else d["path"]))
    for d in docs:
        d.pop("_order", None)
    return web.json_response({"docs": docs, "status_info": _summarize_status_md(str(root))})


async def handle_rp_get_doc(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    rel = request.query.get("path", "")
    target = _safe_resolve_md(request.app["workspace"], rel)
    if target is None or not target.is_file():
        return web.json_response({"error": "档案不存在或路径无效"}, status=404)
    return web.json_response({"path": rel, "content": target.read_text(encoding="utf-8")})


async def handle_rp_save_doc(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    rel = str(body.get("path") or "") if isinstance(body, dict) else ""
    content = body.get("content") if isinstance(body, dict) else None
    if not isinstance(content, str):
        return web.json_response({"error": "缺少 content 字段"}, status=400)
    target = _safe_resolve_md(request.app["workspace"], rel)
    if target is None:
        return web.json_response({"error": "不允许写入该路径"}, status=400)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return web.json_response(
        {
            "ok": True,
            "path": rel,
            "status_info": _summarize_status_md(request.app["workspace"]),
        }
    )


async def handle_rp_patch_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "请求体必须为 JSON 对象"}, status=400)

    store = load_rp_store()
    target = next((s for s in store["sessions"] if s["id"] == sid), None)
    if target is None:
        return web.json_response({"error": "会话不存在"}, status=404)

    if "title" in body:
        title = str(body.get("title") or "").strip()
        if not title:
            return web.json_response({"error": "会话标题不能为空"}, status=400)
        target["title"] = title[:60]

    if "conversation_id" in body:
        cid = body.get("conversation_id")
        target["conversation_id"] = str(cid).strip() if cid else None

    target["updated_at"] = int(time.time())
    save_rp_store(store)
    return web.json_response(
        {
            "active_session": target if store["active_session_id"] == sid else None,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_clear_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    store = load_rp_store()
    target = next((s for s in store["sessions"] if s["id"] == sid), None)
    if target is None:
        return web.json_response({"error": "会话不存在"}, status=404)
    target["messages"] = []
    target["conversation_id"] = None
    target["updated_at"] = int(time.time())
    save_rp_store(store)
    return web.json_response(
        {
            "active_session": target,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


def _archives_dir(workspace: str) -> Path:
    d = Path(workspace).resolve() / "对话记录"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_archive_file(workspace: str, filename: str) -> Path | None:
    if not filename or "/" in filename or "\\" in filename or ".." in filename or Path(filename).name != filename:
        return None
    if not filename.lower().endswith(".md"):
        return None
    root = _archives_dir(workspace)
    target = (root / filename).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def _parse_archive_markdown(text: str, user_name: str = "玩家") -> list[dict]:
    """将 对话记录/*.md 解析为结构化消息列表（兼容 **【玩家】** / **【角色】** 格式）。"""
    speaker_re = re.compile(r"^\*\*【([^】]+)】\*\*\s*$")
    messages = []
    cur_role = None
    cur_speaker = ""
    buf = []

    def flush():
        nonlocal buf
        body = "\n".join(buf).strip()
        if cur_role and body:
            messages.append(
                {
                    "id": f"arc_{uuid.uuid4().hex[:8]}",
                    "role": cur_role,
                    "speaker": cur_speaker,
                    "content": body,
                }
            )
        buf = []

    for line in text.replace("\r\n", "\n").split("\n"):
        m = speaker_re.match(line.strip())
        if m:
            flush()
            label = m.group(1).strip()
            cur_speaker = label
            if label == user_name or any(k in label for k in ("用户", "玩家", "我", "Player", "User")):
                cur_role = "user"
            else:
                cur_role = "assistant"
        elif cur_role is not None:
            if line.strip() == "---":
                continue
            buf.append(line)
    flush()
    return messages


async def handle_rp_export_session(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    sid = request.match_info.get("sid", "")
    store = load_rp_store()
    target = next((s for s in store["sessions"] if s["id"] == sid), None)
    if target is None:
        return web.json_response({"error": "会话不存在"}, status=404)
    msgs = target.get("messages") or []
    if not msgs:
        return web.json_response({"error": "该会话暂无可导出的聊天记录"}, status=400)

    arc_dir = _archives_dir(request.app["workspace"])
    max_num = 0
    for f in arc_dir.glob("*.md"):
        m = re.search(r"第(\d+)次对话", f.name)
        if m:
            max_num = max(max_num, int(m.group(1)))
    next_num = max_num + 1
    filename = f"第{next_num:03d}次对话.md"
    out_path = arc_dir / filename

    lines = [
        f"# 第 {next_num:03d} 次对话记录（{target.get('title') or 'RP 存档'}）",
        "",
        f"- **导出时间**：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **消息条数**：{len(msgs)}",
        "",
        "---",
        "",
    ]
    for m in msgs:
        speaker = store.get("user_name", DEFAULT_USER_NAME) if m.get("role") == "user" else store.get("character_name", DEFAULT_CHARACTER_NAME)
        lines.append(f"**【{speaker}】**")
        lines.append(str(m.get("content") or "").strip())
        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return web.json_response(
        {
            "ok": True,
            "filename": filename,
            "path": f"对话记录/{filename}",
        }
    )


async def handle_rp_search_history(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    q = (request.query.get("q") or "").strip().lower()
    if not q:
        return web.json_response({"hits": []})

    store = load_rp_store()
    hits = []
    for s in store["sessions"]:
        for m in s.get("messages") or []:
            content = str(m.get("content") or "")
            idx = content.lower().find(q)
            if idx != -1:
                start = max(0, idx - 24)
                end = min(len(content), idx + len(q) + 56)
                snippet = content[start:end].replace("\n", " ")
                if start > 0:
                    snippet = "…" + snippet
                if end < len(content):
                    snippet = snippet + "…"
                hits.append(
                    {
                        "session_id": s["id"],
                        "session_title": s.get("title") or "未命名对话",
                        "message_id": m.get("id"),
                        "role": m.get("role"),
                        "snippet": snippet,
                        "created_at": m.get("created_at", 0),
                    }
                )
                if len(hits) >= 40:
                    return web.json_response({"hits": hits})
    return web.json_response({"hits": hits})


async def handle_rp_list_archives(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    arc_dir = _archives_dir(request.app["workspace"])
    items = []
    for p in sorted(arc_dir.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file():
            items.append(
                {
                    "filename": p.name,
                    "title": p.stem,
                    "size": p.stat().st_size,
                    "mtime": int(p.stat().st_mtime),
                }
            )
    return web.json_response({"archives": items})


async def handle_rp_get_archive(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    filename = request.match_info.get("filename", "")
    target = _safe_archive_file(request.app["workspace"], filename)
    if target is None or not target.is_file():
        return web.json_response({"error": "归档文件不存在"}, status=404)
    text = target.read_text(encoding="utf-8")
    parsed = _parse_archive_markdown(text, user_name=load_rp_store().get("user_name", DEFAULT_USER_NAME))
    return web.json_response({"filename": filename, "messages": parsed, "raw": text})


async def handle_rp_import_archive(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    filename = str(body.get("filename") or "").strip() if isinstance(body, dict) else ""
    target = _safe_archive_file(request.app["workspace"], filename)
    if target is None or not target.is_file():
        return web.json_response({"error": "归档文件不存在"}, status=404)

    text = target.read_text(encoding="utf-8")
    parsed = _parse_archive_markdown(text, user_name=load_rp_store().get("user_name", DEFAULT_USER_NAME))
    now = int(time.time())
    sess = _new_session_dict(f"归档 · {target.stem}")
    if parsed:
        sess["messages"] = [
            {
                "id": f"msg_{uuid.uuid4().hex[:10]}",
                "role": m["role"],
                "content": m["content"],
                "created_at": now,
            }
            for m in parsed
        ]
    else:
        sess["messages"] = [
            {
                "id": f"msg_{uuid.uuid4().hex[:10]}",
                "role": "assistant",
                "content": text.strip(),
                "created_at": now,
            }
        ]
    store = load_rp_store()
    store["sessions"].insert(0, sess)
    store["active_session_id"] = sess["id"]
    save_rp_store(store)
    return web.json_response(
        {
            "active_session_id": sess["id"],
            "active_session": sess,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_delete_archive(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    filename = request.match_info.get("filename", "")
    target = _safe_archive_file(request.app["workspace"], filename)
    if target is None or not target.is_file():
        return web.json_response({"error": "归档文件不存在"}, status=404)
    target.unlink()
    return web.json_response({"ok": True})



# ==============================================================================
# 反重力 RP 实时 Token / 缓存命中率 / 额度消耗监控插件 API
# ==============================================================================


async def handle_rp_quota_status(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    force = request.query.get("refresh") == "1"
    store = load_rp_store()
    sid = request.query.get("session_id") or store.get("active_session_id")
    model = store.get("selected_model", "")
    agy_exe = find_agy_executable()

    log_data = quota_monitor.load_quota_log()
    snapshot = await quota_monitor.fetch_agy_quota_snapshot(
        agy_exe, force=force, max_age=20.0, timeout=15.0
    )
    if snapshot:
        log_data["last_snapshot"] = snapshot
        quota_monitor.save_quota_log(log_data)
    else:
        snapshot = log_data.get("last_snapshot")

    summary = quota_monitor.summarize_quota_stats(
        log_data.get("entries") or [],
        snapshot,
        session_id=sid,
        selected_model=model,
    )
    return web.json_response({"ok": True, **summary})


async def handle_rp_quota_clear(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    quota_monitor.clear_quota_log()
    store = load_rp_store()
    log_data = quota_monitor.load_quota_log()
    summary = quota_monitor.summarize_quota_stats(
        [],
        log_data.get("last_snapshot"),
        session_id=store.get("active_session_id"),
        selected_model=store.get("selected_model", ""),
    )
    return web.json_response({"ok": True, **summary})


# ==============================================================================
# RP 上下文压缩与本地落盘 API（写入工作区 压缩记忆/ + 对话记录/ + 交接.md）
# ==============================================================================


async def handle_rp_compact_list(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    store = load_rp_store()
    sid = request.query.get("session_id") or store.get("active_session_id")
    sess = next((s for s in store["sessions"] if s["id"] == sid), store["sessions"][0])
    stats = context_compactor.estimate_messages_chars_and_tokens(sess.get("messages") or [])
    files = context_compactor.list_compact_files(request.app["workspace"])
    return web.json_response(
        {
            "ok": True,
            "session_id": sess["id"],
            "session_title": sess.get("title") or "未命名会话",
            "has_conversation_id": bool(sess.get("conversation_id")),
            "pending_compact_context": sess.get("pending_compact_context"),
            "stats": stats,
            "files": files,
            "compact_dir": str(context_compactor.get_compact_dir(request.app["workspace"])),
        }
    )


async def handle_rp_compact_run(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}

    store = load_rp_store()
    sid = str(body.get("session_id") or store.get("active_session_id") or "").strip()
    sess = next((s for s in store["sessions"] if s["id"] == sid), None)
    if sess is None:
        return web.json_response({"error": "会话不存在"}, status=404)

    procs: dict = request.app["active_rp_procs"]
    existing_proc = procs.get(sid)
    if existing_proc and existing_proc.returncode is None:
        return web.json_response({"error": "当前会话仍在生成回复，请等待完成后再压缩"}, status=409)

    mode = str(body.get("mode") or "ai").strip().lower()
    if mode not in {"ai", "local"}:
        mode = "ai"
    keep_recent_turns = _clamp_int(body.get("keep_recent_turns", 4), 1, 10, 4)
    backup_transcript = bool(body.get("backup_transcript", True))
    sync_memory_files = bool(body.get("sync_memory_files", True))
    reset_context = bool(body.get("reset_context", True))

    workspace = request.app["workspace"]
    status_info = _summarize_status_md(workspace)
    agy_exe = find_agy_executable()
    model_id = store.get("selected_model", "")

    try:
        result = await context_compactor.compress_session_to_local_files(
            workspace=workspace,
            session_title=sess.get("title") or "RP 会话",
            messages=sess.get("messages") or [],
            status_info=status_info,
            agy_exe=agy_exe,
            model_id=model_id,
            mode=mode,
            keep_recent_turns=keep_recent_turns,
            backup_transcript=backup_transcript,
            sync_memory_files=sync_memory_files,
            user_name=store.get("user_name", DEFAULT_USER_NAME),
            character_name=store.get("character_name", DEFAULT_CHARACTER_NAME),
        )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        return web.json_response({"error": f"压缩上下文失败：{exc}"}, status=500)

    # 回写会话状态：按需重置 conversation_id 并挂载轻装续接指针，同时在聊天流插入压缩里程碑卡片
    latest_store = load_rp_store()
    target = next((s for s in latest_store["sessions"] if s["id"] == sid), None)
    if target is not None:
        if reset_context:
            target["conversation_id"] = None
            target["pending_compact_context"] = {
                "filename": result["compact_filename"],
                "rel_path": result["compact_rel_path"],
                "title": result["title"],
                "created_at": int(time.time()),
            }
        compact_notice = {
            "id": f"msg_{uuid.uuid4().hex[:10]}",
            "role": "system_compact",
            "content": result["summary"].get("current_scene") or "上下文已压缩并写入本地文件",
            "created_at": int(time.time()),
            "compact_meta": {
                "title": result["title"],
                "mode_used": result["mode_used"],
                "compact_filename": result["compact_filename"],
                "compact_rel_path": result["compact_rel_path"],
                "backup_rel_path": result["backup_rel_path"],
                "synced_files": result["synced_files"],
                "before_messages": result["before_stats"]["message_count"],
                "before_tokens": result["before_stats"]["last_context_tokens"] or result["before_stats"]["est_text_tokens"],
                "after_tokens": result["after_est_tokens"],
                "saved_pct": result["saved_pct"],
                "reset_context": reset_context,
            },
        }
        target.setdefault("messages", []).append(compact_notice)
        target["updated_at"] = int(time.time())
        save_rp_store(latest_store)

    files = context_compactor.list_compact_files(workspace)
    return web.json_response(
        {
            **result,
            "reset_context": reset_context,
            "active_session": target,
            "sessions": [_session_summary(s) for s in latest_store["sessions"]],
            "files": files,
        }
    )


async def handle_rp_compact_get_file(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    filename = request.match_info.get("filename", "")
    target = context_compactor.safe_compact_file(request.app["workspace"], filename)
    if target is None or not target.is_file():
        return web.json_response({"error": "压缩文件不存在"}, status=404)
    return web.json_response(
        {
            "ok": True,
            "filename": filename,
            "rel_path": f"{context_compactor.COMPACT_DIR_NAME}/{filename}",
            "abs_path": str(target),
            "content": target.read_text(encoding="utf-8"),
        }
    )


async def handle_rp_compact_apply(request: web.Request) -> web.Response:
    """将指定本地压缩快照载入为当前会话的轻装续接记忆。"""
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    filename = str(body.get("filename") or "").strip() if isinstance(body, dict) else ""
    target_file = context_compactor.safe_compact_file(request.app["workspace"], filename)
    if target_file is None or not target_file.is_file():
        return web.json_response({"error": "压缩文件不存在"}, status=404)

    store = load_rp_store()
    sid = str(body.get("session_id") or store.get("active_session_id") or "").strip()
    sess = next((s for s in store["sessions"] if s["id"] == sid), None)
    if sess is None:
        return web.json_response({"error": "会话不存在"}, status=404)

    rel_path = f"{context_compactor.COMPACT_DIR_NAME}/{filename}"
    sess["conversation_id"] = None
    sess["pending_compact_context"] = {
        "filename": filename,
        "rel_path": rel_path,
        "title": target_file.stem,
        "created_at": int(time.time()),
    }
    sess["updated_at"] = int(time.time())
    save_rp_store(store)
    return web.json_response(
        {
            "ok": True,
            "rel_path": rel_path,
            "active_session": sess,
            "sessions": [_session_summary(s) for s in store["sessions"]],
        }
    )


async def handle_rp_compact_delete(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    filename = request.match_info.get("filename", "")
    target_file = context_compactor.safe_compact_file(request.app["workspace"], filename)
    if target_file is None or not target_file.is_file():
        return web.json_response({"error": "压缩文件不存在"}, status=404)
    target_file.unlink()
    return web.json_response({"ok": True, "files": context_compactor.list_compact_files(request.app["workspace"])})


# ==============================================================================
# 与模型本体直接对话（OOC 导演模式：改文风 / 调规则 / 改设定，与 RP 界面隔离）
# ==============================================================================


def load_ooc_store() -> dict:
    if OOC_CHAT_FILE.is_file():
        try:
            raw = json.loads(OOC_CHAT_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                msgs = raw.get("messages")
                mode = raw.get("mode") if raw.get("mode") in {"attach", "standalone"} else "attach"
                return {
                    "mode": mode,
                    "standalone_conversation_id": raw.get("standalone_conversation_id")
                    if isinstance(raw.get("standalone_conversation_id"), str)
                    else None,
                    "messages": msgs if isinstance(msgs, list) else [],
                }
        except Exception:
            pass
    return {"mode": "attach", "standalone_conversation_id": None, "messages": []}


def save_ooc_store(data: dict) -> None:
    tmp = OOC_CHAT_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, OOC_CHAT_FILE)


async def handle_rp_ooc_history(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    ooc = load_ooc_store()
    rp_store = load_rp_store()
    sid = request.query.get("session_id") or rp_store.get("active_session_id")
    sess = next((s for s in rp_store["sessions"] if s["id"] == sid), rp_store["sessions"][0])
    return web.json_response(
        {
            "ok": True,
            "mode": ooc["mode"],
            "standalone_conversation_id": ooc["standalone_conversation_id"],
            "messages": ooc["messages"],
            "rp_session_id": sess["id"],
            "rp_session_title": sess.get("title") or "当前会话",
            "rp_has_conversation_id": bool(sess.get("conversation_id")),
            "selected_model": rp_store.get("selected_model", ""),
        }
    )


async def handle_rp_ooc_clear(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    ooc = load_ooc_store()
    ooc["messages"] = []
    ooc["standalone_conversation_id"] = None
    save_ooc_store(ooc)
    return web.json_response({"ok": True, "messages": []})


async def handle_rp_ooc_stop(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    procs: dict = request.app["active_rp_procs"]
    proc = procs.get("__ooc__")
    stopped = False
    if proc and proc.returncode is None:
        try:
            proc.terminate()
            stopped = True
        except Exception:
            pass
    return web.json_response({"stopped": stopped})


async def handle_rp_ooc_stream(request: web.Request) -> web.StreamResponse:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "请求体格式错误"}, status=400)

    message = str(body.get("message") or "").strip()
    if not message:
        return web.json_response({"error": "消息不能为空"}, status=400)

    agy_exe = find_agy_executable()
    if not agy_exe:
        return web.json_response({"error": "未在本机找到 agy.exe"}, status=500)

    procs: dict = request.app["active_rp_procs"]
    existing_ooc = procs.get("__ooc__")
    if existing_ooc and existing_ooc.returncode is None:
        return web.json_response({"error": "模型本体仍在回复中，请稍候或先点停止"}, status=409)

    mode = str(body.get("mode") or "attach").strip().lower()
    if mode not in {"attach", "standalone"}:
        mode = "attach"

    rp_store = load_rp_store()
    sid = str(body.get("session_id") or rp_store.get("active_session_id") or "").strip()
    sess = next((s for s in rp_store["sessions"] if s["id"] == sid), rp_store["sessions"][0])
    model = str(body.get("model") or "").strip() if "model" in body else rp_store.get("selected_model", "")
    effort = str(body.get("effort") or "").strip().lower() if "effort" in body else rp_store.get("selected_effort", "")
    if effort not in VALID_EFFORTS:
        effort = ""

    # 若选择同会话 OOC 调教但 RP 会话正在生成，防止并发写入同一 conversation_id
    if mode == "attach":
        rp_proc = procs.get(sess["id"])
        if rp_proc and rp_proc.returncode is None:
            return web.json_response({"error": "当前 RP 会话正在生成中，请等它回复完或切换到「独立助手」模式"}, status=409)

    ooc = load_ooc_store()
    ooc["mode"] = mode
    now = int(time.time())
    user_msg = {
        "id": f"ooc_{uuid.uuid4().hex[:10]}",
        "role": "user",
        "content": message,
        "mode": mode,
        "created_at": now,
    }
    ooc["messages"].append(user_msg)
    save_ooc_store(ooc)

    # 决定目标 conversation_id 与 OOC 协议提示词
    attach_conv_id = sess.get("conversation_id") if mode == "attach" else None
    target_conv_id = attach_conv_id if mode == "attach" else ooc.get("standalone_conversation_id")
    effective_mode = "attach" if (mode == "attach" and attach_conv_id) else "standalone"

    if effective_mode == "attach":
        ooc_prompt = (
            "[OOC / 场外导演模式：玩家现在直接与你（AI 模型本体）沟通，请暂时跳出当前角色扮演]\n"
            "要求：\n"
            "1. 请以客观、清晰、简洁的中文助手身份直接回复玩家，严禁使用角色扮演口吻或继续演剧情。\n"
            "2. 如果玩家要求修改文风、字数、口吻、互动偏好或人设并希望长期生效，请直接编辑工作区中的 `规则.md`、`设定/` 或 `状态.md` 等对应档案，并在回复里简明说明修改了哪些条目。\n"
            "3. 如果玩家是针对当前这场戏做临时调整，请明确确认要点，等玩家下一次发正常 RP 内容时再无缝回到原角色按新要求执行。\n\n"
            f"【玩家对模型本体的要求】\n{message}"
        )
    else:
        ooc_prompt = (
            "[RP 导演与设定管家模式：你是当前工作区（含 规则.md、设定/、状态.md、记忆/、交接.md、压缩记忆/）的幕后协作 AI 助手，不要进行角色扮演]\n"
            "要求：\n"
            "1. 用简洁、直接的中文回复玩家，帮助讨论或调整文风、角色设定、剧情节奏、记忆档案与规则。\n"
            "2. 当玩家明确要求修改文风、规范、设定或记忆时，请直接读取并编辑工作区对应的 Markdown 文件（如 `规则.md`、`设定/`、`状态.md` 等），并在回复中列出你修改的文件与核心改动点。\n"
            "3. 不要擅自改动与玩家要求无关的档案内容。\n\n"
            f"【玩家的要求】\n{message}"
        )

    resp = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
    await resp.prepare(request)
    await _sse_send(resp, "user_saved", {"message": user_msg, "effective_mode": effective_mode})

    cmd = [
        agy_exe,
        "-p",
        ooc_prompt,
        "--output-format",
        "stream-json",
        "--mode",
        "accept-edits",
        "--disable-slash-commands",
    ]
    if target_conv_id:
        cmd.extend(["--conversation", target_conv_id])
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])

    env = os.environ.copy()
    agy_bin = os.path.dirname(agy_exe)
    if agy_bin and agy_bin not in env.get("PATH", ""):
        sep = ";" if os.name == "nt" else ":"
        env["PATH"] = f"{agy_bin}{sep}{env.get('PATH', '')}"

    accumulated = []
    conv_id = target_conv_id
    error_text = ""
    aborted = False
    edited_notice = False
    t0 = time.perf_counter()

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=request.app["workspace"],
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=10 * 1024 * 1024,
        )
        procs["__ooc__"] = proc
        assert proc.stdout is not None
        while True:
            raw_line = await proc.stdout.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = ev.get("event")
            if ev.get("conversation_id") and not conv_id:
                conv_id = ev["conversation_id"]

            if ev_type == "step_update":
                su = ev.get("step_update") or {}
                if su.get("conversation_id") and not conv_id:
                    conv_id = su["conversation_id"]
                step_type = su.get("step_type", "")
                state = su.get("state", "")
                if step_type == "agent_response":
                    delta = su.get("text_delta")
                    if isinstance(delta, str) and delta:
                        accumulated.append(delta)
                        await _sse_send(resp, "delta", {"delta": delta})
                elif state in {"ACTIVE", "RUNNING", "PENDING"}:
                    st_low = (step_type or "").lower()
                    if any(k in st_low for k in ("write", "replace", "edit", "sed")):
                        edited_notice = True
                        await _sse_send(resp, "status", {"text": "正在按你的要求修改工作区规则/档案…"})
                    elif any(k in st_low for k in ("view", "read", "list", "find", "grep", "search")):
                        await _sse_send(resp, "status", {"text": "正在查阅规则与设定档案…"})
                    elif "think" in st_low or "reason" in st_low:
                        await _sse_send(resp, "status", {"text": "模型本体正在思考调整方案…"})

            elif ev_type == "result":
                res = ev.get("result") or {}
                if res.get("conversation_id") and not conv_id:
                    conv_id = res["conversation_id"]
                status = res.get("status", "SUCCESS")
                final_resp = res.get("response") or ""
                if not accumulated and final_resp:
                    accumulated.append(final_resp)
                    await _sse_send(resp, "delta", {"delta": final_resp})
                if status != "SUCCESS" and not accumulated:
                    error_text = res.get("error") or f"生成未成功（状态：{status}）"

        await proc.wait()
        if proc.returncode not in (0, None):
            stderr_bytes = await proc.stderr.read() if proc.stderr else b""
            stderr_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
            if proc.returncode in (-15, 1, 15) and accumulated:
                aborted = True
            elif not error_text and not accumulated:
                error_text = stderr_msg[:400] or f"agy 退出码 {proc.returncode}"
    except (asyncio.CancelledError, ConnectionResetError):
        aborted = True
        p = procs.get("__ooc__")
        if p and p.returncode is None:
            try:
                p.terminate()
            except Exception:
                pass
        raise
    except Exception as exc:
        error_text = f"调用 agy 异常：{exc}"
    finally:
        if procs.get("__ooc__") is not None and (procs["__ooc__"].returncode is not None or aborted):
            procs.pop("__ooc__", None)

    elapsed = round(time.perf_counter() - t0, 1)
    final_text = "".join(accumulated).strip()

    latest_ooc = load_ooc_store()
    if effective_mode == "standalone" and conv_id:
        latest_ooc["standalone_conversation_id"] = conv_id
    saved_ai = None
    if final_text:
        saved_ai = {
            "id": f"ooc_{uuid.uuid4().hex[:10]}",
            "role": "assistant",
            "content": final_text,
            "mode": effective_mode,
            "model": model,
            "duration": elapsed,
            "edited_files": edited_notice,
            "aborted": aborted,
            "created_at": int(time.time()),
        }
        latest_ooc["messages"].append(saved_ai)
    save_ooc_store(latest_ooc)

    if error_text and not final_text:
        await _sse_send(resp, "error", {"error": error_text})
    else:
        await _sse_send(
            resp,
            "done",
            {
                "message": saved_ai,
                "effective_mode": effective_mode,
                "edited_files": edited_notice,
                "status_info": _summarize_status_md(request.app["workspace"]),
            },
        )
    await resp.write_eof()
    return resp


# ==============================================================================
# KV-Cache 缓存护盾与提效插件 API + 后台保活守护协程
# ==============================================================================


async def handle_rp_cache_status(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    store = load_rp_store()
    sid = request.query.get("session_id") or store.get("active_session_id")
    sess = next((s for s in store["sessions"] if s["id"] == sid), store["sessions"][0])
    log_data = quota_monitor.load_quota_log()
    state = cache_shield.get_session_warmth(
        sess=sess,
        quota_entries=log_data.get("entries") or [],
        selected_model=store.get("selected_model", ""),
    )
    return web.json_response({"ok": True, **state})


async def handle_rp_cache_settings(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "请求体格式错误"}, status=400)

    cfg = cache_shield.load_shield_config()
    for key in (
        "enabled",
        "pure_rp_no_tool",
        "model_lock_guard",
        "auto_keepalive",
        "keepalive_after_sec",
        "keepalive_max_pings",
        "sweet_spot_tokens",
    ):
        if key in body:
            cfg[key] = body[key]
    saved = cache_shield.save_shield_config(cfg)

    store = load_rp_store()
    sid = store.get("active_session_id")
    sess = next((s for s in store["sessions"] if s["id"] == sid), store["sessions"][0])
    log_data = quota_monitor.load_quota_log()
    state = cache_shield.get_session_warmth(
        sess=sess,
        quota_entries=log_data.get("entries") or [],
        selected_model=store.get("selected_model", ""),
    )
    return web.json_response({"ok": True, "config": saved, **state})


async def handle_rp_cache_keepalive(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    store = load_rp_store()
    sid = store.get("active_session_id")
    sess = next((s for s in store["sessions"] if s["id"] == sid), store["sessions"][0])
    conv_id = sess.get("conversation_id")
    if not conv_id:
        return web.json_response({"error": "当前会话尚未建立上下文缓存，请先发送一句对话"}, status=400)

    procs: dict = request.app["active_rp_procs"]
    rp_proc = procs.get(sess["id"])
    if rp_proc and rp_proc.returncode is None:
        return web.json_response({"error": "当前会话正在生成回复，缓存处于活跃状态，无需保活"}, status=409)

    log_data = quota_monitor.load_quota_log()
    st = cache_shield.get_session_warmth(
        sess=sess,
        quota_entries=log_data.get("entries") or [],
        selected_model=store.get("selected_model", ""),
    )
    # 始终使用当前缓存锁定的模型来保活，避免意外切模型冲毁缓存
    target_model = st.get("locked_model") or store.get("selected_model", "")

    try:
        ping_res = await cache_shield.run_cache_keepalive_ping(
            agy_exe=find_agy_executable(),
            workspace=request.app["workspace"],
            conversation_id=conv_id,
            session_id=sess["id"],
            model_id=target_model,
        )
    except Exception as exc:
        return web.json_response({"error": f"缓存保活失败：{exc}"}, status=500)

    new_state = cache_shield.get_session_warmth(
        sess=sess,
        quota_entries=log_data.get("entries") or [],
        selected_model=store.get("selected_model", ""),
    )
    return web.json_response({"ok": True, "ping": ping_res, **new_state})


async def _cache_keepalive_loop(app: web.Application) -> None:
    """后台轻量化 KV-Cache 自动保活守护协程（仅在用户开启 auto_keepalive 时工作）。"""
    while True:
        try:
            await asyncio.sleep(25)
            cfg = cache_shield.load_shield_config()
            if not (cfg.get("enabled") and cfg.get("auto_keepalive")):
                continue
            store = load_rp_store()
            sid = store.get("active_session_id")
            sess = next((s for s in store["sessions"] if s["id"] == sid), None)
            if not sess or not sess.get("conversation_id"):
                continue
            procs: dict = app.get("active_rp_procs") or {}
            rp_proc = procs.get(sess["id"])
            if rp_proc and rp_proc.returncode is None:
                continue

            log_data = quota_monitor.load_quota_log()
            st = cache_shield.get_session_warmth(
                sess=sess,
                quota_entries=log_data.get("entries") or [],
                selected_model=store.get("selected_model", ""),
            )
            idle_sec = st.get("idle_sec")
            ctx_tok = int(st.get("last_context_tokens") or 0)
            ka_cnt = int(st.get("keepalive_count") or 0)
            # 仅当上下文 >= 15k、空闲达到阈值且尚未彻底过冷、且未超过保活上限时触发
            if (
                idle_sec is not None
                and ctx_tok >= 15000
                and cfg["keepalive_after_sec"] <= idle_sec < (cache_shield.CACHE_TTL_SEC - 8)
                and ka_cnt < cfg["keepalive_max_pings"]
            ):
                target_model = st.get("locked_model") or store.get("selected_model", "")
                await cache_shield.run_cache_keepalive_ping(
                    agy_exe=find_agy_executable(),
                    workspace=app["workspace"],
                    conversation_id=sess["conversation_id"],
                    session_id=sess["id"],
                    model_id=target_model,
                )
        except asyncio.CancelledError:
            break
        except Exception:
            pass


async def _start_background_tasks(app: web.Application) -> None:
    app["cache_keepalive_task"] = asyncio.create_task(_cache_keepalive_loop(app))


async def _stop_background_tasks(app: web.Application) -> None:
    task = app.get("cache_keepalive_task")
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# ==============================================================================
# 多工作区管理、酒馆角色卡导入与 AI 人设向导 API
# ==============================================================================


def _switch_active_workspace(app: web.Application, target_dir: str, *, create_opening_session: dict | None = None) -> dict:
    """切换当前工作区，同步角色/玩家名称，并按需为新导入/新建人设创建带开场白的会话。"""
    resolved = str(Path(target_dir).resolve())
    app["workspace"] = resolved
    card_workspace.register_workspace(resolved, set_active=True)
    ws_info = card_workspace.inspect_workspace(resolved)

    store = load_rp_store()
    if ws_info.get("character_name"):
        store["character_name"] = ws_info["character_name"][:30]
    if ws_info.get("user_name"):
        store["user_name"] = ws_info["user_name"][:30]

    if create_opening_session:
        title = str(create_opening_session.get("title") or ws_info.get("character_name") or "新角色对话")[:60]
        sess = _new_session_dict(title)
        sess["workspace"] = resolved
        opening = str(create_opening_session.get("first_mes") or "").strip()
        if opening:
            sess["messages"].append(
                {
                    "id": f"msg_{uuid.uuid4().hex[:10]}",
                    "role": "assistant",
                    "content": opening,
                    "created_at": int(time.time()),
                }
            )
            sess["opening_message"] = opening
            sess["pending_opening_sync"] = True
        store["sessions"].insert(0, sess)
        store["active_session_id"] = sess["id"]
    else:
        # 优先切到该工作区最近一次会话，若没有则新建一个干净会话归属此工作区
        norm = resolved.lower() if os.name == "nt" else resolved
        matched = next(
            (
                s
                for s in store["sessions"]
                if (str(s.get("workspace") or "").lower() if os.name == "nt" else str(s.get("workspace") or "")) == norm
            ),
            None,
        )
        if matched:
            store["active_session_id"] = matched["id"]
        else:
            title = ws_info.get("character_name") or ws_info.get("name") or "新会话"
            sess = _new_session_dict(title)
            sess["workspace"] = resolved
            if ws_info.get("first_mes"):
                sess["messages"].append(
                    {
                        "id": f"msg_{uuid.uuid4().hex[:10]}",
                        "role": "assistant",
                        "content": ws_info["first_mes"],
                        "created_at": int(time.time()),
                    }
                )
                sess["opening_message"] = ws_info["first_mes"]
                sess["pending_opening_sync"] = True
            store["sessions"].insert(0, sess)
            store["active_session_id"] = sess["id"]

    save_rp_store(store)
    active = next((s for s in store["sessions"] if s["id"] == store["active_session_id"]), store["sessions"][0])
    return {
        "workspace": resolved,
        "workspace_info": ws_info,
        "character_name": store["character_name"],
        "user_name": store["user_name"],
        "active_session_id": active["id"],
        "active_session": active,
        "sessions": [_session_summary(s) for s in store["sessions"]],
        "status_info": _summarize_status_md(resolved),
    }


async def handle_rp_workspaces_list(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    cur = request.app["workspace"]
    items = card_workspace.list_all_workspaces(cur)
    return web.json_response(
        {
            "ok": True,
            "current_workspace": cur,
            "current_info": card_workspace.inspect_workspace(cur),
            "workspaces_root": str(card_workspace.DEFAULT_WORKSPACES_ROOT.resolve()),
            "items": items,
        }
    )


async def handle_rp_workspaces_browse(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    path_q = request.query.get("path", "").strip()
    data = card_workspace.browse_filesystem(path_q)
    return web.json_response({"ok": True, **data})


async def handle_rp_workspaces_select(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    raw_path = str(body.get("path") or "").strip() if isinstance(body, dict) else ""
    create_if_missing = bool(body.get("create_if_missing", False)) if isinstance(body, dict) else False
    if not raw_path:
        return web.json_response({"error": "请提供目标工作区路径"}, status=400)
    target = Path(raw_path).expanduser().resolve()
    if not target.exists():
        if create_if_missing:
            target.mkdir(parents=True, exist_ok=True)
        else:
            return web.json_response({"error": f"目录不存在：{target}"}, status=404)
    if not target.is_dir():
        return web.json_response({"error": "所选路径不是文件夹"}, status=400)

    switched = _switch_active_workspace(request.app, str(target))
    return web.json_response(
        {
            "ok": True,
            **switched,
            "workspaces": card_workspace.list_all_workspaces(str(target)),
        }
    )


async def handle_rp_workspaces_create(request: web.Request) -> web.Response:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
    folder_name = str(body.get("folder_name") or "").strip() if isinstance(body, dict) else ""
    parent_dir = str(body.get("parent_dir") or "").strip() if isinstance(body, dict) else ""
    if not folder_name:
        return web.json_response({"error": "请输入新建文件夹名称"}, status=400)
    parent = Path(parent_dir).expanduser().resolve() if parent_dir else card_workspace.DEFAULT_WORKSPACES_ROOT.resolve()
    new_dir = card_workspace._unique_subdir(parent, folder_name)
    new_dir.mkdir(parents=True, exist_ok=True)
    switched = _switch_active_workspace(request.app, str(new_dir))
    return web.json_response(
        {
            "ok": True,
            **switched,
            "workspaces": card_workspace.list_all_workspaces(str(new_dir)),
        }
    )


async def handle_rp_workspace_avatar(request: web.Request) -> web.StreamResponse:
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    path_q = request.query.get("path", "").strip() or request.app["workspace"]
    target = Path(path_q).resolve() / card_workspace.AVATAR_FILENAME
    if not target.is_file():
        return web.Response(status=404, text="No avatar")
    return web.FileResponse(target, headers={"Cache-Control": "private, max-age=3600"})


async def handle_rp_workspace_avatar_to_wallpaper(request: web.Request) -> web.Response:
    """将当前工作区的角色卡封面图一键加入壁纸库并设为当前弥散壁纸。"""
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()
    cur_ws = Path(request.app["workspace"]).resolve()
    avatar = cur_ws / card_workspace.AVATAR_FILENAME
    if not avatar.is_file():
        return web.json_response({"error": "当前工作区没有角色立绘封面"}, status=404)
    WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
    wp_id = f"wp_{uuid.uuid4().hex[:10]}"
    dst_name = f"{wp_id}.png"
    shutil.copy2(avatar, WALLPAPERS_DIR / dst_name)
    ws_info = card_workspace.inspect_workspace(str(cur_ws))
    name = f"{ws_info.get('character_name') or cur_ws.name} · 封面"[:MAX_NAME_LEN]
    meta = load_wallpaper_meta()
    item = {"id": wp_id, "name": name, "filename": dst_name, "created_at": int(time.time())}
    meta["items"].insert(0, item)
    meta["active_id"] = wp_id
    save_wallpaper_meta(meta)
    return web.json_response({"ok": True, "item": item, "state": format_meta_response(meta)})


async def handle_rp_card_import(request: web.Request) -> web.Response:
    """导入 SillyTavern 酒馆角色卡（PNG / JSON / CharX），自动独立建文件夹收纳并切换。"""
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    file_bytes = None
    orig_filename = ""
    parent_dir = ""
    folder_name = ""
    user_name = load_rp_store().get("user_name", DEFAULT_USER_NAME)
    set_as_wallpaper = True

    ctype = (request.headers.get("Content-Type") or "").lower()
    if "multipart/form-data" in ctype:
        try:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "file":
                    orig_filename = part.filename or ""
                    chunks = []
                    total = 0
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_UPLOAD_BYTES:
                            return web.json_response({"error": "角色卡体积不能超过 30 MB"}, status=413)
                        chunks.append(chunk)
                    file_bytes = b"".join(chunks)
                elif part.name == "parent_dir":
                    parent_dir = (await part.text()).strip()
                elif part.name == "folder_name":
                    folder_name = (await part.text()).strip()
                elif part.name == "user_name":
                    v = (await part.text()).strip()
                    if v:
                        user_name = v
                elif part.name == "set_as_wallpaper":
                    v = (await part.text()).strip().lower()
                    set_as_wallpaper = v not in {"0", "false", "no"}
        except Exception as exc:
            return web.json_response({"error": f"读取上传文件失败：{exc}"}, status=400)
    else:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "请通过 multipart 上传文件或提供 JSON local_path"}, status=400)
        local_path = str(body.get("local_path") or "").strip() if isinstance(body, dict) else ""
        if not local_path or not os.path.isfile(local_path):
            return web.json_response({"error": f"本机文件不存在：{local_path}"}, status=404)
        lp = Path(local_path)
        file_bytes = lp.read_bytes()
        orig_filename = lp.name
        parent_dir = str(body.get("parent_dir") or "").strip()
        folder_name = str(body.get("folder_name") or "").strip()
        if body.get("user_name"):
            user_name = str(body["user_name"]).strip()
        set_as_wallpaper = bool(body.get("set_as_wallpaper", True))

    if not file_bytes:
        return web.json_response({"error": "未收到有效的角色卡文件内容"}, status=400)

    parsed = card_workspace.parse_tavern_card(file_bytes, orig_filename)
    if not parsed.get("ok"):
        return web.json_response(
            {
                "ok": False,
                "has_card_data": False,
                "is_image_only": bool(parsed.get("is_image_only")),
                "error": parsed.get("error") or "无法识别为酒馆角色卡",
            },
            status=422,
        )

    res = card_workspace.materialize_card_workspace(
        card=parsed["card"],
        avatar_bytes=parsed.get("avatar_bytes"),
        parent_dir=parent_dir or None,
        folder_name=folder_name or None,
        user_name=user_name,
    )

    switched = _switch_active_workspace(
        request.app,
        res["workspace"],
        create_opening_session={
            "title": res["character_name"],
            "first_mes": res.get("first_mes", ""),
        },
    )

    # 若勾选同步设为弥散壁纸且卡片带立绘，自动加入壁纸库
    wp_state = None
    if set_as_wallpaper and res.get("has_avatar"):
        try:
            avatar_p = Path(res["workspace"]) / card_workspace.AVATAR_FILENAME
            if avatar_p.is_file():
                WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
                wp_id = f"wp_{uuid.uuid4().hex[:10]}"
                dst_name = f"{wp_id}.png"
                shutil.copy2(avatar_p, WALLPAPERS_DIR / dst_name)
                meta = load_wallpaper_meta()
                meta["items"].insert(0, {"id": wp_id, "name": f"{res['character_name']} · 角色卡"[:MAX_NAME_LEN], "filename": dst_name, "created_at": int(time.time())})
                meta["active_id"] = wp_id
                save_wallpaper_meta(meta)
                wp_state = format_meta_response(meta)
        except Exception:
            pass

    return web.json_response(
        {
            "ok": True,
            "card_result": {
                "character_name": res["character_name"],
                "lorebook_count": res["lorebook_count"],
                "has_avatar": res["has_avatar"],
                "has_first_mes": bool(res.get("first_mes")),
            },
            "wallpaper_state": wp_state,
            "workspaces": card_workspace.list_all_workspaces(res["workspace"]),
            **switched,
        }
    )


async def handle_rp_persona_generate(request: web.Request) -> web.Response:
    """根据用户需求通过 AI 向导或通用模板，在指定/新建工作区一键创建全套人设与交接档案。"""
    if not check_auth(request, request.app["auth_b64"]):
        return unauthorized_response()

    requirement = ""
    character_name = ""
    user_name = load_rp_store().get("user_name", DEFAULT_USER_NAME)
    style_pref = ""
    mode = "ai"
    target_dir = ""
    create_new_folder = False
    folder_name = ""
    avatar_bytes = None
    set_as_wallpaper = True

    ctype = (request.headers.get("Content-Type") or "").lower()
    if "multipart/form-data" in ctype:
        try:
            reader = await request.multipart()
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "avatar":
                    chunks = []
                    total = 0
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_UPLOAD_BYTES:
                            return web.json_response({"error": "封面图不能超过 30 MB"}, status=413)
                        chunks.append(chunk)
                    avatar_bytes = b"".join(chunks) or None
                elif part.name == "requirement":
                    requirement = (await part.text()).strip()
                elif part.name == "character_name":
                    character_name = (await part.text()).strip()
                elif part.name == "user_name":
                    v = (await part.text()).strip()
                    if v:
                        user_name = v
                elif part.name == "style_pref":
                    style_pref = (await part.text()).strip()
                elif part.name == "mode":
                    mode = (await part.text()).strip().lower() or "ai"
                elif part.name == "target_dir":
                    target_dir = (await part.text()).strip()
                elif part.name == "folder_name":
                    folder_name = (await part.text()).strip()
                elif part.name == "create_new_folder":
                    create_new_folder = (await part.text()).strip().lower() in {"1", "true", "yes"}
                elif part.name == "set_as_wallpaper":
                    set_as_wallpaper = (await part.text()).strip().lower() not in {"0", "false", "no"}
        except Exception as exc:
            return web.json_response({"error": f"解析表单失败：{exc}"}, status=400)
    else:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "请求体必须为有效 JSON"}, status=400)
        requirement = str(body.get("requirement") or "").strip()
        character_name = str(body.get("character_name") or "").strip()
        if body.get("user_name"):
            user_name = str(body["user_name"]).strip()
        style_pref = str(body.get("style_pref") or "").strip()
        mode = str(body.get("mode") or "ai").strip().lower()
        target_dir = str(body.get("target_dir") or "").strip()
        folder_name = str(body.get("folder_name") or "").strip()
        create_new_folder = bool(body.get("create_new_folder", False))
        set_as_wallpaper = bool(body.get("set_as_wallpaper", True))

    if create_new_folder or folder_name:
        parent = Path(target_dir).expanduser().resolve() if target_dir else card_workspace.DEFAULT_WORKSPACES_ROOT.resolve()
        ws_dir = str(card_workspace._unique_subdir(parent, folder_name or character_name or "new_persona"))
    else:
        ws_dir = str(Path(target_dir).expanduser().resolve()) if target_dir else request.app["workspace"]

    try:
        if mode == "template":
            res = card_workspace.init_template_workspace(
                workspace_dir=ws_dir,
                character_name=character_name or "角色",
                user_name=user_name,
                premise=requirement,
                avatar_bytes=avatar_bytes,
            )
        else:
            res = await card_workspace.generate_persona_workspace_with_ai(
                agy_exe=find_agy_executable(),
                workspace_dir=ws_dir,
                requirement=requirement,
                character_name=character_name,
                user_name=user_name,
                style_pref=style_pref,
                model_id=load_rp_store().get("selected_model", ""),
                avatar_bytes=avatar_bytes,
            )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except Exception as exc:
        return web.json_response({"error": f"生成人设失败：{exc}"}, status=500)

    switched = _switch_active_workspace(
        request.app,
        res["workspace"],
        create_opening_session={
            "title": res["character_name"],
            "first_mes": res.get("first_mes", ""),
        },
    )

    wp_state = None
    if set_as_wallpaper and res.get("has_avatar"):
        try:
            avatar_p = Path(res["workspace"]) / card_workspace.AVATAR_FILENAME
            if avatar_p.is_file():
                WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)
                wp_id = f"wp_{uuid.uuid4().hex[:10]}"
                dst_name = f"{wp_id}.png"
                shutil.copy2(avatar_p, WALLPAPERS_DIR / dst_name)
                meta = load_wallpaper_meta()
                meta["items"].insert(0, {"id": wp_id, "name": f"{res['character_name']} · 封面"[:MAX_NAME_LEN], "filename": dst_name, "created_at": int(time.time())})
                meta["active_id"] = wp_id
                save_wallpaper_meta(meta)
                wp_state = format_meta_response(meta)
        except Exception:
            pass

    return web.json_response(
        {
            "ok": True,
            "persona_result": {
                "character_name": res["character_name"],
                "tagline": res.get("tagline", ""),
                "has_avatar": bool(res.get("has_avatar")),
                "has_first_mes": bool(res.get("first_mes")),
            },
            "wallpaper_state": wp_state,
            "workspaces": card_workspace.list_all_workspaces(res["workspace"]),
            **switched,
        }
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=7681)
    parser.add_argument("--credential", default="")
    parser.add_argument("--workspace", default=os.getcwd())
    args = parser.parse_args()

    auth_b64 = base64.b64encode(args.credential.encode("utf-8")).decode("ascii") if args.credential else ""
    WALLPAPERS_DIR.mkdir(parents=True, exist_ok=True)

    app = web.Application(client_max_size=MAX_UPLOAD_BYTES)
    app["auth_b64"] = auth_b64
    init_ws = args.workspace if os.path.isdir(args.workspace) else os.getcwd()
    app["workspace"] = str(Path(init_ws).resolve())
    card_workspace.register_workspace(app["workspace"], set_active=True)
    app["active_rp_procs"] = {}
    app.on_startup.append(_start_background_tasks)
    app.on_cleanup.append(_stop_background_tasks)

    # 页面入口：默认打开酒馆沉浸式 RP 前端，/terminal 保留原终端
    app.router.add_get("/", handle_rp_index)
    app.router.add_get("/terminal", handle_index)
    app.router.add_get("/ws", handle_ws)

    # RP 前端 API
    app.router.add_get("/api/rp/bootstrap", handle_rp_bootstrap)
    app.router.add_put("/api/rp/settings", handle_rp_update_settings)
    app.router.add_get("/api/rp/models", handle_rp_models)
    app.router.add_post("/api/rp/sessions", handle_rp_create_session)
    app.router.add_patch("/api/rp/sessions/{sid}", handle_rp_patch_session)
    app.router.add_post("/api/rp/sessions/{sid}/activate", handle_rp_activate_session)
    app.router.add_post("/api/rp/sessions/{sid}/clear", handle_rp_clear_session)
    app.router.add_post("/api/rp/sessions/{sid}/export", handle_rp_export_session)
    app.router.add_delete("/api/rp/sessions/{sid}", handle_rp_delete_session)
    app.router.add_delete("/api/rp/sessions/{sid}/messages/{mid}", handle_rp_delete_message)
    app.router.add_get("/api/rp/history/search", handle_rp_search_history)
    app.router.add_get("/api/rp/archives", handle_rp_list_archives)
    app.router.add_get("/api/rp/archives/{filename}", handle_rp_get_archive)
    app.router.add_post("/api/rp/archives/import", handle_rp_import_archive)
    app.router.add_delete("/api/rp/archives/{filename}", handle_rp_delete_archive)
    app.router.add_post("/api/rp/chat/stream", handle_rp_chat_stream)
    app.router.add_post("/api/rp/chat/stop", handle_rp_stop)


    # 反重力 RP 实时 Token / 缓存命中率 / 额度监控插件 API
    app.router.add_get("/api/rp/quota/status", handle_rp_quota_status)
    app.router.add_post("/api/rp/quota/clear", handle_rp_quota_clear)

    # RP 上下文压缩与本地落盘 API
    app.router.add_get("/api/rp/compact/list", handle_rp_compact_list)
    app.router.add_post("/api/rp/compact/run", handle_rp_compact_run)
    app.router.add_get("/api/rp/compact/file/{filename}", handle_rp_compact_get_file)
    app.router.add_post("/api/rp/compact/apply", handle_rp_compact_apply)
    app.router.add_delete("/api/rp/compact/file/{filename}", handle_rp_compact_delete)

    # 与模型本体直接对话（OOC 导演模式）API
    app.router.add_get("/api/rp/ooc/history", handle_rp_ooc_history)
    app.router.add_post("/api/rp/ooc/stream", handle_rp_ooc_stream)
    app.router.add_post("/api/rp/ooc/stop", handle_rp_ooc_stop)
    app.router.add_post("/api/rp/ooc/clear", handle_rp_ooc_clear)

    # KV-Cache 缓存护盾与提效插件 API
    app.router.add_get("/api/rp/cache/status", handle_rp_cache_status)
    app.router.add_put("/api/rp/cache/settings", handle_rp_cache_settings)
    app.router.add_post("/api/rp/cache/keepalive", handle_rp_cache_keepalive)

    # 多工作区管理、酒馆角色卡导入与 AI 人设向导 API
    app.router.add_get("/api/rp/workspaces", handle_rp_workspaces_list)
    app.router.add_get("/api/rp/workspaces/browse", handle_rp_workspaces_browse)
    app.router.add_post("/api/rp/workspaces/select", handle_rp_workspaces_select)
    app.router.add_post("/api/rp/workspaces/create", handle_rp_workspaces_create)
    app.router.add_get("/api/rp/workspaces/avatar", handle_rp_workspace_avatar)
    app.router.add_post("/api/rp/workspaces/avatar/to_wallpaper", handle_rp_workspace_avatar_to_wallpaper)
    app.router.add_post("/api/rp/cards/import", handle_rp_card_import)
    app.router.add_post("/api/rp/persona/generate", handle_rp_persona_generate)
    app.router.add_get("/api/rp/docs", handle_rp_list_docs)
    app.router.add_get("/api/rp/doc", handle_rp_get_doc)
    app.router.add_put("/api/rp/doc", handle_rp_save_doc)

    # 壁纸库 API（RP 前端与终端共享）
    app.router.add_get("/api/wallpapers", handle_list_wallpapers)
    app.router.add_post("/api/wallpapers", handle_upload_wallpaper)
    app.router.add_patch("/api/wallpapers/{id}", handle_rename_wallpaper)
    app.router.add_delete("/api/wallpapers/{id}", handle_delete_wallpaper)
    app.router.add_put("/api/wallpaper/settings", handle_update_wallpaper_settings)
    app.router.add_get("/wallpapers/{filename}", handle_get_wallpaper_file)
    app.router.add_static("/static", STATIC_DIR)

    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
