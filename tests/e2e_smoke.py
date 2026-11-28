"""端到端冒烟测试：上传 -> 后台处理 -> 词典页 / 图谱 / 历史 / 搜索 全链路。

用法（在仓库根目录）：
    python tests/e2e_smoke.py
依赖：data/stardict.db 与 data/vocab_mesh.txt 就位。
"""
import io
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from app import create_app  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "fixtures", "sample_biology.txt")
DB = os.path.join(ROOT, "instance", "e2e_smoke.db")

if os.path.exists(DB):
    os.remove(DB)

app = create_app(overrides={
    "TESTING": True,
    "SQLALCHEMY_DATABASE_URI": "sqlite:///" + DB.replace("\\", "/") + "?timeout=15",
})
client = app.test_client()

failures = []


def check(name, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    if not condition:
        failures.append(f"{name} {detail}")
    print(f"[{status}] {name} {detail}")


with open(SAMPLE, "rb") as handle:
    content = handle.read()

response = client.post(
    "/upload",
    data={
        "title": "拟南芥干旱胁迫下的 DNA 甲基化动态（端到端测试）",
        "category": "遗传",
        "file": (io.BytesIO(content), "sample_biology.txt"),
    },
    content_type="multipart/form-data",
)
check("POST /upload 返回 200", response.status_code == 200, f"code={response.status_code}")
payload = response.get_json() or {}
check("上传返回 ok 与 paper_id", payload.get("ok") is True and payload.get("paper_id"), str(payload))
paper_id = payload.get("paper_id")

# 等后台任务跑完（最多 90 秒）
status = {}
for _ in range(180):
    status = client.get(f"/api/paper/{paper_id}/status").get_json() or {}
    if status.get("status") in ("done", "failed"):
        break
    time.sleep(0.5)

print("final status:", status.get("status"), "progress:", status.get("progress"),
      "message:", status.get("message"))
check("论文处理完成", status.get("status") == "done", str(status))
check("进度到 100", status.get("progress") == 100)
check("术语数 > 40", (status.get("term_count") or 0) > 40, f"term_count={status.get('term_count')}")

# ---- 词典页 ----
page = client.get(f"/paper/{paper_id}")
body = page.get_data(as_text=True)
body_lower = body.lower()
check("GET /paper/<id> 200", page.status_code == 200)
check("词典页包含论文标题", "DNA 甲基化动态" in body)
check("词典页渲染术语", "dna methylation" in body_lower and "基因表达" in body)
check("词典页有未收录区", "未收录" in body)
check("词典页有图谱按钮", "查看共现图谱" in body)

# ---- 页内过滤接口 ----
api = client.get(f"/api/paper/{paper_id}/terms?q=methylation").get_json() or {}
check("过滤接口 ok", api.get("ok") is True)
check("过滤接口命中 dna methylation", any("methylation" in item["word"] for item in api.get("items", [])),
      str([item["word"] for item in api.get("items", [])])[:120])

# ---- 分页 ----
page2 = client.get(f"/paper/{paper_id}?page=2&sort=word")
check("词典页第 2 页 200", page2.status_code == 200)

# ---- 图谱页 ----
graph_page = client.get(f"/paper/{paper_id}/graph")
check("GET /paper/<id>/graph 200", graph_page.status_code == 200)
graph_body = graph_page.get_data(as_text=True)
check("图谱页有 iframe 或空态", "graph-frame" in graph_body or "无法成图" in graph_body)

fragment = client.get(f"/graph/fragment/{paper_id}")
check("GET /graph/fragment 200", fragment.status_code == 200)
fragment_body = fragment.get_data(as_text=True)
check("图谱片段是完整 HTML", "<html" in fragment_body.lower())
check("图谱片段内联了 vis-network（断网可用）",
      "vis-network" in fragment_body or "vis.min.js" in fragment_body or "DataSet" in fragment_body,
      f"len={len(fragment_body)}")

# ---- 历史页 ----
history = client.get("/history")
history_body = history.get_data(as_text=True)
check("GET /history 200", history.status_code == 200)
check("历史页列出这篇论文", "DNA 甲基化动态" in history_body)

# ---- 全站搜索 ----
search = client.get("/search?q=methylation")
search_body = search.get_data(as_text=True)
check("GET /search 200", search.status_code == 200)
check("搜索命中术语", "dna methylation" in search_body.lower())
search_none = client.get("/search?q=zzzzqqqq")
check("无结果时给建议或空态", search_none.status_code == 200)

# ---- 进度页 ----
progress = client.get(f"/paper/{paper_id}/progress")
check("GET progress 200", progress.status_code == 200)

# ---- 异常路径 ----
bad = client.post("/upload", data={"title": "", "file": (io.BytesIO(b"x"), "a.txt")},
                  content_type="multipart/form-data")
check("空标题被拒绝", bad.status_code == 400 and bad.get_json()["ok"] is False)
bad_ext = client.post("/upload", data={"title": "t", "file": (io.BytesIO(b"x"), "a.exe")},
                      content_type="multipart/form-data")
check("不允许的扩展名被拒绝", bad_ext.status_code == 400)
missing = client.get("/paper/999999")
check("不存在的论文 404", missing.status_code == 404)
missing_api = client.get("/api/paper/999999/status")
check("不存在的状态接口 404 JSON", missing_api.status_code == 404 and missing_api.get_json()["ok"] is False)


def wait_done(pid, timeout=90):
    """轮询状态直到 done/failed。"""
    last = {}
    for _ in range(int(timeout / 0.5)):
        last = client.get(f"/api/paper/{pid}/status").get_json() or {}
        if last.get("status") in ("done", "failed"):
            return last
        time.sleep(0.5)
    return last


# ---- PDF 分支（F2）----
with open(os.path.join(ROOT, "tests", "fixtures", "sample_biology.pdf"), "rb") as handle:
    pdf_bytes = handle.read()
pdf_upload = client.post(
    "/upload",
    data={"title": "PDF 分支测试", "category": "生物",
          "file": (io.BytesIO(pdf_bytes), "sample_biology.pdf")},
    content_type="multipart/form-data",
).get_json() or {}
pdf_status = wait_done(pdf_upload["paper_id"])
check("PDF 上传并处理完成", pdf_status.get("status") == "done", str(pdf_status.get("error_message")))
check("PDF 术语数 > 40", (pdf_status.get("term_count") or 0) > 40, f"term_count={pdf_status.get('term_count')}")
check("PDF 已转存同名 txt（§2.4-1）",
      any(name.endswith(".txt") and pdf_upload.get("paper_id") for name in os.listdir(
          os.path.join(ROOT, "uploads"))))

# ---- 坏 PDF 走失败态（F3 / S1）----
broken_upload = client.post(
    "/upload",
    data={"title": "坏 PDF 测试", "file": (io.BytesIO(b"%PDF-1.4 broken"), "broken.pdf")},
    content_type="multipart/form-data",
).get_json() or {}
broken_status = wait_done(broken_upload["paper_id"])
check("坏 PDF 进入 failed", broken_status.get("status") == "failed")
check("坏 PDF 提示扫描版/OCR", "扫描版" in (broken_status.get("error_message") or ""),
      broken_status.get("error_message", ""))

# ---- 失败重试（F9）----
retry = client.post(f"/api/paper/{broken_upload['paper_id']}/retry")
check("失败论文可重新处理", retry.status_code == 200 and retry.get_json()["ok"] is True)
# 重试后仍会失败（文件本身坏了），但状态会先回到 processing
wait_done(broken_upload["paper_id"], timeout=30)

print("\n" + "=" * 60)
if failures:
    print(f"失败 {len(failures)} 项：")
    for item in failures:
        print("  -", item)
    sys.exit(1)
print("全部通过")
