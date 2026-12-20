$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeRoot = Join-Path $root 'runtime'
$pyDir = Join-Path $runtimeRoot 'python'
$pyExe = Join-Path $pyDir 'python.exe'
if (Test-Path $pyExe) { exit 0 }

$expectedSha = '8d3f33be9eb810f23c102f08475af2854e50484b8e4e06275e937be61ce3d2fb'
$urls = @(
  'https://mirrors.huaweicloud.com/python/3.12.8/python-3.12.8-embed-amd64.zip',
  'https://registry.npmmirror.com/-/binary/python/3.12.8/python-3.12.8-embed-amd64.zip',
  'https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip'
)

New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null
$zipPath = Join-Path $runtimeRoot 'python-embed.tmp.zip'
$tmpExtract = Join-Path $runtimeRoot 'python_tmp'
$downloaded = $false

foreach ($u in $urls) {
  try {
    Write-Host "[AGY-Tavern] Downloading portable Python from: $u"
    Invoke-WebRequest -Uri $u -OutFile $zipPath -UseBasicParsing -TimeoutSec 60
    $actualSha = (Get-FileHash -Path $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualSha -eq $expectedSha) {
      $downloaded = $true
      break
    }
    Write-Host "[AGY-Tavern] Checksum mismatch, trying next mirror..."
    Remove-Item -Force -ErrorAction SilentlyContinue $zipPath
  } catch {
    Write-Host "[AGY-Tavern] Mirror failed, trying next... ($($_.Exception.Message))"
    Remove-Item -Force -ErrorAction SilentlyContinue $zipPath
  }
}

if (-not $downloaded) {
  Write-Host '[AGY-Tavern] Failed to download portable Python from all mirrors.'
  exit 1
}

if (Test-Path $tmpExtract) { Remove-Item -Recurse -Force $tmpExtract }
Write-Host '[AGY-Tavern] Extracting portable Python runtime (SHA-256 verified)...'
Expand-Archive -Path $zipPath -DestinationPath $tmpExtract -Force
if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
Move-Item -Path $tmpExtract -Destination $pyDir
Remove-Item -Force -ErrorAction SilentlyContinue $zipPath

# Ensure embedded Python enables site-packages and recognizes project-root vendor/ (v0.8.0)
$pthFile = Get-ChildItem -Path $pyDir -Filter 'python*._pth' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pthFile) {
  $pthLines = Get-Content -LiteralPath $pthFile.FullName
  $updated = New-Object System.Collections.Generic.List[string]
  $hasVendor = $false
  $hasRoot = $false
  foreach ($ln in $pthLines) {
    if ($ln.Trim() -eq '#import site') {
      $updated.Add('import site')
    } else {
      $updated.Add($ln)
    }
    if ($ln.Trim() -eq '..\..\vendor') { $hasVendor = $true }
    if ($ln.Trim() -eq '..\..') { $hasRoot = $true }
  }
  if (-not $hasRoot) { $updated.Insert(0, '..\..') }
  if (-not $hasVendor) { $updated.Add('..\..\vendor') }
  Set-Content -LiteralPath $pthFile.FullName -Value $updated -Encoding ASCII
}

Write-Host '[AGY-Tavern] Portable Python ready! Launching Web UI...'
exit 0
