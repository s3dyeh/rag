@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    uv sync --locked --python 3.13 || exit /b 1
)
if not exist "web\node_modules\.bin\vite.cmd" (
    call npm --prefix web ci || exit /b 1
)
call npm --prefix web run build || exit /b 1
if /i "%~1"=="--pgvector" (
    echo Open http://127.0.0.1:8792 in a browser after startup.
    ".venv\Scripts\python.exe" -X utf8 -m realknowledgehub_rag.local_web
    popd
    exit /b
)
echo Open http://127.0.0.1:8790 in a browser after startup.
".venv\Scripts\python.exe" -X utf8 -m uvicorn realknowledgehub_rag.api:create_app --factory --host 127.0.0.1 --port 8790 --no-access-log
popd
