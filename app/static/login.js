/* 登录页逻辑：邮箱 + 6 位验证码；新邮箱注册时还要填学号 + 统一身份认证密码（后端真实登录验证） */
(function () {
  var emailEl = document.getElementById('email');
  var codeEl = document.getElementById('code');
  var sendBtn = document.getElementById('sendBtn');
  var loginBtn = document.getElementById('loginBtn');
  var msgEl = document.getElementById('msg');
  var xhEl = document.getElementById('xh');
  var pwdEl = document.getElementById('pwd');
  var regBox = document.getElementById('regBox');
  var regHint = document.getElementById('regHint');
  var countdown = 0;
  var timer = null;

  // 最近一次预检结果：null=还没查，true=新邮箱需注册，false=老用户直接登录
  var needsRegister = null;
  var checkedEmail = '';
  var debounceTimer = null;

  function showMsg(text, cls) {
    msgEl.textContent = text || '';
    msgEl.className = 'msg' + (cls ? ' ' + cls : '');
  }

  function showRegHint(text, cls) {
    regHint.textContent = text || '';
    regHint.className = 'msg' + (cls ? ' ' + cls : '');
  }

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) {
          var detail = data && data.detail;
          if (typeof detail !== 'string') detail = '请求失败（' + res.status + '）';
          throw new Error(detail);
        }
        return data;
      });
    });
  }

  function precheck() {
    var email = (emailEl.value || '').trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      needsRegister = null;
      checkedEmail = '';
      regBox.hidden = true;
      showRegHint('');
      return;
    }
    if (email === checkedEmail) return;
    checkedEmail = email;
    fetch('/api/auth/precheck', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: email })
    }).then(function (res) { return res.json(); }).then(function (d) {
      if (email !== (emailEl.value || '').trim()) return; // 邮箱又改了，丢弃过期结果
      if (d.exists) {
        needsRegister = false;
        regBox.hidden = true;
        showRegHint('');
      } else if (!d.can_register) {
        needsRegister = true;
        regBox.hidden = true;
        showRegHint(d.reason || '这个邮箱现在不能注册', 'err');
      } else {
        needsRegister = true;
        regBox.hidden = false;
        var left = (d.left == null) ? '' : ('（还剩 ' + d.left + ' 个注册名额）');
        showRegHint('新邮箱注册：需要先验证学号和统一身份认证密码，正确才会注册' + left, '');
      }
    }).catch(function () {});
  }

  emailEl.addEventListener('blur', precheck);
  emailEl.addEventListener('input', function () {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(precheck, 500);
  });

  function startCountdown(sec) {
    countdown = sec;
    sendBtn.disabled = true;
    sendBtn.textContent = countdown + ' 秒';
    clearInterval(timer);
    timer = setInterval(function () {
      countdown -= 1;
      if (countdown <= 0) {
        clearInterval(timer);
        sendBtn.disabled = false;
        sendBtn.textContent = '获取验证码';
      } else {
        sendBtn.textContent = countdown + ' 秒';
      }
    }, 1000);
  }

  sendBtn.addEventListener('click', function () {
    var email = (emailEl.value || '').trim();
    if (!email) { showMsg('先填邮箱', 'err'); emailEl.focus(); return; }
    sendBtn.disabled = true;
    post('/api/auth/send-code', { email: email }).then(function (data) {
      if (data.dev_code) {
        // 没配 SMTP 的演示模式：验证码直接给到页面上
        codeEl.value = data.dev_code;
        showMsg('未配置邮件服务，验证码已直接填好：' + data.dev_code, 'ok');
      } else {
        showMsg('验证码已发送，请查收邮箱（10 分钟内有效）', 'ok');
      }
      startCountdown(60);
      precheck();
    }).catch(function (err) {
      showMsg(err.message, 'err');
      sendBtn.disabled = false;
    });
  });

  loginBtn.addEventListener('click', function () {
    var email = (emailEl.value || '').trim();
    var code = (codeEl.value || '').trim();
    if (!email) { showMsg('先填邮箱', 'err'); return; }
    if (!/^\d{6}$/.test(code)) { showMsg('验证码是 6 位数字', 'err'); return; }
    var body = { email: email, code: code };
    if (needsRegister === true || (needsRegister === null && !regBox.hidden)) {
      var xh = (xhEl.value || '').trim();
      var pwd = pwdEl.value || '';
      if (!xh) { showMsg('新邮箱注册：先填学号', 'err'); xhEl.focus(); return; }
      if (!pwd) { showMsg('新邮箱注册：先填统一身份认证密码', 'err'); pwdEl.focus(); return; }
      body.xh = xh;
      body.password = pwd;
    }
    loginBtn.disabled = true;
    post('/api/auth/login', body).then(function (data) {
      loginBtn.textContent = data && data.registered ? '注册成功，正在进入…' : '登录成功，正在进入…';
      location.href = '/dashboard';
    }).catch(function (err) {
      showMsg(err.message, 'err');
      loginBtn.disabled = false;
    });
  });

  codeEl.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') loginBtn.click();
  });
  pwdEl.addEventListener('keydown', function (e) {
    if (e.key === 'Enter') loginBtn.click();
  });
})();
