"""共现计算与图谱 HTML 生成（V4 规格 §7.8 / §7.10，负责人：A）。

口径（§7.8）：
- 窗口是「一句话」，不是段落、也不是词窗
- 只用该句里已经识别出的术语（复用 term_extractor 的匹配结果，不重新匹配）
- 一句内术语数 <2 跳过；>20 跳过（摘要里的罗列句会把图变成全连通）
- 两两组合按术语 id 升序计数，边权 = 同句出现的句子条数

渲染（§7.10）：
- pyvis + networkx，`cdn_resources="in_line"` 把 vis-network 内联进 HTML（断网可用）
- 节点大小按出现次数映射 10–40；命中词表深蓝、非词表候选灰蓝
- 点击节点下钻到 /paper/<paper_id>/graph/<term_id>（iframe 内跳转）
"""

import json

MAX_TERMS_PER_SENTENCE = 20      # §7.8：|S| > 20 的句子直接跳过
MAX_PAIRS_PER_SENTENCE = 200     # §7.8：一句内组合数上限
GLOBAL_MIN_WEIGHT = 2            # 全篇图的边权阈值（db_ops.get_graph_data 里也是 2）
MIN_EDGES_FOR_GRAPH = 5          # §9.4：边数 < 5 不出图，直接显示空态
NODE_COLOR_VOCAB = "#1f3b57"
NODE_COLOR_FALLBACK = "#7d93a8"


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


# ---------------------------------------------------------------- 图谱渲染

def build_graph_html(paper_id, nodes, edges, height="70vh"):
    """把 nodes/edges 渲染成一整页可交互 HTML（供 iframe 引用）。

    优先 pyvis（规格指定）；pyvis 不可用时降级为「本地 vis-network + 手写模板」，
    两条路径都满足 §P15「断网也能画」。
    """
    if not edges:
        return empty_graph_html("该图没有共现边")
    try:
        return _pyvis_html(paper_id, nodes, edges, height)
    except Exception:                    # noqa: BLE001 - 渲染失败必须降级而不是 500
        return _fallback_html(paper_id, nodes, edges, height)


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


def _drill_script(paper_id):
    """点击节点在 iframe 内跳到该词的自中心图（§7.10 节点链接）。"""
    return (
        "<script>"
        "(function(){"
        "  if (typeof network === 'undefined' || !network) return;"
        "  network.on('click', function(params){"
        "    if (params.nodes && params.nodes.length) {"
        f"      window.location.href = '/paper/{int(paper_id)}/graph/' + params.nodes[0];"
        "    }"
        "  });"
        "})();"
        "</script>"
    )


def _pyvis_html(paper_id, nodes, edges, height):
    from pyvis.network import Network

    net = Network(height=height, width="100%", bgcolor="#ffffff",
                  font_color="#1a1a1a", directed=False,
                  cdn_resources="in_line", notebook=False)
    net.toggle_physics(len(nodes) <= 40)      # 节点多时关掉物理动画，否则卡（§7.10）

    sizes = _node_sizes(nodes)
    for node in nodes:
        net.add_node(
            node["id"],
            label=node["word"],
            size=round(sizes[node["id"]], 1),
            color={"background": NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK,
                   "border": NODE_COLOR_VOCAB},
            font={"size": 14, "color": "#1a1a1a"},
            title=f'{node["word"]}｜出现 {node["frequency"]} 次',
        )
    for edge in edges:
        net.add_edge(edge["source"], edge["target"], value=edge["weight"],
                     title=f'同句出现 {edge["weight"]} 次', color="#b9c6d4")

    html = net.generate_html()
    return html.replace("</body>", _drill_script(paper_id) + "</body>")


_FALLBACK_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>共现图谱</title>
<script src="/static/vendor/vis-network.min.js"></script>
<style>
  html, body {{ margin: 0; padding: 0; height: 100%; background: #ffffff; }}
  #graph {{ width: 100%; height: {height}; }}
</style>
</head>
<body>
<div id="graph"></div>
<script>
  var nodes = new vis.DataSet({nodes_json});
  var edges = new vis.DataSet({edges_json});
  var container = document.getElementById('graph');
  var network = new vis.Network(container, {{nodes: nodes, edges: edges}}, {{
    nodes: {{scaling: {{min: 10, max: 40}}, borderWidth: 2}},
    edges: {{smooth: {{type: 'continuous'}}, scaling: {{min: 1, max: 6}}}},
    physics: {{forceAtlas2Based: {{gravitationalConstant: -60, springLength: 130}},
               solver: 'forceAtlas2Based', stabilization: {{iterations: 200}}}},
    interaction: {{hover: true, tooltipDelay: 120, navigationButtons: true}}
  }});
  network.on('click', function(params) {{
    if (params.nodes && params.nodes.length) {{
      window.location.href = '/paper/{paper_id}/graph/' + params.nodes[0];
    }}
  }});
</script>
</body>
</html>
"""


def _fallback_html(paper_id, nodes, edges, height):
    sizes = _node_sizes(nodes)
    vis_nodes = []
    for node in nodes:
        vis_nodes.append({
            "id": node["id"],
            "label": node["word"],
            "value": round(sizes[node["id"]], 1),
            "title": f'{node["word"]}｜出现 {node["frequency"]} 次',
            "color": {"background": NODE_COLOR_VOCAB if node["is_vocab_hit"] else NODE_COLOR_FALLBACK,
                      "border": NODE_COLOR_VOCAB},
        })
    vis_edges = [{"from": edge["source"], "to": edge["target"],
                  "value": edge["weight"], "title": f'同句出现 {edge["weight"]} 次',
                  "color": {"color": "#b9c6d4"}} for edge in edges]
    return _FALLBACK_TEMPLATE.format(
        height=height,
        paper_id=int(paper_id),
        nodes_json=json.dumps(vis_nodes, ensure_ascii=False),
        edges_json=json.dumps(vis_edges, ensure_ascii=False),
    )


def empty_graph_html(message="该图没有共现边"):
    """空态整页（iframe 里也可能用到，保持自包含）。"""
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<style>body{margin:0;height:100%;display:flex;align-items:center;"
        "justify-content:center;background:#fff;font-family:system-ui,'Microsoft YaHei',sans-serif;"
        "color:#8496a8;font-size:15px;}</style></head><body>"
        f"<div>{message}</div></body></html>"
    )
