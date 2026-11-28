/* 上传页交互（D：上传链路）。
 * 校验 -> FormData POST /upload -> 成功后跳进度页；失败在表单内红字提示，不跳页（§9.1）。
 */
(function () {
  var form = document.getElementById('uploadForm');
  if (!form) return;

  var titleInput = document.getElementById('title');
  var fileInput = document.getElementById('fileInput');
  var submitBtn = document.getElementById('submitBtn');
  var errorBox = document.getElementById('errorBox');
  var pickedFile = document.getElementById('pickedFile');
  var maxBytes = 20 * 1024 * 1024;

  var sizeHint = fileInput && fileInput.getAttribute('data-max-size');
  if (sizeHint) { maxBytes = parseInt(sizeHint, 10) * 1024 * 1024; }

  function showError(message) {
    errorBox.hidden = false;
    errorBox.textContent = message;
  }
  function clearError() {
    errorBox.hidden = true;
    errorBox.textContent = '';
  }

  if (fileInput) {
    fileInput.addEventListener('change', function () {
      clearError();
      if (!fileInput.files || !fileInput.files.length) {
        pickedFile.hidden = true;
        return;
      }
      var file = fileInput.files[0];
      var name = file.name.toLowerCase();
      if (!(name.endsWith('.txt') || name.endsWith('.pdf'))) {
        showError('只支持 .txt 或 .pdf 文件');
        fileInput.value = '';
        pickedFile.hidden = true;
        return;
      }
      if (file.size > maxBytes) {
        showError('文件超过 ' + Math.round(maxBytes / 1024 / 1024) + 'MB 上限');
        fileInput.value = '';
        pickedFile.hidden = true;
        return;
      }
      pickedFile.hidden = false;
      pickedFile.textContent = '已选择：' + file.name + '（' + (file.size / 1024 / 1024).toFixed(2) + ' MB）';
    });
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    clearError();

    if (!titleInput.value.trim()) {
      showError('请填写文献标题');
      titleInput.focus();
      return;
    }
    if (!fileInput.files || !fileInput.files.length) {
      showError('请选择要上传的文件');
      return;
    }

    submitBtn.disabled = true;
    var originalText = submitBtn.textContent;
    submitBtn.textContent = '正在上传…';

    var data = new FormData();
    data.append('title', titleInput.value.trim());
    var category = document.getElementById('category');
    data.append('category', category ? category.value : '未分类');
    data.append('file', fileInput.files[0]);

    fetch(form.action, {
      method: 'POST',
      body: data,
      headers: { 'Accept': 'application/json' }
    })
      .then(function (response) {
        return response.json().catch(function () {
          return { ok: false, error: '服务器返回了无法解析的响应（HTTP ' + response.status + '）' };
        });
      })
      .then(function (payload) {
        if (payload.ok && payload.redirect) {
          window.location.href = payload.redirect;
          return;
        }
        showError(payload.error || '上传失败，请重试');
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
      })
      .catch(function () {
        showError('网络错误，请检查本地服务是否还在运行');
        submitBtn.disabled = false;
        submitBtn.textContent = originalText;
      });
  });
})();
