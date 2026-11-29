"""应用入口（V4 规格 §3.3，负责人：A）。

职责边界：
- 装配：配置、数据库、SocketIO、蓝图、错误处理
- 别的什么都不做：页面在 routes/，算法在 services/，模板在 templates/

启动：
    python app.py                  # 开发/演示，127.0.0.1:5000
    flask --app app run            # 也可以，但没有 SocketIO 事件
"""

import os

from flask import Flask, jsonify, render_template, request

from config import Config, data_ready

# 全组唯一的 db 与 socketio。models/database.py 里定义 db，这里只是 import，
# 不要在这里再 `db = SQLAlchemy()`（旧骨架就是这么把数据层搞坏的）。
from models.database import db

try:                                     # Flask-SocketIO 是必需依赖，但缺了也要能给出清晰报错
    from flask_socketio import SocketIO
    socketio = SocketIO()
except Exception:                        # pragma: no cover
    socketio = None


def create_app(config_object=Config, overrides=None):
    """应用工厂。测试可以传 overrides 覆盖数据库路径等配置。"""
    app = Flask(__name__)
    app.config.from_object(config_object)
    if overrides:
        app.config.update(overrides)

    # 运行目录（git 不跟踪）
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["INSTANCE_FOLDER"], exist_ok=True)
    os.makedirs(app.config["DATA_FOLDER"], exist_ok=True)

    app.json.ensure_ascii = False          # 中文 JSON 不转义，方便调试

    db.init_app(app)
    if socketio is not None:
        # 规格 §8.1：threading 模式，不用 eventlet/gevent（P19、§3.2）
        socketio.init_app(app, async_mode="threading", cors_allowed_origins=[])
        # 关键：把 socketio 挂到 app.extensions 上。
        # 如果子模块用 `from app import socketio`，那么 `python app.py` 运行时
        # 该模块会被当成 __main__ 另加载一份，拿到的 socketio 是没 init 过的空对象
        # （AttributeError: 'NoneType' object has no attribute 'start_background_task'）。
        app.extensions["socketio"] = socketio

    _register_blueprints(app)
    _register_error_handlers(app)

    with app.app_context():
        db.create_all()                    # 四张表，幂等

    app.config["DATA_READY"] = data_ready(app)
    if not app.config["DATA_READY"]:
        app.logger.warning(
            "data/ 缺少 stardict.db 或 vocab_mesh.txt：上传页会提示，后台处理会失败。"
            " 下载与生成方法见 README.md"
        )
    return app


def _register_blueprints(app):
    from routes.upload import upload_bp
    from routes.paper import paper_bp
    from routes.graph import graph_bp
    from routes.search import search_bp

    for bp in (upload_bp, paper_bp, graph_bp, search_bp):
        app.register_blueprint(bp)


def _wants_json():
    if request.path.startswith("/api/"):
        return True
    if request.path == "/upload" and request.method == "POST":
        return True
    best = request.accept_mimetypes.best
    return best == "application/json" and (
        request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]
    )


def _register_error_handlers(app):
    @app.errorhandler(404)
    def not_found(_err):
        if _wants_json():
            return jsonify({"ok": False, "error": "资源不存在"}), 404
        return render_template("error.html", code=404,
                               message="页面不存在，可能已被删除或网址输错"), 404

    @app.errorhandler(413)
    def too_large(_err):
        limit = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        if _wants_json():
            return jsonify({"ok": False, "error": f"文件超过 {limit}MB 上限"}), 413
        return render_template("error.html", code=413,
                               message=f"文件超过 {limit}MB 上限"), 413

    @app.errorhandler(500)
    def server_error(err):                 # pragma: no cover
        app.logger.exception("未捕获异常: %s", err)
        if _wants_json():
            return jsonify({"ok": False, "error": "服务器内部错误"}), 500
        return render_template("error.html", code=500, message="服务器内部错误"), 500


def _check_startup_config(app):
    """启动前把最容易踩的坑提前喊出来。"""
    if app.config.get("DEBUG"):
        app.logger.warning("debug=True：仅限本机开发，提交/演示请用默认配置")


def main():
    app = create_app()
    _check_startup_config(app)
    host = app.config.get("HOST", "127.0.0.1")
    port = int(app.config.get("PORT", 5000))

    # HTTPS：BIOGRAPH_HTTPS=1 时用自签名证书启动（证书用 tools/make_cert.py 生成）
    ssl_context = None
    scheme = "http"
    if app.config.get("HTTPS"):
        cert = app.config.get("SSL_CERT")
        key = app.config.get("SSL_KEY")
        if not (os.path.exists(cert) and os.path.exists(key)):
            raise SystemExit(
                "已启用 HTTPS（BIOGRAPH_HTTPS=1），但证书文件不存在：\n"
                f"  cert: {cert}\n  key : {key}\n"
                "先生成证书：python tools/make_cert.py"
            )
        ssl_context = (cert, key)
        scheme = "https"

    if not app.config["DATA_READY"]:
        print("=" * 72)
        print("警告：data/ 下缺少 stardict.db 或 vocab_mesh.txt，上传后处理会失败。")
        print("下载与生成方法见 README.md 第 1 节。")
        print("=" * 72)
    print(f" * BioTermGraph 监听 {scheme}://{host}:{port}")
    if ssl_context:
        print(" * 自签名证书：浏览器首次访问需点「继续访问」（高级 → 继续前往）")
    if socketio is None:                   # pragma: no cover
        app.run(host=host, port=port, debug=False, ssl_context=ssl_context)
        return
    socketio.run(app, host=host, port=port, debug=False, ssl_context=ssl_context,
                 allow_unsafe_werkzeug=True)


if __name__ == "__main__":
    main()
