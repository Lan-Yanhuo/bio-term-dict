"""应用配置（V4 规格 §3.1 / P19）。

- debug=False：演示与提交都用这个配置
- SECRET_KEY 走环境变量，默认值仅供本地开发
- 上传上限 20MB
- 数据库固定 instance/termgraph.db（规格 §3.1、§5）

本文件属于 A（技术负责人）。改配置先改这里，不要在 app.py 里散落魔法值。
"""

import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    """默认（开发 / 演示）配置。"""

    # ---- 基础 ----
    SECRET_KEY = os.environ.get("BIOGRAPH_SECRET_KEY", "dev-only-change-me")
    DEBUG = False
    JSON_AS_ASCII = False

    # ---- 监听地址 / 端口（默认 127.0.0.1:5000，可用环境变量覆盖）----
    HOST = os.environ.get("BIOGRAPH_HOST", "127.0.0.1")
    PORT = int(os.environ.get("BIOGRAPH_PORT", "5000"))

    # ---- 路径 ----
    BASE_DIR = BASE_DIR
    DATA_FOLDER = os.path.join(BASE_DIR, "data")
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
    INSTANCE_FOLDER = os.path.join(BASE_DIR, "instance")

    # ---- HTTPS（默认关闭；BIOGRAPH_HTTPS=1 时启用自签名证书）----
    # cert/key 默认放在 instance/certs/（git 忽略），用 tools/make_cert.py 生成。
    HTTPS = os.environ.get("BIOGRAPH_HTTPS", "").strip().lower() in ("1", "true", "yes", "on")
    SSL_CERT = os.environ.get("BIOGRAPH_SSL_CERT",
                              os.path.join(INSTANCE_FOLDER, "certs", "cert.pem"))
    SSL_KEY = os.environ.get("BIOGRAPH_SSL_KEY",
                             os.path.join(INSTANCE_FOLDER, "certs", "key.pem"))

    # ---- 数据库：SQLite 单文件，连接超时 15 秒（规格 §8.1） ----
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "BIOGRAPH_DATABASE_URI",
        "sqlite:///" + os.path.join(INSTANCE_FOLDER, "termgraph.db") + "?timeout=15",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # ---- 上传（规格 §2.4-1 / P19 / §9.1） ----
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024          # 20MB
    ALLOWED_EXTENSIONS = {"txt", "pdf"}
    CATEGORIES = ["生物", "医学", "遗传", "生态", "未分类"]

    # ---- 数据文件（规格 §3.4） ----
    DICT_FILE = os.path.join(DATA_FOLDER, "stardict.db")
    VOCAB_FILE = os.path.join(DATA_FOLDER, "vocab_mesh.txt")
    TAXONOMY_FILE = os.path.join(DATA_FOLDER, "vocab_taxonomy.txt")


def data_ready(app):
    """两份必需数据文件是否就位。缺了就在上传页给出提示，而不是让后台任务崩。"""
    return os.path.exists(app.config["DICT_FILE"]) and os.path.exists(app.config["VOCAB_FILE"])
