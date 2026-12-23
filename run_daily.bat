@echo off
REM Atlas daily job on Windows (Task Scheduler). collect -> load -> snapshot -> integrity check -> publish
cd /d %~dp0
call .venv\Scripts\activate
python -m atlas.scheduler --once
