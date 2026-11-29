@echo off
rem Abre la app de detección de malezas (doble click).
rem Si la PC tiene placa NVIDIA (nvidia-smi responde), deja instalado PyTorch con CUDA;
rem si no, PyTorch para CPU. La app usa la GPU sola cuando está (device: auto en config.yaml).
rem pythonw = sin ventana de consola; los mensajes quedan en outputs\app.log.
cd /d "%~dp0"

set "EXTRA=cpu"
where nvidia-smi >nul 2>&1 && nvidia-smi -L >nul 2>&1 && set "EXTRA=cuda"

rem uv puede no estar en el PATH de esta ventana (recién instalado): probar la ruta por defecto.
set "UV=uv"
where uv >nul 2>&1 || set "UV=%USERPROFILE%\.local\bin\uv.exe"

echo Placa de video: %EXTRA%. Verificando el entorno (la primera vez descarga PyTorch y tarda)...
"%UV%" sync --extra %EXTRA%
if errorlevel 1 (
    rem Falla si no hay internet o si un entrenamiento tiene bloqueado maleza.exe:
    rem se abre igual con lo que ya esté instalado.
    echo No se pudo actualizar el entorno; se abre con lo instalado.
)

if not exist ".venv\Scripts\pythonw.exe" (
    echo No existe el entorno .venv. Instala uv y corre: uv sync --extra %EXTRA%
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m maleza app
