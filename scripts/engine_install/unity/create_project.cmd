@echo off
setlocal EnableExtensions
for %%I in ("%~dp0..\..\..") do set "PYTHONPATH=%%~fI;%PYTHONPATH%"
if not defined A3GAME_PYTHON set "A3GAME_PYTHON=python"
"%A3GAME_PYTHON%" -m engine_adapters.cli unity3d create-project %*
exit /b %ERRORLEVEL%
