/* 词典页页内过滤（V4 §9.3：输入即过滤，防抖 300ms，走服务端 /api/paper/<id>/terms） */
(function () {
  var input = document.getElementById('termSearch');
  if (!input) return;

  var tbody = document.getElementById('termBody');
  var info = document.getElementById('filterInfo');
  var apiUrl = input.dataset.apiUrl;
  var graphBase = input.dataset.graphBase;
  var timer = null;
  var requestSeq = 0;

  function buildRow(item) {
    var tr = document.createElement('tr');

    var termCell = document.createElement('td');
    var link = document.createElement('a');
    link.className = 'term-link';
    link.href = graphBase + '/' + item.id;
    link.textContent = item.surface || item.word;
    termCell.appendChild(link);

    var zhCell = document.createElement('td');
    zhCell.textContent = item.definition_zh || '—';

    var enCell = document.createElement('td');
    enCell.className = 'definition-en';
    enCell.textContent = item.definition_en || '—';

    var freqCell = document.createElement('td');
    freqCell.className = 'fw-semibold';
    freqCell.textContent = item.frequency;

    var ctxCell = document.createElement('td');
    ctxCell.className = 'context-cell';
    var context = item.context_sentence || '';
    ctxCell.title = context;
    ctxCell.textContent = context.length > 120 ? context.slice(0, 120) + '…' : context;

    var graphCell = document.createElement('td');
    var button = document.createElement('a');
    button.className = 'btn btn-sm btn-outline-secondary';
    button.href = graphBase + '/' + item.id;
    button.textContent = '看图';
    graphCell.appendChild(button);

    tr.append(termCell, zhCell, enCell, freqCell, ctxCell, graphCell);
    return tr;
  }

  function renderEmpty(message) {
    tbody.innerHTML = '';
    var tr = document.createElement('tr');
    var td = document.createElement('td');
    td.colSpan = 6;
    td.className = 'text-center text-muted py-4';
    td.textContent = message;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  function render(data) {
    tbody.innerHTML = '';
    if (!data || !data.items || !data.items.length) {
      renderEmpty('没有匹配的术语');
    } else {
      data.items.forEach(function (item) { tbody.appendChild(buildRow(item)); });
    }
    if (info) {
      info.textContent = '共 ' + (data ? data.total : 0) + ' 条结果' +
        (data && data.truncated ? '（仅显示前 ' + data.items.length + ' 条）' : '');
    }
  }

  function doSearch() {
    var keyword = input.value.trim();
    if (!keyword) {
      // 清空关键词时回到无过滤的词典页
      window.location.href = window.location.pathname;
      return;
    }
    var seq = ++requestSeq;
    fetch(apiUrl + '?q=' + encodeURIComponent(keyword), {
      headers: { 'Accept': 'application/json' },
      cache: 'no-store'
    })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        if (seq !== requestSeq) return;   // 只认最后一次请求，避免乱序
        render(data);
      })
      .catch(function () { renderEmpty('过滤请求失败，请刷新重试'); });
  }

  input.addEventListener('input', function () {
    clearTimeout(timer);
    timer = setTimeout(doSearch, 300);
  });
})();
