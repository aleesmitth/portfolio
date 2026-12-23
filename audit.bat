@echo off
title Portfolio audit
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
chcp 65001 >nul
python audit.py
pause
