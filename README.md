# 安心打卡 · 智慧学工自动平安打卡小站

仿 `dk.barkure.cn`（妙妙道具）做的自用小站：**邮箱验证码登录 → 托管学工账号 → 每天到点自动打「平安打卡」→ 看打卡记录**。
面向小范围几个同学使用，不做开放注册。

> 现状：**真实打卡模式**（2026-12-31 起默认 `PUNCH_MODE=real`）。「立即打卡 / 定时打卡」会真的登录智慧学工提交「平安打卡」；
> 账号卡片上的「验证登录」可以只测学号/密码能不能登进智慧学工，顺带查今天还能不能打、当前坐标在不在考勤范围。
> 想回演示模式就在环境变量里设 `PUNCH_MODE=mock`。

## 快速启动（Windows）

双击 `start.bat`（第一次会自动建 `.venv` 并装依赖），然后浏览器打开：

    http://127.0.0.1:8787

或手动：

```powershell
cd E:\项目\智慧学工打卡
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8787
```

第一次打开会跳到 `/login`：填邮箱 → 点「获取验证码」（没配 SMTP 时会直接把 6 位验证码填进输入框）→ 登录。
**新邮箱 = 注册**：页面会多出学号、统一身份认证密码两栏，后端会真的登录一次智慧学工验证，学号密码正确才创建用户和托管账号（位置还没填，先停用）；注册人数有上限（`REGISTER_LIMIT`，默认 50），满了之后新邮箱不能再注册，老用户照常登录。
老用户登录后可以在控制台点「添加账号」再加账号（同样要求学号密码先验证通过；学号不能重复绑定），新注册用户点卡片上的「编辑」，在「打卡宿舍楼（中南大学麓南校区）」下拉框里选自己住的宿舍楼保存即可启用（楼栋清单与坐标见 `app/dorms.py`，`/api/dorms` 可查；不用再手填经纬度）。打卡时间段示例：开始–结束（如 20:05–20:55，只填开始时间就是准点）。

## 功能

- 邮箱 + 6 位验证码登录（登录/注册合一）；注册需验证正确的学号 + 统一身份认证密码（后端真实登录一次智慧学工），学号重复绑定会被拒
- 注册上限 `REGISTER_LIMIT`（默认 50 人，0 = 不限）；添加/改学号密码时同样先验证再保存
- 托管多个学工账号（学号 + 密码，密码用 Fernet 加密后存 SQLite，接口不回传明文）
- 每张账号卡片：今日状态、打卡类型、打卡时间段、今天抽到的随机时刻、坐标、最近一次结果
- 每天到点自动打卡：在设定的时间段内按「账号+日期」随机抽一个精确到秒的时刻（同一天不变、跨天重抽；只填开始时间就不随机、准点打）
- 打卡坐标在账号基点的 100 米圆内随机抖一个点，先做定位校验，抖点没过就退回基点
- 后台每 30 秒检查一次；当天失败最多重试 3 次，间隔 ≥5 分钟；多个账号同一时刻到点时并发打卡（`PUNCH_CONCURRENCY`，默认 4，同一账号永远串行）
- **自动打卡结果邮件通知**：配好发信邮箱后，自动打卡成功、或当天 3 次自动重试都失败时给用户发邮件提醒；控制台上可以按人开关（默认开）
- 「立即打卡」手动触发
- 「验证登录」只验证学号/密码能否登进智慧学工（顺带查今天能不能打卡），不提交打卡
- 打卡记录：时间 / 账号 / 手动或自动 / 结果 / 说明
- **站长后台 `/admin`**：站长登录后控制台右上角有「用户管理」入口，一页看全站注册用户（邮箱、注册时间、最近登录）、每个用户绑定的账号（学号、是否设置位置、是否启用、打卡时间段、最近打卡）以及全站最近的打卡记录；概览里还有注册名额、今日已打卡/失败/待打卡数。默认最早注册的邮箱（建站人）是站长，可用 `ADMIN_EMAILS` 指定别的邮箱
- 演示模式提示条（只在 `PUNCH_MODE=mock` 时出现）；站长后台在未配 SMTP / 处于演示模式时也会给出警告横幅
- 性能与清理：接口响应自动 gzip 压缩；站长后台页面切到后台时暂停 60 秒轮询；启动时和每天第一次定时检查时清理过期验证码/会话、以及超过 `LOG_RETENTION_DAYS`（默认 180 天）的旧打卡记录

