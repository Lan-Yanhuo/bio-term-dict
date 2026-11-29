"""共现计算与图谱 HTML 生成（V4 规格 §7.8 / §7.10，负责人：A）。

口径（§7.8）：
- 窗口是「一句话」，不是段落、也不是词窗
- 只用该句里已经识别出的术语（复用 term_extractor 的匹配结果，不重新匹配）
- 一句内术语数 <2 跳过；>20 跳过（摘要里的罗列句会把图变成全连通）
- 两两组合按术语 id 升序计数，边权 = 同句出现的句子条数

渲染（§7.10，另含三处针对演示体验的修正）：
1. **关闭物理仿真，改用确定性布局**：自我中心图 = 中心词 + 同心圆邻居；全篇图 = networkx
   spring_layout（固定 seed）。pyvis 默认的力导向仿真在节点少时永远收敛不下来，表现为
   整张图「剧烈抖动」；关掉物理并把坐标算好，图一出现就是静止的，拖动仍然可用。
2. **画布铺满 iframe（100vh）**：fragment 是被 iframe 引用的独立整页，用 70vh 只会占
   iframe 的 70%，四周一片空白，看起来「可视面积被压缩」。
3. **节点点击用 window.top 跳转**：否则下钻只发生在 iframe 内部，外层面包屑、当前中心词
   都不更新，多层下钻后状态错乱；用 window.top 让整页跳到新的自我中心图页。
4. pyvis 模板自带两个 jsdelivr 外链（Bootstrap），内联模式下也会带上，这里统一剥掉，
   保证 fragment 断网可用（规格 P15）。
"""

import json
import math
import re

MAX_TERMS_PER_SENTENCE = 20      # §7.8：|S| > 20 的句子直接跳过
MAX_PAIRS_PER_SENTENCE = 200     # §7.8：一句内组合数上限
GLOBAL_MIN_WEIGHT = 2            # 全篇图的边权阈值（db_ops.get_graph_data 里也是 2）
MIN_EDGES_FOR_GRAPH = 5          # §9.4：边数 < 5 不出图，直接显示空态

NODE_COLOR_VOCAB = "#1f3b57"     # 命中词表：深蓝
NODE_COLOR_FALLBACK = "#7d93a8"  # 非词表候选：灰蓝
CENTER_COLOR = "#b3413f"         # 自我中心图的中心词：暗红（图例以外，仅视觉强调）
EDGE_COLOR = "#b9c6d4"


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


# ---------------------------------------------------------------- 确定性布局

def _ring_positions(nodes, center_id):
    """自我中心图：中心词放在原点，邻居按数量排成一到两个同心圆。

    为什么不用力导向：自我中心图节点少（≤ 31），力导向仿真没有足够的斥力平衡，
    vis 会一直小幅震荡；固定圆环既静止又稳定，还天然表达「中心-邻居」结构。
    """
    positions = {}
    neighbors = [node["id"] for node in nodes if node["id"] != center_id]
    positions[center_id] = (0.0, 0.0)
    if not neighbors:
        return positions

    inner = neighbors[:12]
    outer = neighbors[12:]

    def place(ring, radius, phase):
        count = len(ring)
        if not count:
            return
        for index, node_id in enumerate(ring):
            angle = 2 * math.pi * index / count + phase
            positions[node_id] = (radius * math.cos(angle), radius * math.sin(angle))

    place(inner, 210.0, -math.pi / 2)
    place(outer, 400.0, -math.pi / 2 + math.pi / max(len(outer), 1))
    return positions


def _spring_positions(nodes, edges):
    """全篇图：networkx spring_layout（固定 seed，坐标可复现），失败则退化为圆环。"""
    try:
        import networkx as nx

        graph = nx.Graph()
        graph.add_nodes_from(node["id"] for node in nodes)
        graph.add_edges_from((edge["source"], edge["target"]) for edge in edges)
        count = max(len(nodes), 2)
        layout = nx.spring_layout(
            graph, seed=7, k=1.4 / math.sqrt(count), iterations=300, scale=800.0
        )
        return {node_id: (float(point[0]), float(point[1])) for node_id, point in layout.items()}
    except Exception:                    # noqa: BLE001 - 布局失败不能让页面 500
        positions = {}
        count = max(len(nodes), 1)
        radius = 60.0 + 16.0 * count
        for index, node in enumerate(nodes):
            angle = 2 * math.pi * index / count
            positions[node["id"]] = (radius * math.cos(angle), radius * math.sin(angle))
        return positions


