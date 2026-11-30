@echo off
rem Switch Atlas voice engine between the fine-tuned and original voice model.
rem   use-voice-model.cmd tuned   -> fine-tuned Atlas voice (train\out)
rem   use-voice-model.cmd base    -> original Chatterbox weights (train\base)
setlocal
set "TRAIN=%~dp0"
set "SRC=%TRAIN%out\t3_mtl23ls_v2.atlas.safetensors"
if /I "%~1"=="base" set "SRC=%TRAIN%base\t3_mtl23ls_v2.base.safetensors"
if not exist "%SRC%" (echo Missing %SRC% & exit /b 1)
for /d %%D in ("%TRAIN%..\hf_cache\hub\models--ResembleAI--chatterbox\snapshots\*") do (
  if exist "%%D\t3_mtl23ls_v2.safetensors" copy /Y "%SRC%" "%%D\t3_mtl23ls_v2.safetensors" >nul && echo Installed %SRC%
)
curl.exe -s -X POST http://127.0.0.1:17493/models/unload >nul 2>&1
echo Voice engine will load the selected model on the next reply.
