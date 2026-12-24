$ErrorActionPreference = "Continue"
Set-Location "D:\A\HCSP"
$env:QT_QPA_PLATFORM = "offscreen"
$py = ".venv\Scripts\python.exe"
$log = ".tmp\rerun_suites.log"
"" | Out-File $log -Encoding utf8
foreach ($s in @("pipeline","ai","regression")) {
    "===== SUITE $s =====" | Out-File $log -Append -Encoding utf8
    & $py -m tools.test_runner --suite $s 2>&1 | Out-File $log -Append -Encoding utf8
    "EXIT=$LASTEXITCODE" | Out-File $log -Append -Encoding utf8
}
"DONE" | Out-File $log -Append -Encoding utf8
