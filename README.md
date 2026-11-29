# BioTermGraph · 生物论文术语抽取与共现图谱系统

用户上传一篇生物领域论文，系统找出文中出现的专业术语，给出中英对照释义、出现次数与所在原句，
并把「经常出现在同一句里的术语」连成一张可点击、可下钻的共现网络图。

本项目按《BioTermGraph 项目统一规格 V4》实现，**当前分支是可运行版本**（`feature/runnable-mvp`）。

---

## 0. 一句话状态

| 能力 | 状态 |
|---|---|
| 上传 .txt / 文本型 .pdf → 后台处理 → 进度页 → 词典页 | ✅ 已实现并实测 |
| 术语抽取（MeSH 词表最长匹配 + ECDICT 基础词过滤 + 词频兜底 + 词形归并） | ✅ |
| 中英释义（ECDICT SQLite，词级对译） | ✅ |
| 词典页：6 列 / 分页 / 页内过滤 / 按次数排序 / 未收录折叠区 | ✅ |
| 共现图谱：全篇图 + 自我中心图 + 点节点下钻（pyvis，vis-network 内联，断网可用） | ✅ |
| 进度：SocketIO 实时推送 + 每秒状态轮询兜底 + 断线恢复 | ✅ |
| 历史页（分类筛选、失败重试） / 全站搜索（difflib 纠错） | ✅ |
| 四张表 + 状态机 + 级联删除 + `(paper_id, word)` 唯一约束 | ✅ |
| 自检：`tools/verify_b.py` 81/81、`tests/e2e_smoke.py` 全链路 | ✅ 已跑通 |

实测记录见 [docs/验收记录.md](docs/验收记录.md)。

---

## 1. 数据文件（必须，且不进 Git）

程序运行需要两份数据文件，放在 `data/` 目录：

