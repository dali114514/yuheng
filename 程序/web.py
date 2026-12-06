# -*- coding: utf-8 -*-
"""
三个本机网页（控制台 8760、盘感训练 8765、盯盘界面 8767）共用的 Flask 外壳：
  · 每个请求先过 guard（防 DNS 重绑定的 Host 检查、只认本页面发来的修改，盯盘界面另加 Tailscale 共享规则）
  · 页面、样式、脚本、标志图片；返回 JSON（保持字典原来的顺序）；出错返回 {"error": …}；一律不缓存
各网页自己的地址（路由）写在各自文件里。
"""
import json
import logging
import os
import traceback
import urllib.parse
from pathlib import Path

from flask import Flask, Response, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.serving import BaseWSGIServer, make_server

HERE = Path(__file__).resolve().parent
LOCAL_NAMES = ("127.0.0.1", "localhost", "::1")
TYPES = {".js": "application/javascript", ".css": "text/css", ".png": "image/png"}   # 其余（.ico / .icns）按图标给


def host_name(host_hdr):
    """请求头 Host 里的机器名（小写）；格式可疑返回 None。"""
    if not host_hdr or any(ch in host_hdr for ch in ("@", "/", "\\", " ", "\t", "\r", "\n")):
        return None
    try:
        return (urllib.parse.urlsplit("//" + host_hdr).hostname or "").lower()
    except Exception:
        return None


def local_only(port):
    """控制台和盘感训练用的 guard：只认本机地址；修改（POST）只认本页面发来的。"""
    origins = (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}")

    def guard():
        if host_name(request.headers.get("Host")) not in LOCAL_NAMES:
            return "forbidden"
        if request.method == "POST" and request.headers.get("Origin") not in origins:
            return "forbidden"
        return None
    return guard


def _plain(x):
    try:
        if x != x:            # NaN 之类 → null
            return None
    except Exception:
        pass
    return str(x)


def reply(body, code=200, ctype="application/json; charset=utf-8"):
    b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=_plain).encode("utf-8")
    return Response(b, code, content_type=ctype)


def page(name):
    """网页文件（带上版本号）。"""
    import version
    return reply(version.page(HERE / name), ctype="text/html; charset=utf-8")


def body():
    """POST 发来的 JSON（没有就是空字典）。"""
    return request.get_json(force=True, silent=True) or {}


def _file(folder, name):
    t = TYPES.get(Path(name).suffix.lower(), "image/x-icon")
    return send_from_directory(folder, name, mimetype=t, max_age=0)


def app(name, guard, files=(), on_error=print):
    """建一个网页：guard() 返回拒绝理由（403）或 None；files 是 程序/ 下可以直接取的文件名（如 yuheng.css）。"""
    a = Flask(name)

    @a.before_request
    def _guard():
        why = guard()
        if why:
            return reply({"error": why}, 403)

    @a.after_request
    def _no_cache(r):
        r.headers["Cache-Control"] = "no-store"
        return r

    @a.errorhandler(Exception)
    def _error(e):
        if isinstance(e, HTTPException):
            return reply({"error": "not found" if e.code in (404, 405) else e.name}, 404 if e.code == 405 else e.code)
        on_error("网页出错：" + traceback.format_exc())
        return reply({"error": f"{type(e).__name__}: {e}"}, 500)

    @a.get("/brand/<name>")             # 玉衡标志素材（只认 brand 目录下的文件，不能往上跳目录）
    def _brand(name):
        return _file(HERE / "brand", name)

    for f in files:
        a.add_url_rule("/" + f, f, lambda f=f: _file(HERE, f))
    return a


def server(a, host, port):
    """先占住端口（被别的程序占着就提示后退出），返回后由调用方 serve_forever()。每个请求一个线程，不打印访问记录。"""
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    # Windows 上「允许重复使用地址」= 两个程序能同时占同一个端口、请求随机落到一边；macOS / Linux 上它只是让重启时不用等
    BaseWSGIServer.allow_reuse_address = os.name != "nt"
    return make_server(host, port, a, threaded=True)