## 配置（`.env`，可从 `.env.example` 复制）

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `APP_NAME` | 站点名字 | 安心打卡 |
| `PORT` | 端口 | 8787 |
| `PUNCH_MODE` | `real`=真实调用智慧学工（默认）；`mock`=演示模式（模拟打卡） | real |
| `ALLOWED_EMAILS` | 允许登录的邮箱白名单，逗号分隔；留空=不限制 | 空 |
| `ADMIN_EMAILS` | 站长（管理员）邮箱，逗号分隔；管理员能打开 `/admin` 看全部注册用户与打卡情况。留空=最早注册的那个邮箱（建站人）自动是站长 | 空 |
| `REGISTER_LIMIT` | 注册人数上限（满了后新邮箱不能注册，老用户照常登录）；`0` = 不限制 | 50 |
| `DEFAULT_PUNCH_TIME` | 新账号默认打卡时间 | 21:00 |
| `PUNCH_CONCURRENCY` | 到点自动打卡同时最多处理几个账号（1~16） | 4 |
| `LOG_RETENTION_DAYS` | 打卡记录保留天数，超过自动清理；`0` = 永久保留 | 180 |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM` / `SMTP_USE_SSL` | 发验证码和打卡结果通知的邮箱（不配则验证码直接显示在页面上；配了之后验证码只发邮件，发信失败会报错、不会把验证码回给页面） | 空 |
| `DATA_DIR` | 数据库和密钥放哪（云平台容器可指到 `/data`） | 项目下 `data/` |
| `SECRET_KEY` | 站点主密钥（加密学工密码）；不填则自动生成到 `data/secret.key` | 空 |
| `CRON_KEY` | 外部定时器调 `/api/cron/tick?key=…` 的钥匙；留空=不开放该接口 | 空 |

## 接入真实智慧学工

接口按线上前端代码逆向写好（`app/zhxg.py`，细节与实测记录见 `docs/智慧学工接口笔记.md`），2026-12-31 已用真账号把
CAS 登录 → 换 token → queryKqDkbc → check_location → xspadk 整条链路实测打通（`PUNCH_MODE=real` 默认就是真打）。
想单独调接口时在项目根目录跑：

```powershell
.venv\Scripts\python.exe tools\probe_zhxg.py --xh 学号 --password 密码 --lng 经度 --lat 纬度
```

它默认只做只读步骤（CAS 登录 → 换 token → 查打卡状态 → 定位校验），逐项打印返回；
确认没错再加 `--submit` 真的提交一次。
线上站点用 `tools/site_check.py` 查记录 / 改时间段 / 改坐标 / 验证登录（登录态存在 `.site_session.json`，不外传）。
网页上也一样：添加账号后点卡片上的「验证登录」就能测学号/密码，报错信息会直接显示出来。

## 部署到免费云（或云主机）

完整步骤见 **`deploy/README-部署到免费云.md`**，要点：

- 已带 `Dockerfile`（Python 3.12，`PORT`/`DATA_DIR` 走环境变量）和 `render.yaml`（Render Blueprint，免费版即可）
- Render 免费版：15 分钟没访问会休眠、磁盘是临时的；用免费定时访问服务每 10 分钟打 `/api/health` 保活，或到点打 `/api/cron/tick?key=<CRON_KEY>`
- 有自己的 Linux 云主机：`deploy/axdk.service` 是现成的 systemd 单元

### 当前线上实例（Railway）

- 地址：https://anxin-daka-production.up.railway.app （登录页 `/login`）
- 平台：Railway（项目 `innovative-education` / 服务 `anxin-daka`）。push 到 GitHub `main` 会自动重新部署；首次部署时 Railway 读取了 `render.yaml`，把 7 个变量（APP_NAME / DEFAULT_PUNCH_TIME / DATA_DIR / SECRET_KEY / CRON_KEY / SMTP_PORT 等）带了过去，SECRET_KEY、CRON_KEY 为平台随机生成，存在服务 Variables 里。Variables 里残留的旧 `MOCK_PUNCH=1` 自 2026-12-31 起不再被读取（代码改用 `PUNCH_MODE`，缺省 `real`）
- 数据卷：卷 `anxin-daka-volume` 挂在 `/data`（即 `DATA_DIR`），app.db 重启不丢；容器以 root 运行，避免卷目录归 root 导致 sqlite 写不进去
- 健康检查：`/api/health`
- Render 现在免费实例首次部署也要绑卡（$1 预授权验证，银联不行）→ 所以当时改用了 Railway
- Railway 试用额度（30 天 / $5）用完后免费额度有限、服务可能会休眠；休眠后进程内定时器不跑，要靠外部定时器到点打 `/api/cron/tick?key=<CRON_KEY>` 唤醒。`deploy/github-actions-tick.yml` 是备好的 GitHub Actions 工作流（每天北京时间 21:00 两次）：把它复制到 `.github/workflows/tick.yml` 提交即可（当前 GitHub token 没有 `workflow` 权限所以暂时只是模板，提交后还要在仓库 Settings → Variables 加一个 `CRON_KEY` 变量）

```bash
# 装依赖后，直接起 uvicorn（后台常驻建议用 systemd / supervisor）
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8787
```

- 要外网访问就在云主机安全组放行 8787，或前面挂 nginx 反代 + 域名。
- 云主机在国内的话，访问智慧学工接口应该没问题（本机实测 `zhxg.csu.edu.cn` 可直连）。
- 用 systemd 时注意进程时区：代码里的定时判断固定用 `Asia/Shanghai`（没装 tzdata 会自动退回 UTC+8），不用改系统时区。

## 目录结构

```
app/
  main.py        FastAPI 路由（页面 + /api/*）
  db.py          SQLite 表结构（users/login_codes/sessions/accounts/punch_logs）
  auth 相关      在 main.py（邮箱验证码、会话 cookie）
  scheduler.py   定时任务（每 30 秒 tick，到点自动打）
  punch.py       一次打卡的编排 + 写日志（演示模式 / 真实模式）
  zhxg.py        智慧学工客户端（CAS 登录、换 token、DES 加密、3 个打卡接口）
  crypto.py      Fernet / DES-ECB / AES-CBC 加解密
  mailer.py      SMTP 发验证码 / 打卡结果通知邮件
  notify.py      自动打卡结果通知（成功一次提醒；当天自动重试都用完仍失败再提醒）
  static/        login.html / dashboard.html / admin.html / style.css / login.js / dashboard.js / admin.js
docs/智慧学工接口笔记.md
deploy/README-部署到免费云.md   上云步骤（Render / 云主机 / Docker）
deploy/axdk.service            systemd 单元示例
Dockerfile / render.yaml       容器镜像 / Render Blueprint
tools/probe_zhxg.py   真账号验证脚本（只读 / --submit 真提交）
tools/site_check.py   线上站点小工具（查记录、--verify、--run、--set-time、--check-loc、--scan-loc、--set-loc）
data/           运行时生成：app.db、secret.key（别外传）
```

## 注意

- `data/secret.key` 是加密学工密码的钥匙，别外传；丢了的话已存的学工密码解不出来（删了重加即可）。
- 学工密码在库里是加密的，但接口不回传；站点本身只在登录后能看到自己的账号。
- 本小站默认注册上限 50 人（`REGISTER_LIMIT`），且注册必须填能通过智慧学工真实登录的学号 + 密码；想再收紧可把几个同学的邮箱填进 `ALLOWED_EMAILS` 白名单，或把 `REGISTER_LIMIT` 调小。
