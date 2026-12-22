@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 goto error
)

".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto error

:menu
cls
echo API Testing Framework
echo.
echo 1. Start the web API
echo 2. Run Module 1 on the sample specification
echo 3. Run Module 2 (generates Module 1 output if needed)
echo 4. Run Modules 1 and 2
echo 5. Run tests
echo 0. Exit
echo.
choice /c 123450 /n /m "Select an option: "
if errorlevel 6 goto end
if errorlevel 5 goto test
if errorlevel 4 goto both
if errorlevel 3 goto module2
if errorlevel 2 goto module1
if errorlevel 1 goto api

:api
".venv\Scripts\python.exe" -m uvicorn app.main:app --reload
goto done

:module1
".venv\Scripts\python.exe" -m app.module1_spec_analyser sample_specs\ecommerce_api.yaml --out output
if errorlevel 1 goto error
goto done

:module2
if not exist "output\ecommerce_api.json" (
    ".venv\Scripts\python.exe" -m app.module1_spec_analyser sample_specs\ecommerce_api.yaml --out output
    if errorlevel 1 goto error
)
".venv\Scripts\python.exe" -m app.module2_synthetic_data output\ecommerce_api.json --profile medium --seed 42 --out output_module2
if errorlevel 1 goto error
goto done

:both
".venv\Scripts\python.exe" -m app.module1_spec_analyser sample_specs\ecommerce_api.yaml --out output
if errorlevel 1 goto error
".venv\Scripts\python.exe" -m app.module2_synthetic_data output\ecommerce_api.json --profile medium --seed 42 --out output_module2
if errorlevel 1 goto error
goto done

:test
".venv\Scripts\python.exe" -m pytest -q
if errorlevel 1 goto error

:done
echo.
pause
goto menu

:error
echo.
echo The selected action failed. Check the error above.
pause
exit /b 1

:end
exit /b 0
