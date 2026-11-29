"""共现计算与图谱 HTML 生成（V4 规格 §7.8 / §7.10，负责人：A）。

口径（§7.8）：
- 窗口是「一句话」，不是段落、也不是词窗
- 只用该句里已经识别出的术语（复用 term_extractor 的匹配结果，不重新匹配）
- 一句内术语数 <2 跳过；>20 跳过（摘要里的罗列句会把图变成全连通）
- 两两组合按术语 id 升序计数，边权 = 同句出现的句子条数

渲染说明（§7.10 的落地，含几处针对实际体验的修正）：
1. **关闭物理仿真，使用确定性布局**：pyvis 默认力导向在节点少的图上永远收敛不下来，
   表现为整张图剧烈抖动。本实现把坐标先算好、物理关闭，图一出现就是静止的，拖动照常。
2. **两种布局**：
   - 自我中心图：中心词在原点，邻居按词频分到一至两个同心圆；
   - 全篇图：按「度数 → 词频」排序做**径向分环布局**（6/12/18/24… 一环）。
     不用 spring 布局，是因为共现图经常是断开的，spring 会把孤立节点甩成散落的小聚落，
     小聚落里的标签互相重叠、完全看不清。
3. **环半径由标签宽度决定**，布局后再跑一次确定性的「标签避让」迭代，保证相邻节点的
   标签（横向）与圆点（纵向）不会叠在一起。
4. **标签可读性**：标签超过 18 字符截断（完整词在 tooltip 里），字体带半透明白色描边底，
   压在连线上也看得清。
5. **画布铺满 iframe（100vh）**，节点点击用 window.top 整页跳转，多层下钻后外层
   面包屑/当前中心词会同步更新。
6. pyvis 模板自带 jsdelivr 外链（Bootstrap），这里统一剥掉，fragment 断网可用（规格 P15）。
"""

import json
import math
import re

MAX_TERMS_PER_SENTENCE = 20      # §7.8：|S| > 20 的句子直接跳过
MAX_PAIRS_PER_SENTENCE = 200     # §7.8：一句内组合数上限
MIN_EDGES_FOR_GRAPH = 5          # §9.4：边数 < 5 不出图，直接显示空态

NODE_COLOR_VOCAB = "#1f3b57"     # 命中词表：深蓝
NODE_COLOR_FALLBACK = "#7d93a8"  # 非词表候选：灰蓝
CENTER_COLOR = "#b3413f"         # 自我中心图的中心词：暗红（视觉强调）
EDGE_COLOR = "#b9c6d4"

FONT_SIZE = 13
MAX_LABEL_CHARS = 18
LABEL_PADDING = 12               # 标签之间额外留白
LINE_HEIGHT = FONT_SIZE * 2.0 + 10


# ---------------------------------------------------------------- 共现计数

def compute_edges(term_ids_by_word, sentence_terms):
    """句子级共现，返回 [(term_a_id, term_b_id, weight)]。

    term_ids_by_word : {word: term_id}（db_ops.get_term_ids_by_word 的返回值）
    sentence_terms   : 与句子一一对应的术语词集合（term_extractor 的输出）
    """
    counts = {}
    for words in sentence_terms or []:
        if not words:
            continue
        ids = sorted({term_ids_by_word[w] for w in words if w in term_ids_by_word})
        size = len(ids)
        if size < 2 or size > MAX_TERMS_PER_SENTENCE:
            continue
        if size * (size - 1) // 2 > MAX_PAIRS_PER_SENTENCE:
            continue
        for i in range(size - 1):
            for j in range(i + 1, size):
                pair = (ids[i], ids[j])
                counts[pair] = counts.get(pair, 0) + 1

    return [(a, b, weight) for (a, b), weight in counts.items()]


def edge_stats(nodes, edges):
    """给模板用的两个数字：是否值得出图、边权范围。"""
    weights = [edge["weight"] for edge in edges or []]
    return {
        "node_count": len(nodes or []),
        "edge_count": len(edges or []),
        "max_weight": max(weights) if weights else 0,
        "enough": len(edges or []) >= MIN_EDGES_FOR_GRAPH,
    }


# ---------------------------------------------------------------- 标签尺寸

def _label(node):
    """节点标签：太长就截断，完整词放 tooltip（title）里。"""
    word = node.get("word") or str(node.get("id"))
    if len(word) <= MAX_LABEL_CHARS:
        return word
    return word[: MAX_LABEL_CHARS - 1].rstrip() + "…"


