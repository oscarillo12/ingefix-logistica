@echo off
cd /d "%~dp0"
title INGEFIX - Bodega 3D y Picking
python app\server.py --page warehouse
if errorlevel 1 pause
