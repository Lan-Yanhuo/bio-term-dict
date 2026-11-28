# tools/check_data.py
"""数据文件自检：确认 data/ 下的词典与词表就位、可用。

用法：
    python tools/check_data.py

它会检查：
    data/stardict.db      能打开、有 stardict 表、能查到 methylation 之类的基础词
    data/vocab_mesh.txt   行数在 20 万–40 万之间，且包含 dna methylation 这类术语

退出码：0 全部就绪；1 有问题（会说明缺什么、怎么补）。
"""

import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DICT_PATH = os.path.join(ROOT, "data", "stardict.db")
VOCAB_PATH = os.path.join(ROOT, "data", "vocab_mesh.txt")

PROBE_WORDS = ("methylation", "mitochondria", "apoptosis", "gene")
PROBE_TERMS = ("dna methylation", "transcription factor", "apoptosis")


def check_dict():
    if not os.path.exists(DICT_PATH):
        return False, f"缺少 {DICT_PATH}（ECDICT SQLite 版，解压 ecdict-sqlite-28.zip 得到）"
    try:
        conn = sqlite3.connect(DICT_PATH)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(stardict)")}
        required = {"word", "translation", "definition", "tag", "bnc", "frq"}
        missing = required - columns
        if missing:
            conn.close()
            return False, f"stardict 表缺列：{sorted(missing)}"
        found = 0
        for word in PROBE_WORDS:
            row = conn.execute("SELECT translation FROM stardict WHERE word = ? LIMIT 1", (word,)).fetchone()
            if row:
                found += 1
        total = conn.execute("SELECT COUNT(*) FROM stardict").fetchone()[0]
        conn.close()
    except Exception as exc:  # noqa: BLE001
        return False, f"词典打不开：{exc}"
    if found < len(PROBE_WORDS):
        return False, f"词典能打开，但 {len(PROBE_WORDS) - found} 个探测词查不到，可能文件不完整"
    return True, f"stardict.db 就绪：{total} 条词条，{found}/{len(PROBE_WORDS)} 个探测词命中"


def check_vocab():
    if not os.path.exists(VOCAB_PATH):
        return False, (f"缺少 {VOCAB_PATH}\n"
                       "  - 从群文件拿已生成好的 vocab_mesh.txt，或\n"
                       "  - python tools/build_vocab.py data/desc2025.xml data/vocab_mesh.txt")
    lines = 0
    probes = set()
    with open(VOCAB_PATH, encoding="utf-8") as handle:
        for line in handle:
            term = line.strip()
            if not term:
                continue
            lines += 1
            if term in PROBE_TERMS:
                probes.add(term)
    if not (200_000 <= lines <= 400_000):
        return False, f"词表行数 {lines} 不在 20 万–40 万之间，可能生成不完整"
    if len(probes) < len(PROBE_TERMS):
        return False, f"词表缺少探测术语：{sorted(set(PROBE_TERMS) - probes)}"
    return True, f"vocab_mesh.txt 就绪：{lines} 行，探测术语 {len(probes)}/{len(PROBE_TERMS)} 命中"


def main():
    ok_dict, dict_message = check_dict()
    ok_vocab, vocab_message = check_vocab()
    print(f"[{'PASS' if ok_dict else 'FAIL'}] {dict_message}")
    print(f"[{'PASS' if ok_vocab else 'FAIL'}] {vocab_message}")
    if ok_dict and ok_vocab:
        print("数据文件全部就绪，可以 python app.py 启动。")
        return 0
    print("数据文件未就绪，按上面提示补齐后重跑本脚本。")
    return 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
