# 部署到免费云（以 Render 免费版为例）

项目已经准备好上云需要的东西：

| 文件 | 用途 |
| --- | --- |
| `Dockerfile` | 任何支持 Docker 的平台都能直接构建运行（Python 3.12，`PORT` / `DATA_DIR` 走环境变量） |
| `render.yaml` | Render 的 Blueprint：一键建服务、生成 `SECRET_KEY` / `CRON_KEY`、指向 `/data` |
| `deploy/axdk.service` | 有真 Linux 云主机时用 systemd 常驻 |
| `app/main.py` 里的 `/api/cron/tick?key=<CRON_KEY>` | 给外部定时器 / 保活服务用，调一下立刻跑一轮「到点打卡」检查 |

> 为什么是 Render：免费、不要信用卡、支持 Docker；新加坡节点；`*.onrender.com` 在国内能打开（2026-12 实测）。
> 同一份 Dockerfile 也能用在 Railway / Zeabur / 自己的服务器。

## 一、Render 免费版部署

准备：一个 GitHub 账号（Render 可以用 GitHub 或邮箱登录；部署源就是 GitHub 仓库）。

1. 在 GitHub 新建一个仓库（建议 **Private**），把 `E:\项目\智慧学工打卡` 里除了 `.venv`、`data`、`dist` 以外的东西推上去。
   （`.dockerignore` 已经排除了它们，就算全推了也不会进镜像）
2. 打开 <https://dashboard.render.com> → **New +** → **Blueprint** → 选这个仓库。
   Render 会识别根目录的 `render.yaml`，点 **Apply** 即可开始构建。
3. 一两分钟后得到地址 `https://<服务名>.onrender.com`，打开就是「安心打卡」登录页。
4. 在服务的 **Environment** 页里按需补：
   - `ALLOWED_EMAILS`：允许登录的邮箱，逗号分隔（小范围用，强烈建议填）
   - `SMTP_*`：发信邮箱（不填的话验证码直接显示在登录页上）
   - `PUNCH_MODE`：默认 `real`（真实打卡）；想演示就设 `mock`

## 二、免费版的两个坑

1. **15 分钟没人访问就休眠**：休眠后网页要等约 1 分钟冷启动，内置的 30 秒定时器也一起停了。
   - **保活**（推荐）：用免费的定时访问服务（如 cron-job.org、UptimeRobot）每 10 分钟访问一次
     `https://<服务名>.onrender.com/api/health`。只要它醒着，内置定时器到点（默认 21:00）会自己打。
     一个实例 720 小时/月，Render 免费额度 750 小时/月，刚好够用。
   - **到点触发**：也可以每天 21:00～21:30 每 5 分钟请求一次
     `https://<服务名>.onrender.com/api/cron/tick?key=<CRON_KEY>`（第一下会把服务叫醒，可能要等半分钟）。
2. **磁盘是临时的**：重新部署或平台重启后，`/data`（SQLite：用户、托管账号、打卡记录）会回到初始状态。
   - 眼下：重启后重新添加账号即可（学工密码本来就是加密保存的）。
   - 想彻底解决：换到带持久盘的机器（下面第三节），或者之后再加「把 app.db 备份到别处」的机制。

## 三、其他免费/低价选择

| 方案 | 说明 |
| --- | --- |
| 学生云主机（如 Azure for Students，用学校邮箱认证） | 拿到一台 24 小时在线、有公网 IP 的 Linux 机子最省心，本项目的 `deploy/axdk.service` 拿来就用 |
| Railway / Zeabur 等容器平台 | 也支持 Dockerfile，具体免费额度和是否休眠以平台当时政策为准 |
| 自己的电脑 + 临时公网 | 只能应急，电脑得一直开着，不推荐长期 |

## 四、在一台 Linux 云主机上部署（不折腾容器）

```bash
# 1) 上传项目目录到 /opt/anxin-daka（不含 .venv、data）
cd /opt/anxin-daka
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # 按需改

# 2) 挂成 systemd 服务
sudo cp deploy/axdk.service /etc/systemd/system/axdk.service
sudo systemctl daemon-reload && sudo systemctl enable --now axdk

# 3) 打开防火墙 / 云安全组放行 8787（或前面挂 nginx）
curl http://127.0.0.1:8787/api/health
```

## 五、用 Docker 跑

```bash
docker build -t axdk .
docker run -d --name axdk --restart unless-stopped -p 8787:8787 \
  -v "$PWD/data":/data axdk
```
