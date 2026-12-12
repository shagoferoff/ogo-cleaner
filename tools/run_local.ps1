param(
    [Parameter(Mandatory)] [string] $Archive,
    [Parameter(Mandatory)] [string] $Day,
    [Parameter(Mandatory)] [string] $Report,
    [string] $Posts,
    [string] $Networks,
    [string] $Redirection,
    [string] $Python = 'python'
)

$ErrorActionPreference = 'Stop'
$date = [DateTime]::ParseExact($Day, 'yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
$dayText = $date.ToString('yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Report)
$arguments = @(
    '-B', (Join-Path $PSScriptRoot 'traffic_observe.py'),
    (Get-Item -LiteralPath $Archive).FullName,
    '--from-day', $dayText, '--through-day', $dayText, '--out', $output
)
if ($Posts) {
    $arguments += @('--posts', (Get-Item -LiteralPath $Posts).FullName)
}
if ($Networks) {
    $arguments += @('--networks', (Get-Item -LiteralPath $Networks).FullName)
}
if ($Redirection) {
    $arguments += @('--redirection', (Get-Item -LiteralPath $Redirection).FullName)
}

& $Python @arguments
exit $LASTEXITCODE
