param([string]$Dwg, [string]$Script, [int]$TimeoutSec = 90, [string]$Log)
# Runs accoreconsole on one drawing with a timeout; kills only its own process on timeout.
$acc = "C:\Program Files\Autodesk\AutoCAD 2025\accoreconsole.exe"
$psi = New-Object Diagnostics.ProcessStartInfo $acc, ('/i "{0}" /s "{1}" /l en-US' -f $Dwg, $Script)
$psi.UseShellExecute = $false; $psi.RedirectStandardOutput = $true; $psi.CreateNoWindow = $true
$psi.StandardOutputEncoding = [Text.Encoding]::Unicode
$p = [Diagnostics.Process]::Start($psi)
$task = $p.StandardOutput.ReadToEndAsync()
if (-not $p.WaitForExit($TimeoutSec * 1000)) { $p.Kill(); $status = "TIMEOUT" } else { $status = "exit=$($p.ExitCode)" }
$out = $task.Result -replace "`0", ""
if ($Log) { $out | Set-Content $Log -Encoding utf8 }
"$status  $(Split-Path $Dwg -Leaf)"
if ($status -eq "TIMEOUT") { ($out -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 12) -join "`n" }
