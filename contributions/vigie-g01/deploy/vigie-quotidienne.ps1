$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$vigiePython = Join-Path (Get-Location) '.venv/Scripts/python.exe'
if (!$env:VIGIE_ALERTE) { $env:VIGIE_ALERTE = 'livraison/alertes.log' }

& $vigiePython -m vigie
$vigieExit = $LASTEXITCODE
& $vigiePython -m vigie.exploitation sauvegarde
if ($LASTEXITCODE -ne 0) { $vigieExit = 1 }
if ($vigieExit -eq 0) {
    & $vigiePython -m vigie.exploitation purge --appliquer
    $vigieExit = $LASTEXITCODE
}
if ($vigieExit -ne 0) {
    Add-Content -LiteralPath $env:VIGIE_ALERTE -Encoding UTF8 -Value "$(Get-Date -Format o) Vigie Wouri : échec, consulter le journal."
}
exit $vigieExit
