"""共现图谱页与图谱片段（V4 规格 §6 / §6.2 / §9.4，负责人：A）。

路由：
    GET /paper/<int:paper_id>/graph                 全篇共现图
    GET /paper/<int:paper_id>/graph/<int:term_id>   以某术语为中心的自我中心图
    GET /graph/fragment/<int:paper_id>              返回 pyvis 整页 HTML，供 iframe 引用

为什么图谱用 iframe（§6.2）：pyvis 输出的是完整网页（含 <html><head><body>），
塞进 <div> 不合法、样式会溢出；单独路由 + iframe 天然隔离样式，也不需要 |safe。
"""

from flask import Blueprint, Response, abort, render_template, request, url_for

from models.database import Term
from services import cooccurrence, db_ops

graph_bp = Blueprint("graph", __name__)


def _load_paper(paper_id):
    paper = db_ops.get_paper(paper_id)
    if paper is None:
        abort(404)
    return paper


def _center_term(paper_id, term_id):
    """中心词必须属于这篇论文，否则按 404 处理，不返回 500。"""
    return Term.query.filter_by(id=term_id, paper_id=paper_id).first()


def _render_graph_page(paper_id, center=None):
    paper = _load_paper(paper_id)
    nodes, edges = db_ops.get_graph_data(
        paper_id, center_term_id=center.id if center else None
    )
    stats = cooccurrence.edge_stats(nodes, edges)
    return render_template(
        "graph.html",
        paper=paper,
        center=center,
        stats=stats,
        fragment_url=url_for("graph.fragment", paper_id=paper_id,
                             center=center.id if center else None),
    )


@graph_bp.route("/paper/<int:paper_id>/graph")
def paper_graph(paper_id):
    """全篇图。"""
    return _render_graph_page(paper_id)


@graph_bp.route("/paper/<int:paper_id>/graph/<int:term_id>")
def term_graph(paper_id, term_id):
    """自我中心图：点节点下钻的目标页。"""
    center = _center_term(paper_id, term_id)
    if center is None:
        abort(404)
    return _render_graph_page(paper_id, center=center)


@graph_bp.route("/graph/fragment/<int:paper_id>")
def fragment(paper_id):
    """iframe 里加载的整页 HTML。center 是查询参数（可选）。"""
    paper = _load_paper(paper_id)
    center_id = request.args.get("center", type=int)
    # 图谱随数据库/布局代码变化而变，禁止浏览器缓存，避免刷新后仍是旧图
    no_store = {"Cache-Control": "no-store, max-age=0"}

    if center_id is not None and _center_term(paper_id, center_id) is None:
        return Response(cooccurrence.empty_graph_html("中心词不存在"),
                        mimetype="text/html", headers=no_store)

    nodes, edges = db_ops.get_graph_data(paper_id, center_term_id=center_id)
    if not edges:
        return Response(cooccurrence.empty_graph_html("本篇论文的术语共现关系过少，无法成图"),
                        mimetype="text/html", headers=no_store)

    html = cooccurrence.build_graph_html(paper.id, nodes, edges, center_id=center_id)
    return Response(html, mimetype="text/html", headers=no_store)
