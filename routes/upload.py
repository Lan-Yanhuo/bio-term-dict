"""上传、进度、状态轮询（V4 规格 §6 路由表 + §8 异步处理，负责人：D）。

路由：
    GET  /                           上传页
    POST /upload                     接收文件 -> 建 Paper(pending) -> 启动后台任务 -> JSON
    GET  /paper/<int:paper_id>/progress   进度页
    GET  /api/paper/<int:paper_id>/status 状态轮询兜底（§5.6 / §8.3）
    POST /api/paper/<int:paper_id>/retry  失败重跑（§5.6 状态机）

安全与边界（P19 / §9.1）：
- 扩展名白名单 .txt/.pdf；大小上限由 MAX_CONTENT_LENGTH=20MB 在框架层拦截
- 磁盘文件名用 UUID 前缀（§P12），标题用表单值（§P13），不拿原名当路径
- 只有 pending 的论文能被 claim_paper 原子占用，连点两次不会起两条线程
"""

import os
import uuid

from flask import (Blueprint, abort, current_app, jsonify, render_template,
                   request, url_for)
from services import db_ops
from services.pipeline import run_pipeline

upload_bp = Blueprint("upload", __name__)


def _socketio():
    """从 app.extensions 取 SocketIO（不要 `from app import socketio`：
    那样在 `python app.py` 运行时会出现两份模块，取到未初始化的对象）。"""
    return current_app.extensions.get("socketio")


def _allowed_extension(filename):
    if "." not in (filename or ""):
        return None
    extension = filename.rsplit(".", 1)[1].lower()
    if extension not in current_app.config["ALLOWED_EXTENSIONS"]:
        return None
    return extension


def _error(message, status=400):
    return jsonify({"ok": False, "error": message}), status


# ---------------------------------------------------------------- 上传页

@upload_bp.route("/")
def index():
    return render_template(
        "upload.html",
        categories=current_app.config["CATEGORIES"],
        data_ready=current_app.config.get("DATA_READY", False),
        max_size_mb=current_app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024),
    )


# ---------------------------------------------------------------- 上传接口

@upload_bp.route("/upload", methods=["POST"])
def do_upload():
    app = current_app._get_current_object()

    title = (request.form.get("title") or "").strip()
    category = (request.form.get("category") or "未分类").strip()
    if category not in app.config["CATEGORIES"]:
        category = "未分类"

    if not title:
        return _error("请填写文献标题")
    if len(title) > 100:
        return _error("标题最多 100 字")

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return _error("请选择要上传的文件")
    extension = _allowed_extension(upload.filename)
    if extension is None:
        return _error("只支持 .txt 或 .pdf 文件")

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    # §P12：UUID 前缀做磁盘名，同名论文互不覆盖
    stored_filename = f"{uuid.uuid4().hex}.{extension}"
    stored_path = os.path.join(app.config["UPLOAD_FOLDER"], stored_filename)
    upload.save(stored_path)

    if os.path.getsize(stored_path) == 0:
        os.remove(stored_path)
        return _error("文件是空的，请重新选择")

    # §P13：标题用表单值；source_type 只允许 txt/pdf（db_ops 会再校验一次）
    paper = db_ops.create_paper(title, stored_filename, extension, category)

    # §5.6：只有 pending 能被原子占用，防止并发起两条处理线程
    if not db_ops.claim_paper(paper.id):
        return _error("论文状态异常，请刷新后重试", 409)

    socketio = _socketio()
    if socketio is not None:
        socketio.start_background_task(run_pipeline, app, paper.id)
    else:                                # pragma: no cover - 没有 SocketIO 时降级为同步处理
        run_pipeline(app, paper.id)

    return jsonify({
        "ok": True,
        "paper_id": paper.id,
        "redirect": url_for("upload.progress", paper_id=paper.id),
    })


# ---------------------------------------------------------------- 进度页 / 状态

@upload_bp.route("/paper/<int:paper_id>/progress")
def progress(paper_id):
    paper = db_ops.get_paper(paper_id)
    if paper is None:
        abort(404)
    return render_template("progress.html", paper=paper)


@upload_bp.route("/api/paper/<int:paper_id>/status")
def api_status(paper_id):
    paper = db_ops.get_paper(paper_id)
    if paper is None:
        return jsonify({"ok": False, "error": "论文不存在"}), 404
    payload = paper.to_dict()
    payload["ok"] = True
    return jsonify(payload)


@upload_bp.route("/api/paper/<int:paper_id>/retry", methods=["POST"])
def api_retry(paper_id):
    """历史页「重新处理」：failed -> pending -> processing。"""
    paper = db_ops.reset_paper_for_retry(paper_id)
    if paper is None:
        return _error("只有处理失败的论文可以重新处理", 400)

    app = current_app._get_current_object()
    if not db_ops.claim_paper(paper_id):
        return _error("论文状态异常，请刷新后重试", 409)

    socketio = _socketio()
    if socketio is not None:
        socketio.start_background_task(run_pipeline, app, paper_id)
    else:                                # pragma: no cover
        run_pipeline(app, paper_id)

    return jsonify({
        "ok": True,
        "paper_id": paper_id,
        "redirect": url_for("upload.progress", paper_id=paper_id),
    })
