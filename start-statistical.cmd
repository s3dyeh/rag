@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Run uv sync --locked --python 3.13 in this directory first. See README.md.
    popd
    exit /b 1
)
set "BOOK=%~1"
if /i "%~1"=="--chat" set "BOOK=%~2"
set "SAMPLE=..\output\trade-retrieval\trade.pre_ingestion.json"
if /i not "%~1"=="--chat" if not defined BOOK if exist "%SAMPLE%" set "BOOK=%SAMPLE%"
if /i "%~1"=="--chat" (
    if defined BOOK (
        ".venv\Scripts\python.exe" -X utf8 -u -m realknowledgehub_rag.chat "%BOOK%"
    ) else (
        ".venv\Scripts\python.exe" -X utf8 -u -m realknowledgehub_rag.chat
    )
) else if exist "%BOOK%" (
    ".venv\Scripts\python.exe" -X utf8 -m realknowledgehub_rag.retrieval "%BOOK%" --interactive
) else (
    echo Drag a PDF, S3dyeh pre_ingestion.json or parsed ZIP onto this script.
    popd
    pause
    exit /b 1
)
set "RESULT=%ERRORLEVEL%"
popd
if not "%RESULT%"=="0" pause
exit /b %RESULT%