| 文件 | 大小 | 来源 |
|---|---|---|
| `data/stardict.db` | 约 800MB（解压后） | [ECDICT SQLite 版 1.0.28](https://github.com/skywind3000/ECDICT/releases/download/1.0.28/ecdict-sqlite-28.zip)，解压出 `stardict.db` |
| `data/vocab_mesh.txt` | 约 6MB / 26 万行 | MeSH 词表：用 `tools/build_vocab.py` 生成，或直接向 B 同学要群文件里生成好的版本 |

### 1.1 准备 `vocab_mesh.txt`（二选一）

**方式 A（推荐，最快）**：直接用群里发的那份 `vocab_mesh.txt`，放进 `data/` 即可。

**方式 B（自己生成）**：

```bash
# 官方源：MeSH 2025 描述符 XML（约 360MB）
python tools/build_vocab.py data/desc2025.xml data/vocab_mesh.txt

# 备选源：OBO 格式的 MeSH 导出（内容同为 MeSH，体积小很多，本机实测 60MB）
python tools/build_vocab.py data/mesh.obo data/vocab_mesh.txt
```

`tools/build_vocab.py` 会自动按扩展名选 XML / OBO 解析器；只收 MeSH 描述符（约 3 万条），
加上入口词/同义词后输出 25–35 万行，与规格口径一致。

> 下载慢怎么办：GitHub Release 直连可能被限速到几十 KB/s。
> 可以在原始 URL 前加镜像前缀，例如
> `https://gh-proxy.com/https://github.com/skywind3000/ECDICT/releases/download/1.0.28/ecdict-sqlite-28.zip`。
> NLM 官方 XML 下载不通时，用上面的 OBO 备选源即可（生成的是同一份 MeSH 词表）。

### 1.2 检查数据文件

```bash
python tools/check_data.py
# [PASS] stardict.db 就绪：3402564 条词条，4/4 个探测词命中
# [PASS] vocab_mesh.txt 就绪：265359 行，探测术语 3/3 命中
```

---

## 2. 安装与启动

要求：Python 3.10+（本项目实测 3.12）。

```bash
python -m venv venv
venv\Scripts\activate            # Windows
# source venv/bin/activate       # macOS / Linux

pip install -r requirements.txt
python app.py
```

打开 http://127.0.0.1:5000 。

默认监听 `127.0.0.1:5000`。端口被占用或想换端口时，用环境变量覆盖，例如：

```bash
set BIOGRAPH_PORT=6567           # Windows cmd
$env:BIOGRAPH_PORT='6567'        # PowerShell
BIOGRAPH_PORT=6567 python app.py # 然后访问 http://127.0.0.1:6567
```

`BIOGRAPH_HOST` 可改监听地址（默认只监听本机）；`BIOGRAPH_SECRET_KEY`、`BIOGRAPH_DATABASE_URI` 同理。

### 启用 HTTPS（自签名证书）

```bash
pip install cryptography          # 只在「生成证书」时需要，主程序运行不需要
python tools/make_cert.py         # 生成 instance/certs/cert.pem 与 key.pem（该目录已被 git 忽略）

$env:BIOGRAPH_HTTPS='1'           # PowerShell（cmd 用 set BIOGRAPH_HTTPS=1）
$env:BIOGRAPH_PORT='6567'
python app.py                     # 打开 https://127.0.0.1:6567
```

- 自签名证书首次访问浏览器会提示「不安全」，点 **高级 → 继续前往** 即可；
  想彻底消除警告，可把 `instance/certs/cert.pem` 导入「受信任的根证书颁发机构」。
- 默认证书的 SAN 是 `localhost` 与 `127.0.0.1`。要让局域网内其他设备访问，重新生成时加
  `--host 192.168.1.10`，并用 `BIOGRAPH_HOST=0.0.0.0` 启动。
- 证书/私钥默认在 `instance/certs/`；`BIOGRAPH_SSL_CERT` / `BIOGRAPH_SSL_KEY` 可指定其他路径。
- 不想装 `cryptography` 的话，也可以用系统 openssl 生成（效果相同）：

```bash
openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes \
  -keyout instance/certs/key.pem -out instance/certs/cert.pem \
  -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
```

> **不要安装 `eventlet` / `gevent`**。Flask-SocketIO 在本项目里用 `async_mode="threading"`，
> 装了 eventlet 反而会因为 monkey patch 在 Windows 上引发难查的崩溃（规格 §3.2 / P19）。

### 目录结构

```
bio-term-dict/
├── app.py                    # 应用工厂 + 入口（A）
├── config.py                 # 配置：20MB 上限、debug=False、密钥走环境变量（A）
├── requirements.txt          # 版本按规格 §3.2 钉死
├── models/
│   └── database.py           # 四张表：paper / term / sentence / cooccurrence（B）
├── services/
│   ├── term_extractor.py     # 读取、清洗、切句、术语识别、词形归并（A）
│   ├── cooccurrence.py       # 句子级共现 + pyvis 建图（A）
│   ├── pipeline.py           # 后台处理管线 + §8.2 进度事件（A/D 交接）
│   ├── dictionary.py         # ECDICT 查询、基础词判断（B）
│   ├── vocab.py              # MeSH 词表加载、最长匹配（B）
│   └── db_ops.py             # 全组唯一的数据库读写入口（B）
├── routes/
│   ├── upload.py             # 上传、进度、状态轮询、重试（D）
│   ├── paper.py              # 词典页、页内过滤接口、历史页（B）
│   ├── graph.py              # 全篇图、自我中心图、iframe 片段（A）
│   └── search.py             # 全站搜索（B）
├── templates/                # 7 个页面（C）
├── static/                   # css / js / vendor（Bootstrap、Socket.IO、vis-network 本地化）
├── tools/                    # build_vocab / build_taxonomy / check_data / verify_b
├── tests/                    # e2e_smoke.py + fixtures + smoke_templates
├── legacy/                   # 历史遗留（NiceGUI 原型、旧的 JSON 图谱实现），不参与运行
├── data/                     # 数据文件（不进 Git）
├── instance/                 # SQLite 数据库（不进 Git）
└── uploads/                  # 上传文件（不进 Git）
```

---

## 3. 使用流程

1. **上传**：填写标题、选分类、选 `.txt`/`.pdf` → 点「上传并解析」。
   - 磁盘文件名用 UUID 前缀（同名论文不覆盖）；标题以表单值为准。
2. **进度页** `/paper/<id>/progress`：显示阶段与百分比；完成后 0.5 秒自动跳词典页。
   - SocketIO 实时推送 + 每秒轮询 `/api/paper/<id>/status` 兜底；关掉页面重开也能恢复。
3. **词典页** `/paper/<id>`：术语 / 中文释义 / 英文释义 / 次数 / 原句摘录 / 图谱 六列；
   支持分页（每页 50 条）、页内实时过滤（防抖 300ms）、按次数/字母排序；
   查不到中文释义的术语沉到底部「未收录术语」折叠区。
4. **图谱** `/paper/<id>/graph`：全篇共现图；点节点下钻到 `/paper/<id>/graph/<term_id>` 自我中心图。
   节点大小＝出现次数，连线粗细＝同句出现次数。
5. **历史记录** `/history`：分类筛选、状态徽标、失败论文「重新处理」。
6. **全站搜索** `/search?q=`：跨论文搜术语与释义，无结果时给 difflib 近似建议。

---

## 4. 路由表（与规格 §6 一致）

| 路由 | 方法 | 作用 |
|---|---|---|
| `/` | GET | 上传页 |
| `/upload` | POST | 接收文件 → 建 Paper(pending) → 启动后台任务 → JSON `{ok, paper_id}` |
| `/paper/<int:paper_id>/progress` | GET | 进度页 |
| `/api/paper/<int:paper_id>/status` | GET | 状态轮询兜底 |
| `/paper/<int:paper_id>` | GET | 术语词典页 |
| `/api/paper/<int:paper_id>/terms` | GET | 页内实时过滤（JSON） |
| `/paper/<int:paper_id>/graph` | GET | 全篇共现图页 |
| `/paper/<int:paper_id>/graph/<int:term_id>` | GET | 自我中心图页 |
| `/graph/fragment/<int:paper_id>` | GET | pyvis 整页 HTML，供 iframe 引用 |
| `/history` | GET | 历史记录 |
| `/search` | GET | 全站搜索 |
| `/api/paper/<int:paper_id>/retry` | POST | 失败论文重新处理（补充接口） |

---

## 5. 算法实现（规格 §7）

- **读取**：`.txt` 依次尝试 `utf-8-sig / utf-8 / gbk / utf-16`；`.pdf` 先 `pypdf`，
  抽到的字符数 < 500 时用 `pdfplumber` 重试，仍不足则判失败并提示「可能是扫描版，请先 OCR」。
  PDF 抽出的文字同时另存为 `uploads/<uuid>.txt`。
- **清洗**：截断参考文献 → 去图注/表注残片 → 统一空白 → 字符白名单（保留数字与希腊字母，
  保住 BRCA1、p53、IL-6、TNF-α）→ 不做小写化、不删连字符。
- **切句**：按 `.!?` + 大写/数字开头切分，并处理 `et al. / i.e. / e.g.` 等缩写；丢弃 < 20 字符的碎片。
- **术语识别**：
  - 主路径：MeSH 词表最长优先匹配（`transcription factor` 命中后不再把 `factor` 单独计数）
  - 辅路径：非词表词需同时满足「不是 ECDICT 基础词（zk/gk/cet4/cet6 标签或 bnc/frq 排名靠前）」+「词频 ≥ 3」
  - 合并：按 §7.5 规则做词形归并（复数、-ing、-ed，词表原形优先）
  - 释义：ECDICT 三级回退查询（原词 → 小写 → 首字母大写），查不到标 `in_dict=False`
  - 上下文句：首次出现的句子；不足 40 字符则改取包含它的最长句（≤ 300 字符）
- **共现**：句子级窗口；一句内术语数 < 2 或 > 20 跳过；两两组合计数，边权＝同句出现的句子条数。
- **图谱**：pyvis + networkx，`cdn_resources="in_line"`（断网可用），节点大小映射 10–40，
  命中词表深蓝、非词表候选灰蓝；pyvis 不可用时自动降级为本地 vis-network 模板。

---

## 6. 自检与测试

```bash
# 1) 数据文件就绪检查（不需要启动服务）
python tools/check_data.py

# 2) B 的数据层自检（临时库 + 假词典假词表，约 2 秒，81 条断言）
python tools/verify_b.py
# 预期：通过 81 / 81

# 3) 全链路端到端（真实词典 + 真实词表，上传测试论文并检查每个页面）
python tests/e2e_smoke.py
# 预期：全部通过
```

`tests/fixtures/sample_biology.txt` 与 `sample_biology.pdf` 是同一篇测试短文，
覆盖 DNA methylation、transcription factor、apoptosis、BRCA1 等术语；
实测结果：28 句、69 个术语（67 个词表命中、2 个词频兜底）、191 条共现边。

---

## 7. 与 V4 规格的差异说明（诚实声明）

1. **MeSH 数据源**：官方 `desc2025.xml` 从 NLM 直连不稳定时，可用 obo-db-ingest 的
   `mesh.obo`（内容同为 MeSH，CC0）生成词表；`tools/build_vocab.py` 两条路径都支持，
   产出口径一致（只收描述符，25–35 万行）。
2. **图谱渲染降级**：pyvis 是主路径；若 pyvis 不可用，`services/cooccurrence.py` 会用
   本地 `static/vendor/vis-network.min.js` 生成同样的交互图，仍然满足「断网可用」。
3. **图谱布局与规格的偏差（体验优先）**：V4 §7.10 建议用 `toggle_physics` 开力导向仿真，
   实测在节点少的自我中心图上会一直收敛不下来、整张图剧烈抖动，所以本实现改为：
   - 关闭物理仿真，用确定性布局：自我中心图 = 中心词 + 同心圆邻居；全篇图 = 按「度数 → 词频」
     分环的径向布局（不用 spring：共现图经常断开，spring 会把孤立节点甩成散落的小聚落）
   - 环半径由标签宽度决定，布局后再跑一轮确定性的「标签避让」，保证标签互不重叠
   - 标签超 18 字符截断（完整词在 tooltip），字体带半透明白色背景，压在连线上也能看清
   - 画布高度 100vh，铺满 iframe（原来 70vh 嵌在 70vh 的 iframe 里只占一半面积）
   - 节点点击用 `window.top` 整页跳转，保证面包屑/当前中心词随下钻更新
   - 缩放、拖拽、点击下钻、节点大小/颜色映射等交互不变
4. **未做（规格中也属可选/未来方向）**：术语—句子关联表（点边看原句）、PMI 归一化、
   高级图谱聚类/路径高亮、用户系统、OCR、多论文对比。
5. **已知局限**（规格 §2.6，答辩要主动讲）：
   - 释义是 ECDICT 词级对译，不是解释（`methylation → 甲基化`，不懂生物的人仍然不懂）；
   - 共现≠语义关系，图上一条线只表示「同句出现次数」；
   - 术语召回率受词表限制，新基因名等词表外术语只能靠词频兜底。
6. **历史遗留文件**：`legacy/` 下保留了 C 的 NiceGUI 原型与 D 的 JSON 版图谱实现，
   它们不参与运行，仅为保留小组工作记录；正式实现以 `routes/`、`services/`、`templates/` 为准。

---

## 8. 常见问题

| 现象 | 原因与处理 |
|---|---|
| 上传页顶部黄条「数据文件未就位」 | `data/stardict.db` 或 `data/vocab_mesh.txt` 缺失，按第 1 节补齐后重启 |
| 上传后进度页显示「处理失败：PDF 未抽取到有效文字…」 | 扫描版 PDF 不支持（无 OCR），请先 OCR 成文本型 PDF 或直接传 .txt |
| 上传报「文件超过 20MB 上限」 | 规格 P19 限制 20MB，请压缩或拆分 |
| `sqlite3.OperationalError: database is locked` | 并发写库冲突；本项目已加 `?timeout=15` 并把写入集中到 `db_ops`，若仍出现请确认没有同时跑两份程序 |
| 端口 5000 被占用 | 关掉旧进程，或改 `app.py` 里 `socketio.run(..., port=5001)` |
| 启动报 `ImportError: DLL load failed ... 应用程序控制策略已阻止此文件` | 某些 Windows 安全策略拦了 SQLAlchemy 的 8 个 `.pyd`；按 `docs/README_B.md` 第 11 节的做法改名即可绕过（纯 Python 实现功能一致） |
| 想重新开始 | 删除 `instance/termgraph.db` 与 `uploads/` 下文件，重启即可 |

---

## 9. 数据来源与许可

- **ECDICT**：https://github.com/skywind3000/ECDICT （MIT License）
- **MeSH**：U.S. National Library of Medicine，CC0 1.0
- 前端资源：Bootstrap 5.3.3（MIT）、Socket.IO 4.7.5（MIT）、vis-network 9.1.9（MIT）

## 10. 分工对照

| 角色 | 文件 | 状态 |
|---|---|---|
| A | `app.py`、`config.py`、`services/term_extractor.py`、`services/cooccurrence.py`、`routes/graph.py` | ✅ 本轮补齐 |
| B | `models/database.py`、`services/dictionary.py`、`services/vocab.py`、`services/db_ops.py`、`routes/paper.py`、`routes/search.py`、`tools/*` | ✅ 原实现已归位并接入 |
| C | `templates/*`、`static/css`、`static/js`、`static/vendor` | ✅ 本轮补齐（NiceGUI 原型移入 `legacy/`） |
| D | `routes/upload.py`、进度页、`static/js/progress.js`、测试 | ✅ 本轮补齐 |