def _label_width(node):
    """粗略估算标签宽度（单位与布局坐标一致，vis 里标签水平放置）。"""
    return len(_label(node)) * FONT_SIZE * 0.62 + LABEL_PADDING


# ---------------------------------------------------------------- 布局

def _ring_radius(ring, base):
    """环半径：一圈标签的总宽度除以 2π，保证相邻标签在弧长上不打架。"""
    if not ring:
        return base
    total = sum(_label_width(node) + 22 for node in ring)
    return max(base, total / (2 * math.pi))


def _place_ring(ring, radius, phase, positions):
    count = len(ring)
    for index, node in enumerate(ring):
        angle = 2 * math.pi * index / count + phase
        positions[node["id"]] = (radius * math.cos(angle), radius * math.sin(angle))


def _relax_overlaps(positions, nodes_by_id, pinned=(), iterations=80):
    """确定性的标签避让：两个节点的标签框相交时把它们沿连线推开。

    只做几十轮、按固定顺序遍历，所以每次渲染结果一致，不会像物理仿真那样抖动。
    """
    ids = [node_id for node_id in positions if node_id not in pinned]
    for _ in range(iterations):
        moved = False
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a, b = ids[i], ids[j]
                node_a, node_b = nodes_by_id[a], nodes_by_id[b]
                ax, ay = positions[a]
                bx, by = positions[b]
                dx, dy = bx - ax, by - ay
                need_x = (_label_width(node_a) + _label_width(node_b)) / 2
                need_y = LINE_HEIGHT
                if abs(dx) >= need_x or abs(dy) >= need_y:
                    continue
                # 标签框相交：沿连线方向推开，缺口越大推得越远
                gap = min(need_x - abs(dx), need_y - abs(dy))
                distance = math.hypot(dx, dy)
                if distance < 1e-6:
                    ux, uy = 1.0, 0.0
                else:
                    ux, uy = dx / distance, dy / distance
                amount = gap * 0.5 + 0.5
                positions[a] = (ax - ux * amount, ay - uy * amount)
                positions[b] = (bx + ux * amount, by + uy * amount)
                moved = True
        if not moved:
            break
    return positions


def _ego_positions(nodes, center_id):
    """自我中心图：中心词 + 一至两个同心圆（按词频排序，高频的在内圈）。"""
    positions = {center_id: (0.0, 0.0)}
    neighbors = sorted(
        (node for node in nodes if node["id"] != center_id),
        key=lambda node: (-node["frequency"], node["word"]),
    )
    if not neighbors:
        return positions

    inner = neighbors[:12]
    outer = neighbors[12:]
    _place_ring(inner, _ring_radius(inner, 230.0), -math.pi / 2, positions)
    if outer:
        _place_ring(outer, _ring_radius(outer, 460.0), -math.pi / 2 + math.pi / len(outer), positions)

    nodes_by_id = {node["id"]: node for node in nodes}
    return _relax_overlaps(positions, nodes_by_id, pinned={center_id})


def _radial_positions(nodes, edges):
    """全篇图：按度数/词频排序做径向分环，避免断开的图被甩成散落的小聚落。"""
    degree = {}
    for edge in edges:
        degree[edge["source"]] = degree.get(edge["source"], 0) + 1
        degree[edge["target"]] = degree.get(edge["target"], 0) + 1

    ordered = sorted(
        nodes,
        key=lambda node: (-degree.get(node["id"], 0), -node["frequency"], node["word"]),
    )

    positions = {}
    remaining = list(ordered)
    ring_index = 0
    while remaining:
        capacity = 6 + 6 * ring_index          # 6 / 12 / 18 / 24 ...
        ring = remaining[:capacity]
        remaining = remaining[capacity:]
        radius = _ring_radius(ring, 120.0 + 110.0 * ring_index)
        _place_ring(ring, radius, -math.pi / 2, positions)
        ring_index += 1

    nodes_by_id = {node["id"]: node for node in nodes}
    return _relax_overlaps(positions, nodes_by_id)


def _layout_positions(nodes, edges, center_id):
    if center_id is not None and any(node["id"] == center_id for node in nodes):
        return _ego_positions(nodes, center_id)
    return _radial_positions(nodes, edges)


def _node_sizes(nodes):
    """圆点大小按出现次数线性映射到 8–30（中心词单独放大，见 _pyvis_html）。"""
    frequencies = [node["frequency"] for node in nodes] or [0]
    low, high = min(frequencies), max(frequencies)
    sizes = {}
    for node in nodes:
        if high > low:
            sizes[node["id"]] = 8 + 22 * (node["frequency"] - low) / (high - low)
        else:
            sizes[node["id"]] = 16
    return sizes


