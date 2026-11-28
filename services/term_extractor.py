"""文本读取、清洗、切句、术语识别、词形归并（V4 规格 §7.1–§7.6，负责人：A）。

对外接口（pipeline 与单元测试都会调用）：
    read_text(path)                 -> str          按扩展名读 txt / pdf
    clean_text(raw)                 -> str          截断参考文献、去图注、清洗字符
    split_sentences(text)           -> list[str]    切句（处理 et al. 一类缩写）
    normalize_word(word)            -> str          词形归并（复数、-ing、-ed）
    extract_terms(sentences, cb)    -> ExtractionResult

术语识别两路并行（§7.4）：
    1. 专业词表最长匹配：命中即保留（is_vocab_hit=True）
    2. 非词表词兜底：不是基础词、长度≥4、词频≥3，两个条件同时成立才收
两路结果按词形归并后合并，再查 ECDICT 取中英释义。
"""

import re

from services.dictionary import get_dict
from services.vocab import TOKEN_RE, get_vocab

# ---- 切句：这些词的句点不是句末（§7.3） ----
ABBR = {"et al", "i.e", "e.g", "fig", "vs", "approx", "no", "cf", "ref", "eq"}

MIN_SENTENCE_CHARS = 20        # 太短的句子多为标题/页眉，丢弃
CONTEXT_MIN_CHARS = 40         # 首句太短则改取最长句（§7.6）
CONTEXT_MAX_CHARS = 300
FALLBACK_MIN_FREQ = 3          # 非词表词的最低词频（§7.4）
FALLBACK_MIN_LEN = 4

# 兜底通道的停用词。词表词不受影响（词表命中优先）。
STOPWORDS = frozenset("""
a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had
has have having he her here hers herself him himself his how i if in into is it its itself just
me more most my myself no nor not now of off on once only or other our ours ourselves out over own
same she should so some such than that the their theirs them themselves then there these they this
those through to too under until up very was we were what when where which while who whom why will
with would you your yours yourself yourselves
result results study studies figure figures table tables data method methods paper papers
article articles show shows shown suggest suggests suggest found using used use based well may
might must however therefore thus also many much several within without among across including
""".split())

# 参考文献标题行（§7.2 第 1 步）
_REF_RE = re.compile(r"(?im)^\s*(?:references|bibliography|works\s+cited|参考文献)\s*$")
# 图注/表注残片（§7.2 第 2 步）
_FIG_RE = re.compile(r"(?i)^\s*(?:fig\.?|figure|table|supplementary)\b")
# 字符白名单：保留字母、数字、希腊字母、空白与常用标点（§7.2 第 4 步）
_CHAR_WHITELIST_RE = re.compile(r"[^A-Za-z0-9\u0370-\u03FF\s\-–'.,;:()/%]")
_MULTI_SPACE_RE = re.compile(r"[ \t\f\v]+")


class TextReadError(RuntimeError):
    """文本读不出来（空文件、编码不支持、扫描版 PDF）。会被状态机写成 failed。"""


# ---------------------------------------------------------------- 读取（§7.1）

def read_text(path):
    """按扩展名读取文本。PDF 先 pypdf，抽不到再 pdfplumber 兜底。"""
    lower = (path or "").lower()
    if lower.endswith(".pdf"):
        return _read_pdf(path)
    return _read_txt(path)


