$ErrorActionPreference = "Continue"
Set-Location "D:\A\HCSP"
$env:QT_QPA_PLATFORM = "offscreen"
$py = ".venv\Scripts\python.exe"
$log = ".tmp\rerun_unit.log"
"" | Out-File $log -Encoding utf8
& $py -m tools.test_runner --suite unit 2>&1 | Out-File $log -Append -Encoding utf8
"EXIT=$LASTEXITCODE" | Out-File $log -Append -Encoding utf8
"DONE" | Out-File $log -Append -Encoding utf8
