"""后台处理管线（V4 规格 §7 全流程 + §8.2 进度协议，负责人：A/D 交接点）。

调用方式（routes/upload.py 里）：
    app = current_app._get_current_object()
    socketio.start_background_task(run_pipeline, app, paper_id)

设计要点：
- 整个任务包在 `with app.app_context():` 里（规格 P1：否则线程里 db.session 必崩）
- 每一步先写数据库（Paper.progress / Paper.message），再 emit SocketIO 事件；
  进度页断网重连后靠 /api/paper/<id>/status 轮询也能对上，不依赖内存状态
- 失败一律转成 status=failed + error_message，绝不把异常抛给后台线程吞掉
- 结束时 db.session.remove()，避免线程里的会话泄漏
"""

import os

from models.database import db
from services import cooccurrence, db_ops, term_extractor

STAGE_PROGRESS = {
    "received": 5,
    "parse": 10,
    "clean": 25,
    "split": 40,
    "extract": 55,
    "lookup": 75,
    "cooccur": 90,
    "done": 100,
    "failed": -1,
}


def _socketio():
    """从 app.extensions 取 SocketIO。

    不要 `from app import socketio`：`python app.py` 运行时模块名是 __main__，
    再 import app 会得到第二份未初始化的对象（server 为 None）。
    """
    from flask import current_app
    return current_app.extensions.get("socketio")


def _emit(paper_id, progress, stage, message):
    """按 §8.2 的固定四字段推送，多一个键都不要加。"""
    socketio = _socketio()
    if socketio is None:
        return
    try:
        socketio.emit("upload_progress", {
            "paper_id": paper_id,
            "progress": progress,
            "stage": stage,
            "message": message,
        })
    except Exception:                    # 推送失败不能影响主流程
        pass


def _step(paper_id, stage, message, progress=None):
    """写库 + 推送，一步到位。progress 默认取 STAGE_PROGRESS[stage]。"""
    if progress is None:
        progress = STAGE_PROGRESS.get(stage, 0)
    db_ops.update_paper_status(paper_id, progress=progress, message=message)
    _emit(paper_id, progress, stage, message)


def run_pipeline(app, paper_id):
    """后台任务入口。必须显式传入 app 对象（线程里没有 request context）。"""
    with app.app_context():
        try:
            _process(app, paper_id)
        except term_extractor.TextReadError as exc:
            _fail(paper_id, str(exc))
        except Exception as exc:         # noqa: BLE001 - 后台任务不允许静默崩溃
            app.logger.exception("论文 %s 处理失败", paper_id)
            _fail(paper_id, str(exc) or exc.__class__.__name__)
        finally:
            db.session.remove()


def _fail(paper_id, reason):
    db_ops.update_paper_status(
        paper_id, status="failed", progress=0, message="处理失败",
        error_message=str(reason)[:1000],
    )
    _emit(paper_id, STAGE_PROGRESS["failed"], "failed", f"处理失败：{reason}")


def _process(app, paper_id):
    paper = db_ops.get_paper(paper_id)
    if paper is None:
        return

    upload_folder = app.config["UPLOAD_FOLDER"]
    source_path = os.path.join(upload_folder, paper.stored_filename)
    if not os.path.exists(source_path):
        raise FileNotFoundError(f"上传文件不存在：{paper.stored_filename}")

    # ---- 1. 读取（PDF 抽文字后另存同名 txt，§2.4-1 / §7.1）----
    _step(paper_id, "parse", "正在读取论文内容", STAGE_PROGRESS["parse"])
    raw_text = term_extractor.read_text(source_path)
    if paper.source_type == "pdf":
        txt_name = os.path.splitext(paper.stored_filename)[0] + ".txt"
        with open(os.path.join(upload_folder, txt_name), "w", encoding="utf-8") as handle:
            handle.write(raw_text)

    # ---- 2. 清洗 ----
    _step(paper_id, "clean", "正在清洗文本、去除参考文献")
    cleaned = term_extractor.clean_text(raw_text)
    if not cleaned:
        raise RuntimeError("清洗后正文为空，可能是文件格式异常")

    # ---- 3. 切句并落库 ----
    _step(paper_id, "split", "正在切分句子")
    sentences = term_extractor.split_sentences(cleaned)
    if not sentences:
        raise RuntimeError("切句后没有有效句子，可能是文本过短或并非正文")
    db_ops.save_sentences(paper_id, sentences)

    # ---- 4. 术语识别（词表最长匹配 + 基础词过滤 + 词频兜底 + 词形归并）----
    _step(paper_id, "extract", f"正在识别专业术语（共 {len(sentences)} 句）")

    def on_progress(done, total):
        percent = STAGE_PROGRESS["extract"] + int(20 * done / max(total, 1))
        _emit(paper_id, percent, "extract", f"正在识别专业术语（{done}/{total} 句）")

    result = term_extractor.extract_terms(sentences, progress=on_progress)

    # ---- 5. 释义查询 + 术语入库 ----
    _step(paper_id, "lookup", f"正在查询词典释义（{len(result)} 个术语）")
    saved_terms = db_ops.save_terms(paper_id, result.terms)

    # ---- 6. 句子级共现 + 落库 ----
    _step(paper_id, "cooccur", "正在计算共现关系")
    term_ids = db_ops.get_term_ids_by_word(paper_id)
    edges = cooccurrence.compute_edges(term_ids, result.sentence_terms)
    db_ops.save_cooccurrences(paper_id, edges)

    # ---- 7. 完成 ----
    message = f"处理完成：{len(sentences)} 句、{saved_terms} 个术语、{len(edges)} 条共现边"
    db_ops.update_paper_status(paper_id, status="done", progress=100,
                               message=message, char_count=len(raw_text),
                               term_count=saved_terms)
    _emit(paper_id, 100, "done", message)
    return {"sentences": len(sentences), "terms": saved_terms, "edges": len(edges)}
