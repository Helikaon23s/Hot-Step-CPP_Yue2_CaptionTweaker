@echo off
cd /d "%~dp0"
title Music Caption Tag Manager

echo ============================================================
echo Music Caption Tag Manager 26
echo ============================================================
echo.
python --version
python -c "import sys; print('Python:', sys.executable)"
python -c "import torch; print('PyTorch:', torch.__version__); print('CUDA:', torch.version.cuda); print('CUDA available:', torch.cuda.is_available())" 2>nul
echo.
python correcttagsv28.py
if errorlevel 1 (
  echo.
  echo Program exited with an error.
  pause
)
