@echo off
chcp 65001 >nul
cd /d %~dp0

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] 第一次运行，创建虚拟环境并安装依赖...
    py -3 -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)

if not exist ".env" copy .env.example .env >nul

echo [2/2] 启动安心打卡：http://127.0.0.1:8787
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8787
pause
