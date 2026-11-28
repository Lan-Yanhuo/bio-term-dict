# tools/build_vocab.py
"""把 MeSH 词表转成「一行一个术语」的纯文本词表（一次性脚本，负责人：B）。

为什么要有这个脚本：
    MeSH 2025 只发布 XML（约 360MB），NLM 自 2026 年 1 月起停止发布纯文本版。
    程序每次启动都去解析 360MB 不现实，所以先一次性抽出术语，存成 8MB 左右的
    纯文本；之后程序只读那份小词表，原始文件可以删掉。

用法（三种输入都支持）：
    python tools/build_vocab.py data/desc2025.xml  data/vocab_mesh.txt
    python tools/build_vocab.py data/desc2025.xml.gz data/vocab_mesh.txt
    python tools/build_vocab.py data/mesh.obo      data/vocab_mesh.txt   # OBO 导出（备选源，内容同为 MeSH）

内存要点：
    ET.iterparse 是流式解析，每读完一条 DescriptorRecord 就交出来处理。
    但只调 elem.clear() 不够——根节点仍然挂着已经处理过的空壳元素，30 万条
    攒下来内存照样涨。所以这里额外在每条记录处理完后 root.clear()。
"""

import gzip
import os
import re
import sys
import xml.etree.ElementTree as ET

_WS_RE = re.compile(r"\s+")
_SYNONYM_RE = re.compile(r'^synonym:\s*"(.*?)"')


def clean(term: str) -> str:
    """术语标准化：压空白、转小写、去掉首尾的标点。"""
    t = _WS_RE.sub(" ", (term or "").strip().lower())
    return t.strip(" .,;:")


def _open_xml(path: str):
    """按扩展名决定是否用 gzip 打开。"""
    if path.lower().endswith(".gz"):
        return gzip.open(path, "rb")
    return open(path, "rb")


# ---------------------------------------------------------------- XML（官方源）

def parse_xml(xml_path: str):
    """解析 MeSH 描述符 XML，返回 (术语集合, 描述符条数)。"""
    terms = set()
    records = 0
    root = None

    handle = _open_xml(xml_path)
    try:
        for event, elem in ET.iterparse(handle, events=("start", "end")):
            if event == "start":
                if root is None:
                    root = elem          # 记住根节点，后面要定期清空
                continue

            if elem.tag != "DescriptorRecord":
                continue
            records += 1

            # 1) 主题词本身，如 "Transcription Factors"
            for name in elem.iter("DescriptorName"):
                string = name.find("String")
                if string is not None and string.text:
                    terms.add(clean(string.text))

            # 2) 入口词/同义词，如 "Factors, Transcription"
            for term in elem.iter("Term"):
                string = term.find("String")
                if string is not None and string.text:
                    terms.add(clean(string.text))

            elem.clear()
            if root is not None:
                root.clear()             # 关键：把根节点下已处理的空壳也丢掉
    finally:
        handle.close()

    return terms, records


# ---------------------------------------------------------------- OBO（备选源）

_OBO_ESCAPE_RE = re.compile(r"\\(.)")
_GOOD_START_RE = re.compile(r"^[a-z0-9\u0370-\u03FF]")


def _obo_unescape(text: str) -> str:
    """OBO 里的转义：`insulin\\, neutral` -> `insulin, neutral`。"""
    return _OBO_ESCAPE_RE.sub(r"\1", text)


def parse_obo(obo_path: str):
    """解析 OBO 格式的 MeSH 导出（obo-db-ingest 等），返回 (术语集合, 描述符条数)。

    只收「描述符（descriptor）」，跳过补充概念记录（supplementary record）：
    后者是化学品/蛋白的补充词条，约 32 万条，收进来会让词表膨胀到 100 万行，
    与规格「desc2025.xml 约 25–35 万行」的口径也不一致。
    """
    terms = set()
    records = 0
    in_term = False
    is_supplemental = False
    pending = set()

    def flush():
        nonlocal records
        if not in_term:
            return
        if is_supplemental:
            return
        records += 1
        terms.update(pending)

    with open(obo_path, encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\n")
            if line.startswith("["):
                flush()
                in_term = line.strip() == "[Term]"
                is_supplemental = False
                pending.clear()
                continue
            if not in_term:
                continue
            if line.startswith("name:"):
                pending.add(clean(_obo_unescape(line[len("name:"):])))
            elif line.startswith("synonym:"):
                match = _SYNONYM_RE.match(line)
                if match:
                    pending.add(clean(_obo_unescape(match.group(1))))
            elif line.strip() == "is_a: supplemental-record":
                is_supplemental = True
    flush()

    # 过滤掉以标点开头/结尾的脏条目（例如 "(-)-..."、"'digitaria' ..."）
    terms = {term for term in terms
             if term and _GOOD_START_RE.match(term)}
    return terms, records


# ---------------------------------------------------------------- 写词表

def _write_vocab(terms, out_path):
    """过滤掉无意义条目，写出一行一个术语的词表，返回条数。"""
    terms = {t for t in terms
             if t and len(t) <= 80 and re.search(r"[a-z]", t)}

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        for term in sorted(terms):
            handle.write(term + "\n")

    size_mb = os.path.getsize(out_path) / 1024 / 1024
    print(f"输出 {len(terms)} 个术语 → {out_path}（{size_mb:.1f} MB）")
    return len(terms)


def build(src_path: str, out_path: str) -> int:
    """解析输入并写出词表，返回写出的术语条数。"""
    if src_path.lower().endswith(".obo"):
        terms, records = parse_obo(src_path)
        source = "OBO"
    else:
        terms, records = parse_xml(src_path)
        source = "XML"
    print(f"已解析 {records} 条 MeSH 记录（{source}）")
    return _write_vocab(terms, out_path)


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "data/desc2025.xml"
    dst = sys.argv[2] if len(sys.argv) > 2 else "data/vocab_mesh.txt"
    if not os.path.exists(src):
        raise SystemExit(
            f"找不到输入文件：{src}\n"
            "从 https://nlmpubs.nlm.nih.gov/projects/mesh/MESH_FILES/xmlmesh/desc2025.xml 下载 XML；\n"
            "或从群文件拿已生成好的 data/vocab_mesh.txt（约 8MB，不需要原始 XML）。"
        )
    build(src, dst)