# ---------------------------------------------------------------- HTML 后处理

_DYNAMIC_STYLE = (
    "<style>"
    "html,body{{margin:0;padding:0;height:100%;overflow:hidden;background:#ffffff;"
    "font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;}}"
    "#mynetwork{{height:{height} !important;min-height:100% !important;"
    "border:none !important;background:#ffffff;}}"
    "div.vis-network div.vis-navigation div.vis-button{{bottom:8px;}}"
    "</style>"
)


def _strip_external_refs(html):
    """去掉 pyvis 模板里写死的 jsdelivr CDN（Bootstrap）与空标题占位。"""
    html = re.sub(r'<link[^>]*cdn\.jsdelivr\.net[^>]*?>', "", html)
    html = re.sub(r'<script[^>]*cdn\.jsdelivr\.net[^>]*?>\s*</script>', "", html)
    html = re.sub(r"<center>\s*<h1>\s*</h1>\s*</center>", "", html)
    return html


def _drill_script(paper_id):
    """节点点击下钻：整页跳转（window.top），保证面包屑/中心词跟着更新。"""
    return (
        "<script>(function(){"
        "  if (typeof network === 'undefined' || !network) return;"
        "  network.on('click', function(params){"
        "    if (!params.nodes || !params.nodes.length) return;"
        f"    var target = '/paper/{int(paper_id)}/graph/' + params.nodes[0];"
        "    try { (window.top || window).location.href = target; }"
        "    catch (e) { window.location.href = target; }"
        "  });"
        "})();</script>"
    )


def _fit_script():
    """物理仿真关闭后，手动 fit 一次，让图铺满画布。"""
    return (
        "<script>setTimeout(function(){"
        "  try { network.fit({animation: false}); } catch (e) {}"
        "}, 30);</script>"
    )


def _inject_page_fixes(html, height):
    """把样式表插进 <head>（必须包在 <style> 里，否则 CSS 文本会直接显示在页面上）。"""
    return html.replace("</head>", _DYNAMIC_STYLE.format(height=height) + "</head>")


# ---------------------------------------------------------------- 图谱渲染

def build_graph_html(paper_id, nodes, edges, center_id=None, height="100vh"):
    """把 nodes/edges 渲染成一整页可交互 HTML（供 iframe 引用）。

    优先 pyvis（规格指定）；pyvis 不可用时降级为「本地 vis-network + 手写模板」，
    两条路径的布局、点击行为、画布高度、标签样式保持一致，且都不依赖外网。
    """
    if not edges:
        return empty_graph_html("该图没有共现边")
    try:
        return _pyvis_html(paper_id, nodes, edges, center_id, height)
    except Exception:                    # noqa: BLE001 - 渲染失败必须降级而不是 500
        return _fallback_html(paper_id, nodes, edges, center_id, height)


def _node_font(is_center=False):
    """标签字体：白色半透明底 + 深色字，压在连线上也看得清。

    注意 pyvis 的 Node 类会强制用 font_color 覆盖节点级 font，
    所以 pyvis 路径要把这份 font 写进全局 options['nodes']['font']（见 _pyvis_html）；
    降级模板则直接写在节点 JSON 里。
    """
    return {
        "size": FONT_SIZE + 1 if is_center else FONT_SIZE,
        "color": "#1a1a1a",
        "background": "rgba(255,255,255,0.92)",
    }


def _pyvis_html(paper_id, nodes, edges, center_id, height):
    from pyvis.network import Network

    net = Network(height=height, width="100%", bgcolor="#ffffff",
                  font_color="#1a1a1a", directed=False,
                  cdn_resources="in_line", notebook=False)

    positions = _layout_positions(nodes, edges, center_id)
    sizes = _node_sizes(nodes)

    for node in nodes:
        x, y = positions.get(node["id"], (0.0, 0.0))
        is_center = center_id is not None and node["id"] == center_id
        net.add_node(
            node["id"],
            label=_label(node),
            x=float(x), y=float(y), physics=False,
            size=46 if is_center else round(sizes[node["id"]], 1),
            color={
                "background": CENTER_COLOR if is_center else (
                    NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK),
                "border": CENTER_COLOR if is_center else NODE_COLOR_VOCAB,
            },
            borderWidth=4 if is_center else 2,
            title=f'{node["word"]}｜出现 {node["frequency"]} 次',
        )
    for edge in edges:
        net.add_edge(edge["source"], edge["target"], value=edge["weight"],
                     title=f'同句出现 {edge["weight"]} 次', color=EDGE_COLOR)

    # 直接给 pyvis 的 options 赋值（generate_html 支持 dict），关掉物理仿真；
    # 字体写在全局 nodes 里（pyvis 会覆盖节点级 font，写节点上不生效）。
    net.options = {
        "physics": {"enabled": False},
        "layout": {"improvedLayout": False},
        "interaction": {
            "hover": True, "tooltipDelay": 120, "navigationButtons": True,
            "dragNodes": True, "dragView": True, "zoomView": True,
            "multiselect": False,
        },
        "edges": {"smooth": {"enabled": False}, "color": {"color": EDGE_COLOR}},
        "nodes": {"borderWidth": 2, "shape": "dot", "font": _node_font()},
    }

    html = net.generate_html()
    html = _strip_external_refs(html)
    html = _inject_page_fixes(html, height)
    return html.replace("</body>", _fit_script() + _drill_script(paper_id) + "</body>")