def _layout_positions(nodes, edges, center_id):
    if center_id is not None and any(node["id"] == center_id for node in nodes):
        return _ring_positions(nodes, center_id)
    return _spring_positions(nodes, edges)


def _node_sizes(nodes):
    frequencies = [node["frequency"] for node in nodes] or [0]
    low, high = min(frequencies), max(frequencies)
    sizes = {}
    for node in nodes:
        if high > low:
            sizes[node["id"]] = 10 + 30 * (node["frequency"] - low) / (high - low)
        else:
            sizes[node["id"]] = 20
    return sizes


# ---------------------------------------------------------------- HTML 后处理

_DYNAMIC_CSS = (
    "html,body{{margin:0;padding:0;height:100%;overflow:hidden;background:#ffffff;"
    "font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;}}"
    "#mynetwork{{height:{height} !important;min-height:100% !important;"
    "border:none !important;background:#ffffff;}}"
    "div.vis-network div.vis-navigation div.vis-button{{bottom:8px;}}"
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
    html = html.replace("</head>", _DYNAMIC_CSS.format(height=height) + "</head>")
    return html


# ---------------------------------------------------------------- 图谱渲染

def build_graph_html(paper_id, nodes, edges, center_id=None, height="100vh"):
    """把 nodes/edges 渲染成一整页可交互 HTML（供 iframe 引用）。

    优先 pyvis（规格指定）；pyvis 不可用时降级为「本地 vis-network + 手写模板」，
    两条路径的布局、点击行为、画布高度一致，且都不依赖外网。
    """
    if not edges:
        return empty_graph_html("该图没有共现边")
    try:
        return _pyvis_html(paper_id, nodes, edges, center_id, height)
    except Exception:                    # noqa: BLE001 - 渲染失败必须降级而不是 500
        return _fallback_html(paper_id, nodes, edges, center_id, height)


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
            label=node["word"],
            x=float(x), y=float(y), physics=False,
            size=44 if is_center else round(sizes[node["id"]], 1),
            color={
                "background": CENTER_COLOR if is_center else (
                    NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK),
                "border": CENTER_COLOR if is_center else NODE_COLOR_VOCAB,
            },
            borderWidth=4 if is_center else 2,
            font={"size": 16 if is_center else 14, "color": "#1a1a1a"},
            title=f'{node["word"]}｜出现 {node["frequency"]} 次',
        )
    for edge in edges:
        net.add_edge(edge["source"], edge["target"], value=edge["weight"],
                     title=f'同句出现 {edge["weight"]} 次', color=EDGE_COLOR)

    # 直接给 pyvis 的 options 赋值（generate_html 支持 dict），关掉物理仿真
    net.options = {
        "physics": {"enabled": False},
        "layout": {"improvedLayout": False},
        "interaction": {
            "hover": True, "tooltipDelay": 120, "navigationButtons": True,
            "dragNodes": True, "dragView": True, "zoomView": True,
        },
        "edges": {"smooth": {"enabled": False}, "color": {"color": EDGE_COLOR}},
        "nodes": {"borderWidth": 2},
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
    nodes: {{borderWidth: 2, font: {{size: 14, color: '#1a1a1a'}}}},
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
            "label": node["word"],
            "x": x,
            "y": y,
            "value": 44 if is_center else round(sizes[node["id"]], 1),
            "title": f'{node["word"]}｜出现 {node["frequency"]} 次',
            "color": {
                "background": CENTER_COLOR if is_center else (
                    NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK),
                "border": CENTER_COLOR if is_center else NODE_COLOR_VOCAB,
            },
            "borderWidth": 4 if is_center else 2,
        })
    vis_edges = [{"from": edge["source"], "to": edge["target"],
                  "value": edge["weight"], "title": f'同句出现 {edge["weight"]} 次',
                  "color": {"color": EDGE_COLOR}} for edge in edges]
    return _FALLBACK_TEMPLATE.format(
        height=height,
        paper_id=int(paper_id),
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