def _read_txt(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise TextReadError(f"文件读取失败：{exc}") from exc

    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise TextReadError("文本为空或编码不支持（尝试 utf-8 / gbk 均失败）")

    if not text.strip():
        raise TextReadError("文本为空或编码不支持")
    return text


def _read_pdf(path):
    text = ""
    try:
        from pypdf import PdfReader
        reader = PdfReader(path)
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:                        # 损坏的 PDF 交给 pdfplumber 再试一次
        text = ""

    if len(text.strip()) < 500:
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                retry = "\n".join((page.extract_text() or "") for page in pdf.pages)
            if len(retry.strip()) > len(text.strip()):
                text = retry
        except Exception:
            pass

    if len(text.strip()) < 500:
        raise TextReadError("PDF 未抽取到有效文字，可能是扫描版，请先 OCR 后再上传")
    return text


# ---------------------------------------------------------------- 清洗（§7.2）

def clean_text(raw):
    """按 V4 §7.2 的五步清洗。不做小写化、不删连字符（切句和 IL-6 都要用）。"""
    if not raw:
        return ""

    # 1) 截断参考文献：从全文 50% 处往后找标题行，取最后一次出现的位置截断
    cut = len(raw)
    half = len(raw) // 2
    for match in _REF_RE.finditer(raw):
        if match.start() >= half:
            cut = match.start()
    text = raw[:cut]

    # 2) 去图注与表格残片
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if _FIG_RE.match(stripped) and len(stripped) < 200:
            continue
        kept.append(line)
    text = "\n".join(kept)

    # 3) 统一空白
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _MULTI_SPACE_RE.sub(" ", text)
    text = re.sub(r"\n{2,}", "\n\n", text)

    # 4) 字符白名单（保留大小写）
    text = _CHAR_WHITELIST_RE.sub(" ", text)

    # 5) 收尾：压掉白名单替换出来的多余空格
    text = re.sub(r" {2,}", " ", text)
    return text.strip()


# ---------------------------------------------------------------- 切句（§7.3）

def split_sentences(text):
    """按 §7.3 的规则切句：先按 `.!?` + 大写/数字开头切，再把缩写句并回去。"""
    text = re.sub(r"\s+", " ", text or "")
    if not text:
        return []

    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", text)
    sentences = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if sentences:
            tail = sentences[-1].rstrip(".").split(" ")[-1].lower() if sentences[-1] else ""
            if tail in ABBR:                 # 上一句以 et al. 结尾 -> 并回同一句
                sentences[-1] = sentences[-1] + " " + part
                continue
        sentences.append(part)
    return [s for s in sentences if len(s) >= MIN_SENTENCE_CHARS]


# ---------------------------------------------------------------- 词形归并（§7.5）

def normalize_word(word):
    """按 §7.5 的顺序归并：词表原形优先，其次复数、再其次 -ing/-ed。"""
    w = (word or "").strip().lower()
    if not w:
        return ""
    if get_vocab().contains(w):               # 词表里有的原形不动
        return w

    if len(w) > 3 and w.endswith("ies"):
        return w[:-3] + "y"
    for suffix in ("ses", "xes", "zes", "ches", "shes"):
        if w.endswith(suffix) and len(w) > len(suffix) + 1:
            return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]

    if w.endswith("ied") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ing") and len(w) > 5:
        candidate = w[:-3]
        return candidate if len(candidate) >= 3 else w
    if w.endswith("ed") and len(w) > 4:
        candidate = w[:-2]
        return candidate if len(candidate) >= 3 else w
    return w


# ---------------------------------------------------------------- 术语识别（§7.4）

class ExtractionResult:
    """extract_terms 的返回值。

    terms          : list[dict]，每条可直接丢给 db_ops.save_terms（还差 in_dict，由 db_ops 派生）
    sentence_terms : list[set[str]]，与句子一一对应，供 cooccurrence 算句子级共现（§7.8）
    """

    __slots__ = ("terms", "sentence_terms")

    def __init__(self, terms, sentence_terms):
        self.terms = terms
        self.sentence_terms = sentence_terms

    def __len__(self):
        return len(self.terms)


def _tokenize_with_offsets(sentence):
    """把句子切成 [(token, start, end)]，保留原始大小写与连字符（surface 展示要用）。"""
    return [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(sentence)]


def _touch(record, sentence_index, sentence_len):
    """记录包含该术语的最长句子（§7.6 的上下文句选择要用）。"""
    if sentence_len > record["best_len"]:
        record["best_idx"] = sentence_index
        record["best_len"] = sentence_len


def _context_sentence(sentences, record):
    """首次出现的句子；不足 40 字符时改取包含它的最长句，最长 300 字符。"""
    first = sentences[record["first_idx"]] if record["first_idx"] < len(sentences) else ""
    chosen = first if len(first) >= CONTEXT_MIN_CHARS else sentences[record["best_idx"]]
    chosen = chosen or first
    if len(chosen) > CONTEXT_MAX_CHARS:
        chosen = chosen[:CONTEXT_MAX_CHARS].rstrip() + "…"
    return chosen


