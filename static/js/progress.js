/* 进度页交互（V4 §8.2 / §8.3）。
 *
 * 两路合唱：
 *   1) SocketIO 事件 upload_progress —— 实时刷新（事件载荷固定四字段）
 *   2) 每 1 秒轮询 /api/paper/<id>/status —— 断网重连/事件丢失时的兜底
 * 收到 done 停轮询并 0.5 秒后跳词典页；failed 显示原因 + 重新处理按钮。
 */
function initProgressPage(card) {
  if (!card) return;

  var paperId = parseInt(card.dataset.paperId, 10);
  var statusUrl = card.dataset.statusUrl;
  var detailUrl = card.dataset.detailUrl;
  var retryUrl = card.dataset.retryUrl;

  var bar = document.getElementById('progressBar');
  var pctText = document.getElementById('pctText');
  var stageText = document.getElementById('stageText');
  var messageText = document.getElementById('messageText');
  var errorBox = document.getElementById('errorBox');
  var errorText = document.getElementById('errorText');
  var retryBtn = document.getElementById('retryBtn');

  var finished = false;
  var pollTimer = null;
  var socket = null;

  function setProgress(progress, message) {
    var value = Math.max(0, Math.min(100, parseInt(progress, 10) || 0));
    if (bar) {
      bar.style.width = value + '%';
      bar.textContent = value + '%';
      bar.parentElement.setAttribute('aria-valuenow', String(value));
    }
    if (pctText) pctText.textContent = value + '%';
    if (message && messageText) messageText.textContent = message;
    if (message && stageText) stageText.textContent = message;
  }

  function goDetail() {
    finished = true;
    if (pollTimer) clearInterval(pollTimer);
    setTimeout(function () { window.location.href = detailUrl; }, 500);
  }

  function showFailure(reason) {
    finished = true;
    if (pollTimer) clearInterval(pollTimer);
    if (errorBox) errorBox.hidden = false;
    if (errorText) errorText.textContent = reason || '未知原因';
    if (bar) {
      bar.classList.remove('progress-bar-striped', 'progress-bar-animated');
      bar.classList.add('bg-danger');
    }
  }

  function apply(payload) {
    if (!payload || payload.ok === false) return;
    if (payload.paper_id !== undefined && parseInt(payload.paper_id, 10) !== paperId) return;
    setProgress(payload.progress, payload.message);
    if (payload.status === 'done') { goDetail(); return; }
    if (payload.status === 'failed') { showFailure(payload.error_message || payload.message); }
  }

  function poll() {
    if (finished) return;
    fetch(statusUrl, { headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (response) { return response.json(); })
      .then(apply)
      .catch(function () { /* 断网时静默，下一轮再试 */ });
  }

  // 初始状态直接按页面渲染值走（避免打开就闪）
  var initialStatus = card.dataset.initialStatus;
  var initialProgress = parseInt(card.dataset.initialProgress, 10) || 0;
  setProgress(initialProgress, null);
  if (initialStatus === 'done') { goDetail(); return; }
  if (initialStatus === 'failed') { showFailure('处理失败，请查看详情'); return; }

  pollTimer = setInterval(poll, 1000);
  poll();

  // SocketIO 实时通道：拿不到就只靠轮询，不影响功能
  if (typeof io === 'function') {
    try {
      socket = io({ transports: ['websocket', 'polling'] });
      socket.on('upload_progress', function (payload) { apply(payload); });
    } catch (err) { socket = null; }
  }

  if (retryBtn) {
    retryBtn.addEventListener('click', function () {
      retryBtn.disabled = true;
      retryBtn.textContent = '正在重新处理…';
      fetch(retryUrl, { method: 'POST', headers: { 'Accept': 'application/json' } })
        .then(function (response) { return response.json(); })
        .then(function (payload) {
          if (payload.ok) {
            window.location.reload();
            return;
          }
          retryBtn.disabled = false;
          retryBtn.textContent = '重新处理';
          showFailure(payload.error || '重新处理失败');
        })
        .catch(function () {
          retryBtn.disabled = false;
          retryBtn.textContent = '重新处理';
          showFailure('网络错误，请刷新后重试');
        });
    });
  }
}
