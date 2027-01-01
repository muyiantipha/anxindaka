/* 站长后台：全站概况 + 注册用户（含各自绑定的账号）+ 全部打卡记录 */
(function () {
  'use strict';

  var state = { me: null, data: null, logs: [] };

  function $(sel) { return document.querySelector(sel); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(path) {
    return fetch(path).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (res.status === 401) { location.href = '/login'; throw new Error('未登录'); }
        if (res.status === 403) throw new Error((data && data.detail) || '只有站长能看这个');
        if (!res.ok) {
          var detail = data && data.detail;
          if (typeof detail !== 'string') detail = '请求失败（' + res.status + '）';
          throw new Error(detail);
        }
        return data;
      });
    });
  }

  function toast(text, type) {
    var box = $('#toastBox');
    var el = document.createElement('div');
    el.className = 'toast ' + (type || '');
    el.textContent = text;
    box.appendChild(el);
    requestAnimationFrame(function () { el.classList.add('show'); });
    setTimeout(function () {
      el.classList.remove('show');
      setTimeout(function () { el.remove(); }, 250);
    }, 2600);
  }

  function pad(n) { return String(n).padStart(2, '0'); }

  function fmtTs(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' +
      pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  function accountBadge(a) {
    if (a.has_location === false) return '<span class="badge idle">待设置位置</span>';
    if (!a.enabled) return '<span class="badge idle">已停用</span>';
    var last = a.last_log;
    if (last && state.data && last.day === state.data.day &&
        (last.status === 'success' || last.status === 'skipped')) {
      return '<span class="badge ok">' + (last.status === 'skipped' ? '今日已打' : '今日成功') + '</span>';
    }
    if (last && last.status === 'failed') return '<span class="badge bad">上次失败</span>';
    return '<span class="badge idle">待打卡</span>';
  }

  function renderStats() {
    var d = state.data;
    var s = d.stats || {};
    var sys = d.system || {};
    $('#daySub').textContent = '数据日期 ' + d.day + '（北京时间）';
    $('#smtpWarn').hidden = sys.smtp_ok !== false;
    $('#mockWarn').hidden = !sys.mock;

    $('#stUsers').textContent = s.user_count;
    $('#stUsersSub').textContent = s.limit
      ? ('注册上限 ' + s.limit + ' 人 · 还剩 ' + s.left + ' 个名额')
      : '未设注册上限';

    $('#stEnabled').textContent = s.enabled_count;
    $('#stAccountsSub').textContent = '共托管 ' + s.account_count + ' 个账号';

    $('#stDone').textContent = s.today_done;
    $('#stDoneSub').textContent = '启用的账号里今天已打成功';

    var failEl = $('#stFailed');
    failEl.textContent = s.today_failed;
    failEl.className = 'stat-num' + (s.today_failed > 0 ? ' bad' : '');
    $('#stPendingSub').textContent = '还有 ' + s.today_pending + ' 个未到点 / 待打卡';
  }

  function renderUsers() {
    var wrap = $('#users');
    wrap.innerHTML = '';
    var users = (state.data && state.data.users) || [];
    $('#emptyUsers').hidden = users.length > 0;
    $('#usersSub').textContent = '共 ' + users.length + ' 个注册用户（按注册先后排序）';

    users.forEach(function (u) {
      var card = document.createElement('article');
      card.className = 'admin-user';

      var head =
        '<div class="au-head">' +
          '<div class="au-who">' +
            '<span class="au-email">' + esc(u.email) + '</span>' +
            (u.is_admin ? '<span class="au-tag">站长</span>' : '') +
          '</div>' +
          '<div class="au-meta">注册：' + esc(fmtTs(u.created_at)) +
            ' · 最近登录：' + esc(fmtTs(u.last_login_at)) +
            ' · 绑定账号 ' + (u.accounts || []).length + ' 个</div>' +
        '</div>';

      var body;
      if (!u.accounts || !u.accounts.length) {
        body = '<div class="au-none">还没有绑定打卡账号</div>';
      } else {
        var rows = '';
        u.accounts.forEach(function (a) {
          var name = (a.label ? esc(a.label) + ' <span class="acc-xh">' + esc(a.xh) + '</span>' : esc(a.xh));
          var typeName = a.dk_type === 'LX' ? '留校打卡' : '校内住宿打卡';
          var timeTxt = a.punch_time_end
            ? ('每天 ' + esc(a.punch_time) + '–' + esc(a.punch_time_end) + ' 随机')
            : ('每天 ' + esc(a.punch_time));
          if (a.enabled && a.target_time) timeTxt += '<br><span class="muted">今天约 ' + esc(String(a.target_time).slice(0, 5)) + '</span>';
          var locTxt = a.has_location === false
            ? '<span class="muted">还没设置打卡位置</span>'
            : esc(a.address || (Number(a.lat).toFixed(4) + ', ' + Number(a.lng).toFixed(4)));
          var last = a.last_log;
          var lastTxt = last
            ? esc(last.time) + ' · ' + esc(last.status_label) + (last.message ? ' · ' + esc(last.message) : '')
            : '<span class="muted">还没有打卡记录</span>';
          rows +=
            '<tr>' +
              '<td>' + name + '<br><span class="muted">' + typeName + '</span></td>' +
              '<td>' + accountBadge(a) + '</td>' +
              '<td>' + timeTxt + '</td>' +
              '<td>' + locTxt + '</td>' +
              '<td>' + lastTxt + '</td>' +
            '</tr>';
        });
        body =
          '<div class="tablewrap flat">' +
            '<table>' +
              '<thead><tr><th>账号</th><th>状态</th><th>打卡时间</th><th>打卡地点</th><th>最近打卡</th></tr></thead>' +
              '<tbody>' + rows + '</tbody>' +
            '</table>' +
          '</div>';
      }

      card.innerHTML = head + body;
      wrap.appendChild(card);
    });
  }

  function renderLogs() {
    var tbody = $('#logsBody');
    tbody.innerHTML = '';
    var logs = state.logs || [];
    var has = logs.length > 0;
    $('#logsWrap').hidden = !has;
    $('#emptyLogs').hidden = has;

    logs.forEach(function (l) {
      var tr = document.createElement('tr');
      var cls = l.status === 'success' ? 'ok' : (l.status === 'failed' ? 'bad' : 'muted');
      tr.innerHTML =
        '<td class="muted">' + esc(l.time) + '</td>' +
        '<td>' + esc(l.email || '—') + '</td>' +
        '<td>' + esc(l.label || l.xh || '—') + '</td>' +
        '<td class="muted">' + (l.trigger === 'manual' ? '手动' : '自动') + '</td>' +
        '<td class="' + cls + '">' + esc(l.status_label) + '</td>' +
        '<td class="muted">' + esc(l.message || '') + '</td>';
      tbody.appendChild(tr);
    });
  }

  var inflight = null;

  function loadAll(silent) {
    if (inflight) return inflight;
    inflight = Promise.all([
      api('/api/me'),
      api('/api/admin/users'),
      api('/api/admin/logs?limit=100')
    ]).then(function (rs) {
      state.me = rs[0];
      state.data = rs[1];
      state.logs = rs[2].logs || [];
      $('#appName').textContent = state.me.app_name || '安心打卡';
      $('#meEmail').textContent = state.me.email;
      renderStats();
      renderUsers();
      renderLogs();
      if (!silent) toast('已刷新', 'ok');
    }).catch(function (err) {
      if (err.message !== '未登录') toast(err.message, 'err');
    }).finally(function () {
      inflight = null;
    });
    return inflight;
  }

  $('#refreshBtn').addEventListener('click', function () {
    var btn = $('#refreshBtn');
    btn.disabled = true;
    loadAll(false).finally(function () { btn.disabled = false; });
  });

  $('#logoutBtn').addEventListener('click', function () {
    fetch('/api/auth/logout', { method: 'POST' }).finally(function () {
      location.href = '/login';
    });
  });

  loadAll(true);
  // 页面在后台时不再每 60 秒拉一遍（省流量、也省得站长挂着页一直占服务器）；切回来立刻刷新一次
  setInterval(function () {
    if (document.visibilityState === 'visible') loadAll(true);
  }, 60000);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') loadAll(true);
  });
})();