def extract_terms(sentences, progress=None):
    """跑一遍术语识别。progress(done, total) 用于上报阶段进度（§8.2）。"""
    vocab = get_vocab()
    dictionary = get_dict()

    records = {}          # word -> 词汇命中记录
    raw_candidates = {}   # 未命中词表的原子词 -> 频次/首现信息
    per_sentence = []     # [(sentence_words, [(atom, surface), ...])]
    total = len(sentences)

    for index, sentence in enumerate(sentences):
        tokens = _tokenize_with_offsets(sentence)
        atoms = []
        atom_token = []   # 每个原子词来自哪个 token（surface 取原文切片用）
        for token_index, (token, _start, _end) in enumerate(tokens):
            for part in token.lower().replace("-", " ").split():
                if part:
                    atoms.append(part)
                    atom_token.append(token_index)

        spans = vocab.iter_matches(atoms)
        covered = set()
        sentence_words = set()

        # ---- 主路径：词表最长匹配 ----
        for start, count, term in spans:
            covered.update(range(start, start + count))
            first_token = atom_token[start]
            last_token = atom_token[start + count - 1]
            surface = sentence[tokens[first_token][1]:tokens[last_token][2]]
            record = records.get(term)
            if record is None:
                record = records[term] = {
                    "word": term, "surface": surface, "frequency": 0,
                    "first_idx": index, "best_idx": index,
                    "best_len": len(sentence), "is_vocab_hit": True,
                }
            record["frequency"] += 1
            _touch(record, index, len(sentence))
            sentence_words.add(term)

        # ---- 辅路径候选：没被词表覆盖的原子词先记下，最后统一筛选 ----
        candidates = []
        for atom_index, atom in enumerate(atoms):
            if atom_index in covered:
                continue
            if len(atom) < FALLBACK_MIN_LEN or atom.isdigit() or atom in STOPWORDS:
                continue
            token_index = atom_token[atom_index]
            surface = sentence[tokens[token_index][1]:tokens[token_index][2]]
            record = raw_candidates.get(atom)
            if record is None:
                raw_candidates[atom] = record = {
                    "surface": surface, "frequency": 0,
                    "first_idx": index, "best_idx": index, "best_len": len(sentence),
                }
            record["frequency"] += 1
            _touch(record, index, len(sentence))
            candidates.append((atom, surface))

        per_sentence.append((sentence_words, candidates))

        if progress is not None and (index + 1) % 50 == 0:
            progress(index + 1, total)

    if progress is not None and total:
        progress(total, total)

    # ---- 辅路径门槛：非基础词 + 词频≥3，两个条件同时成立（§7.4 第三步） ----
    accepted = {}
    for atom, record in raw_candidates.items():
        if record["frequency"] < FALLBACK_MIN_FREQ:
            continue
        if dictionary.is_basic_word(atom):        # 中学/四六级基础词，直接丢弃
            continue
        accepted[atom] = record

    # ---- 合并：归并后的词若已在主路径中，只累加词频 ----
    for atom, record in accepted.items():
        word = normalize_word(atom)
        if not word:
            continue
        target = records.get(word)
        if target is None:
            records[word] = {
                "word": word, "surface": record["surface"],
                "frequency": record["frequency"],
                "first_idx": record["first_idx"], "best_idx": record["best_idx"],
                "best_len": record["best_len"], "is_vocab_hit": False,
            }
        else:
            target["frequency"] += record["frequency"]
            if not target.get("surface"):
                target["surface"] = record["surface"]

    # ---- 句子级术语集合（§7.8 用，不重新匹配） ----
    accepted_words = {}
    for atom, record in accepted.items():
        word = normalize_word(atom)
        if word:
            accepted_words[atom] = word

    sentence_terms = []
    for sentence_words, candidates in per_sentence:
        words = set(sentence_words)
        for atom, _surface in candidates:
            word = accepted_words.get(atom)
            if word:
                words.add(word)
        sentence_terms.append(words)

    # ---- 释义（§7.7）与上下文（§7.6） ----
    terms = []
    for word, record in records.items():
        info = dictionary.lookup(word)
        terms.append({
            "word": word,
            "surface": record.get("surface") or word,
            "definition_zh": info["zh"],
            "definition_en": info["en"],
            "frequency": record["frequency"],
            "context_sentence": _context_sentence(sentences, record),
            "is_vocab_hit": record["is_vocab_hit"],
        })

    terms.sort(key=lambda item: (-item["frequency"], item["word"]))
    return ExtractionResult(terms, sentence_terms)
