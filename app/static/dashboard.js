/* 控制台逻辑：账号卡片 + 打卡记录 + 添加/编辑弹窗 */
(function () {
  'use strict';

  var state = { me: null, accounts: [], logs: [], dorms: [], editingId: null };

  function $(sel) { return document.querySelector(sel); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(path, options) {
    options = options || {};
    if (options.body && typeof options.body !== 'string') {
      options.body = JSON.stringify(options.body);
      options.headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
    }
    return fetch(path, options).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (res.status === 401) { location.href = '/login'; throw new Error('未登录'); }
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

  function todayStr() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' +
      String(d.getDate()).padStart(2, '0');
  }

  function accountBadge(a) {
    if (a.has_location === false) return '<span class="badge idle">待设置位置</span>';
    if (!a.enabled) return '<span class="badge idle">已停用</span>';
    var last = a.last_log;
    if (last && last.day === todayStr() && (last.status === 'success' || last.status === 'skipped')) {
      return '<span class="badge ok">' + (last.status === 'skipped' ? '今日已打' : '今日成功') + '</span>';
    }
    if (last && last.status === 'failed') return '<span class="badge bad">上次失败</span>';
    return '<span class="badge idle">待打卡</span>';
  }

  function renderAccounts() {
    var wrap = $('#accounts');
    wrap.innerHTML = '';
    $('#emptyAccounts').hidden = state.accounts.length > 0;

    state.accounts.forEach(function (a) {
      var title = a.label ? esc(a.label) : ('学号 ' + esc(a.xh));
      var xh = a.label ? '<span class="acc-xh">' + esc(a.xh) + '</span>' : '';
      var typeName = a.dk_type === 'LX' ? '留校打卡' : '校内住宿打卡';
      var last = a.last_log;
      var lastTxt = last
        ? '最近：' + esc(last.time) + ' · ' + esc(last.status_label) + (last.message ? ' · ' + esc(last.message) : '')
        : '还没有打卡记录';
      var timeTxt = a.punch_time_end
        ? ('每天 ' + esc(a.punch_time) + '–' + esc(a.punch_time_end) + ' 随机')
        : ('每天 ' + esc(a.punch_time));
      var tgtTxt = (a.enabled && a.target_time) ? (' · 今天约 ' + esc(String(a.target_time).slice(0, 5))) : '';

      var locTxt = a.has_location === false
        ? '还没设置打卡位置，点「编辑」选宿舍楼'
        : (a.address ? esc(a.address) : (Number(a.lat).toFixed(4) + ', ' + Number(a.lng).toFixed(4)));

      var card = document.createElement('article');
      card.className = 'account-card' + (a.enabled ? '' : ' off');
      card.innerHTML =
        '<div class="acc-top">' +
          '<div class="acc-name">' + title + xh + '</div>' + accountBadge(a) +
        '</div>' +
        '<div class="acc-meta">' + typeName + ' · ' + timeTxt + tgtTxt +
          ' · ' + locTxt + '</div>' +
        '<div class="acc-last">' + lastTxt + '</div>' +
        '<div class="acc-actions">' +
          '<button class="btn primary small" data-act="run" data-id="' + a.id + '">立即打卡</button>' +
          '<button class="btn small" data-act="verify" data-id="' + a.id + '">验证登录</button>' +
          '<button class="btn small" data-act="toggle" data-id="' + a.id + '">' + (a.enabled ? '停用' : '启用') + '</button>' +
          '<button class="btn small" data-act="edit" data-id="' + a.id + '">编辑</button>' +
          '<button class="btn danger small" data-act="del" data-id="' + a.id + '">删除</button>' +
        '</div>';
      wrap.appendChild(card);
    });
  }

  function renderLogs() {
    var tbody = $('#logsBody');
    tbody.innerHTML = '';
    var has = state.logs.length > 0;
    $('#logsWrap').hidden = !has;
    $('#emptyLogs').hidden = has;

    state.logs.forEach(function (l) {
      var tr = document.createElement('tr');
      var cls = l.status === 'success' ? 'ok' : (l.status === 'failed' ? 'bad' : 'muted');
      tr.innerHTML =
        '<td class="muted">' + esc(l.time) + '</td>' +
        '<td>' + esc(l.label || l.xh || '—') + '</td>' +
        '<td class="muted">' + (l.trigger === 'manual' ? '手动' : '自动') + '</td>' +
        '<td class="' + cls + '">' + esc(l.status_label) + '</td>' +
        '<td class="muted">' + esc(l.message || '') + '</td>';
      tbody.appendChild(tr);
    });
  }

  function loadAll() {
    return Promise.all([
      api('/api/me'),
      api('/api/accounts'),
      api('/api/logs?limit=50'),
      api('/api/dorms')
    ]).then(function (rs) {
      state.me = rs[0];
      state.accounts = rs[1].accounts || [];
      state.logs = rs[2].logs || [];
      state.dorms = rs[3].dorms || [];
      fillDorms();

      $('#appName').textContent = state.me.app_name || '安心打卡';
      $('#meEmail').textContent = state.me.email;
      $('#adminLink').hidden = !state.me.is_admin;
      $('#mockBanner').hidden = !state.me.mock;
      $('#notifyChk').checked = !!state.me.notify_punch;
      var notifyHint = $('#notifyHint');
      if (state.me.smtp_ok === false) {
        notifyHint.hidden = false;
        notifyHint.textContent = '（站点还没配置发信邮箱 SMTP，现在不会真的发邮件）';
      } else {
        notifyHint.hidden = true;
        notifyHint.textContent = '';
      }
      if ($('#f_punch_time')) $('#f_punch_time').value = state.me.default_punch_time || '21:00';

      renderAccounts();
      renderLogs();
    }).catch(function (err) {
      if (err.message !== '未登录') toast(err.message, 'err');
    });
  }

  // ------------------------------------------------------------ 宿舍楼下拉
  var DORM_AREA_ORDER = ['升华学生公寓', '南校区'];

  function fillDorms() {
    var sel = $('#f_dorm');
    var prev = sel.value;
    sel.innerHTML = '';
    var ph = document.createElement('option');
    ph.value = '';
    ph.textContent = '请选择宿舍楼…';
    sel.appendChild(ph);
    var groups = {};
    state.dorms.forEach(function (d) {
      var area = d.area || '其他';
      if (!groups[area]) groups[area] = [];
      groups[area].push(d);
    });
    var areas = Object.keys(groups).sort(function (a, b) {
      var ia = DORM_AREA_ORDER.indexOf(a), ib = DORM_AREA_ORDER.indexOf(b);
      if (ia < 0) ia = 99;
      if (ib < 0) ib = 99;
      return ia - ib;
    });
    areas.forEach(function (area) {
      var og = document.createElement('optgroup');
      og.label = area;
      groups[area].forEach(function (d) {
        var op = document.createElement('option');
        op.value = d.lat + ',' + d.lng;
        op.textContent = d.name;
        op.setAttribute('data-name', d.name);
        op.setAttribute('data-address', d.address || '');
        og.appendChild(op);
      });
      sel.appendChild(og);
    });
    sel.value = prev || '';
  }

  function applyDormSelection() {
    var sel = $('#f_dorm');
    var op = sel.options[sel.selectedIndex];
    if (!sel.value || !op) {
      $('#f_lat').value = '';
      $('#f_lng').value = '';
      return;
    }
    var parts = sel.value.split(',');
    $('#f_lat').value = parts[0];
    $('#f_lng').value = parts[1];
    var addr = op.getAttribute('data-address') || '';
    if (addr) $('#f_address').value = addr;
  }

  // ------------------------------------------------------------ 弹窗
  function openModal(account) {
    state.editingId = account ? account.id : null;
    $('#modalTitle').textContent = account ? '编辑账号' : '添加账号';
    $('#f_label').value = account ? account.label : '';
    $('#f_xh').value = account ? account.xh : '';
    $('#f_password').value = '';
    $('#f_password').placeholder = account ? '留空表示不改密码' : '统一身份认证密码';
    $('#f_dk_type').value = account ? account.dk_type : 'PA';
    $('#f_punch_time').value = account ? account.punch_time : (state.me && state.me.default_punch_time) || '21:00';
    $('#f_punch_time_end').value = account ? (account.punch_time_end || '') : '';
    $('#f_address').value = account ? account.address : '';

    // 宿舍楼下拉：编辑时优先对上已保存的楼栋，对不上就保留「当前已保存的位置」
    fillDorms();
    var dormSel = $('#f_dorm');
    var hasLoc = !!(account && account.has_location !== false);
    if (hasLoc) {
      var lat = Number(account.lat), lng = Number(account.lng);
      var matched = null;
      state.dorms.forEach(function (d) {
        if (matched) return;
        if (Math.abs(d.lat - lat) < 0.0002 && Math.abs(d.lng - lng) < 0.0002) {
          matched = d.lat + ',' + d.lng;
        }
      });
      if (matched) {
        dormSel.value = matched;
      } else {
        var cur = document.createElement('option');
        cur.value = lat + ',' + lng;
        cur.textContent = '当前已保存的位置（自定义）';
        cur.setAttribute('data-address', account.address || '');
        cur.setAttribute('data-custom', '1');
        dormSel.appendChild(cur);
        dormSel.value = cur.value;
      }
      $('#f_lat').value = account.lat;
      $('#f_lng').value = account.lng;
    } else {
      dormSel.value = '';
      $('#f_lat').value = '';
      $('#f_lng').value = '';
    }
    // 注册预建、还没填位置的账号：选好宿舍楼保存后直接启用
    $('#f_enabled').checked = account ? (account.has_location === false ? true : !!account.enabled) : true;
    $('#modalMask').hidden = false;
    $('#f_xh').focus();
  }

  function closeModal() {
    $('#modalMask').hidden = true;
    state.editingId = null;
  }

  function readForm() {
    return {
      label: $('#f_label').value.trim(),
      xh: $('#f_xh').value.trim(),
      password: $('#f_password').value,
      dk_type: $('#f_dk_type').value,
      lat: parseFloat($('#f_lat').value),
      lng: parseFloat($('#f_lng').value),
      address: $('#f_address').value.trim(),
      punch_time: $('#f_punch_time').value || '21:00',
      punch_time_end: $('#f_punch_time_end').value || '',
      enabled: $('#f_enabled').checked
    };
  }

  // ------------------------------------------------------------ 事件
  $('#addBtn').addEventListener('click', function () { openModal(null); });
  $('#f_dorm').addEventListener('change', applyDormSelection);
  $('#cancelBtn').addEventListener('click', closeModal);
  $('#modalMask').addEventListener('click', function (e) {
    if (e.target === $('#modalMask')) closeModal();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !$('#modalMask').hidden) closeModal();
  });

  $('#accountForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var data = readForm();
    if (!data.xh) { toast('请填学号', 'err'); return; }
    if (!state.editingId && !data.password) { toast('请填统一身份认证密码', 'err'); return; }
    if (!isFinite(data.lat) || !isFinite(data.lng)) { toast('请选择宿舍楼', 'err'); return; }

    var saveBtn = $('#saveBtn');
    saveBtn.disabled = true;
    var isEdit = !!state.editingId;
    var req = isEdit
      ? api('/api/accounts/' + state.editingId, { method: 'PUT', body: data })
      : api('/api/accounts', { method: 'POST', body: data });

    req.then(function () {
      closeModal();
      toast(isEdit ? '已保存' : '已添加', 'ok');
      return loadAll();
    }).catch(function (err) {
      toast(err.message, 'err');
    }).finally(function () {
      saveBtn.disabled = false;
    });
  });

  $('#accounts').addEventListener('click', function (e) {
    var btn = e.target.closest('button[data-act]');
    if (!btn) return;
    var act = btn.getAttribute('data-act');
    var id = Number(btn.getAttribute('data-id'));
    var acc = state.accounts.find(function (x) { return x.id === id; });
    if (!acc) return;

    if (act === 'run') {
      if (acc.has_location === false) { toast('这个账号还没设置打卡位置，先点「编辑」选宿舍楼', 'err'); return; }
      btn.disabled = true;
      btn.textContent = '打卡中…';
      api('/api/accounts/' + id + '/run', { method: 'POST' }).then(function (res) {
        var log = res.log || {};
        toast(log.status === 'success' ? '打卡成功' : (log.status_label || '完成') + (log.message ? '：' + log.message : ''),
          log.status === 'success' ? 'ok' : (log.status === 'failed' ? 'err' : ''));
        return loadAll();
      }).catch(function (err) {
        toast(err.message, 'err');
        btn.disabled = false;
        btn.textContent = '立即打卡';
      });
      return;
    }

    if (act === 'verify') {
      btn.disabled = true;
      btn.textContent = '验证中…';
      api('/api/accounts/' + id + '/verify', { method: 'POST' }).then(function (res) {
        var msg = res.message || (res.ok ? '登录成功' : '验证失败');
        var st = res.state || {};
        if (res.ok) {
          if (String(st.sfydk) === '1') msg += '，今天已经打过卡了';
          else if (st.kdk === false) msg += '，现在不能打卡：' + (st.bkyy || '未知原因');
          else if (st.kdk === true) {
            msg += '，现在可以打卡';
            if (res.canDk === true) msg += '，定位校验通过';
            else if (res.canDk === false) msg += '，定位校验未过：' + ((res.chk && res.chk.msg) || '不在范围');
            else if (res.chk && res.chk.error) msg += '，定位校验失败：' + res.chk.error;
          }
        }
        toast(msg, res.ok ? 'ok' : 'err');
      }).catch(function (err) {
        toast(err.message, 'err');
      }).finally(function () {
        btn.disabled = false;
        btn.textContent = '验证登录';
      });
      return;
    }

    if (act === 'edit') { openModal(acc); return; }

    if (act === 'del') {
      if (!confirm('确认删除「' + (acc.label || acc.xh) + '」？记录也会一起删掉。')) return;
      api('/api/accounts/' + id, { method: 'DELETE' }).then(function () {
        toast('已删除', 'ok');
        return loadAll();
      }).catch(function (err) { toast(err.message, 'err'); });
      return;
    }

    if (act === 'toggle') {
      if (!acc.enabled && acc.has_location === false) { toast('先点「编辑」设置打卡位置，再启用', 'err'); return; }
      var body = {
        label: acc.label, xh: acc.xh, password: '', dk_type: acc.dk_type,
        lat: acc.lat, lng: acc.lng, address: acc.address,
        punch_time: acc.punch_time, punch_time_end: acc.punch_time_end || '',
        enabled: !acc.enabled
      };
      api('/api/accounts/' + id, { method: 'PUT', body: body }).then(function () {
        toast(acc.enabled ? '已停用' : '已启用', 'ok');
        return loadAll();
      }).catch(function (err) { toast(err.message, 'err'); });
    }
  });

  $('#logoutBtn').addEventListener('click', function () {
    api('/api/auth/logout', { method: 'POST' }).then(function () {
      location.href = '/login';
    }).catch(function () { location.href = '/login'; });
  });

  $('#notifyChk').addEventListener('change', function () {
    var chk = $('#notifyChk');
    var want = chk.checked;
    chk.disabled = true;
    api('/api/me/prefs', { method: 'PUT', body: { notify_punch: want } }).then(function (res) {
      state.me.notify_punch = !!res.notify_punch;
      toast(res.notify_punch ? '已开启邮件通知' : '已关闭邮件通知', 'ok');
    }).catch(function (err) {
      chk.checked = !want;
      toast(err.message, 'err');
    }).finally(function () {
      chk.disabled = false;
    });
  });

  loadAll();
})();
