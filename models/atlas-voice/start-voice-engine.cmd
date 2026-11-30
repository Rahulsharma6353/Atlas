@echo off
set "VOICE_ROOT=%~dp0"
if "%VOICE_ROOT:~-1%"=="\" set "VOICE_ROOT=%VOICE_ROOT:~0,-1%"
set "HF_HOME=%VOICE_ROOT%\hf_cache"
set "HUGGINGFACE_HUB_CACHE=%VOICE_ROOT%\hf_cache\hub"
set "TRANSFORMERS_CACHE=%VOICE_ROOT%\hf_cache\hub"
set "TORCH_HOME=%VOICE_ROOT%\torch_cache"
set "HF_HUB_OFFLINE=1"
if not exist "%VOICE_ROOT%\data" mkdir "%VOICE_ROOT%\data"
if not exist "%VOICE_ROOT%\logs" mkdir "%VOICE_ROOT%\logs"
"%VOICE_ROOT%\engine\voicebox-server-cuda.exe" --host 127.0.0.1 --port 17493 --data-dir "%VOICE_ROOT%\data" > "%VOICE_ROOT%\logs\voice-engine.log" 2>&1