_FALLBACK_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>共现图谱</title>
<style>
  html, body {{ margin: 0; padding: 0; height: 100%; overflow: hidden; background: #ffffff; }}
  #graph {{ width: 100%; height: {height}; }}
</style>
</head>
<body>
<div id="graph"></div>
<script src="/static/vendor/vis-network.min.js"></script>
<script>
  var nodes = new vis.DataSet({nodes_json});
  var edges = new vis.DataSet({edges_json});
  var container = document.getElementById('graph');
  var network = new vis.Network(container, {{nodes: nodes, edges: edges}}, {{
    physics: {{enabled: false}},
    layout: {{improvedLayout: false}},
    nodes: {{borderWidth: 2, shape: 'dot',
             font: {{size: {font_size}, color: '#1a1a1a', background: 'rgba(255,255,255,0.92)'}}}},
    edges: {{smooth: {{enabled: false}}, color: {{color: '{edge_color}'}}}},
    interaction: {{hover: true, tooltipDelay: 120, navigationButtons: true,
                   dragNodes: true, dragView: true, zoomView: true}}
  }});
  setTimeout(function () {{ try {{ network.fit({{animation: false}}); }} catch (e) {{}} }}, 30);
  network.on('click', function(params) {{
    if (!params.nodes || !params.nodes.length) return;
    var target = '/paper/{paper_id}/graph/' + params.nodes[0];
    try {{ (window.top || window).location.href = target; }}
    catch (e) {{ window.location.href = target; }}
  }});
</script>
</body>
</html>
"""


def _fallback_html(paper_id, nodes, edges, center_id, height):
    positions = _layout_positions(nodes, edges, center_id)
    sizes = _node_sizes(nodes)
    vis_nodes = []
    for node in nodes:
        x, y = positions.get(node["id"], (0.0, 0.0))
        is_center = center_id is not None and node["id"] == center_id
        vis_nodes.append({
            "id": node["id"],
            "label": _label(node),
            "x": x,
            "y": y,
            "value": 46 if is_center else round(sizes[node["id"]], 1),
            "title": f'{node["word"]}｜出现 {node["frequency"]} 次',
            "color": {
                "background": CENTER_COLOR if is_center else (
                    NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK),
                "border": CENTER_COLOR if is_center else NODE_COLOR_VOCAB,
            },
            "borderWidth": 4 if is_center else 2,
            "font": {"size": FONT_SIZE + 1 if is_center else FONT_SIZE,
                     "color": "#1a1a1a", "background": "rgba(255,255,255,0.92)"},
        })
    vis_edges = [{"from": edge["source"], "to": edge["target"],
                  "value": edge["weight"], "title": f'同句出现 {edge["weight"]} 次',
                  "color": {"color": EDGE_COLOR}} for edge in edges]
    return _FALLBACK_TEMPLATE.format(
        height=height,
        paper_id=int(paper_id),
        font_size=FONT_SIZE,
        edge_color=EDGE_COLOR,
        nodes_json=json.dumps(vis_nodes, ensure_ascii=False),
        edges_json=json.dumps(vis_edges, ensure_ascii=False),
    )


def empty_graph_html(message="该图没有共现边"):
    """空态整页（iframe 里也可能用到，保持自包含）。"""
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<style>html,body{margin:0;height:100%;display:flex;align-items:center;"
        "justify-content:center;background:#fff;font-family:system-ui,'Microsoft YaHei',sans-serif;"
        "color:#8496a8;font-size:15px;}</style></head><body>"
        f"<div>{message}</div></body></html>"
    )
