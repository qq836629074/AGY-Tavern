param(
  [switch]$VendorOnly
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$runtimeRoot = Join-Path $root 'runtime'
$pyDir = Join-Path $runtimeRoot 'python'
$pyExe = Join-Path $pyDir 'python.exe'
$vendorDir = Join-Path $root 'vendor'

function Ensure-PurePythonVendorPackages {
  param([string]$TargetVendorDir)

  New-Item -ItemType Directory -Force -Path $TargetVendorDir | Out-Null
  # Aligned with android/app/build.gradle.kts (Chaquopy pip packages)
  $packages = @(
    @{
      Name = 'soupsieve'
      Version = '2.6'
      CheckPath = (Join-Path $TargetVendorDir 'soupsieve\__init__.py')
      Wheel = 'soupsieve-2.6-py3-none-any.whl'
      Urls = @(
        'https://mirrors.tuna.tsinghua.edu.cn/pypi/web/packages/d1/c2/fe97d779f3ef3b15f05c94a2f1e3d21732574ed441687474db9d342a7315/soupsieve-2.6-py3-none-any.whl',
        'https://files.pythonhosted.org/packages/d1/c2/fe97d779f3ef3b15f05c94a2f1e3d21732574ed441687474db9d342a7315/soupsieve-2.6-py3-none-any.whl'
      )
    },
    @{
      Name = 'beautifulsoup4'
      Version = '4.12.3'
      CheckPath = (Join-Path $TargetVendorDir 'bs4\__init__.py')
      Wheel = 'beautifulsoup4-4.12.3-py3-none-any.whl'
      Urls = @(
        'https://mirrors.tuna.tsinghua.edu.cn/pypi/web/packages/b1/fe/e8c672695b37eecc5cbf43e1d0638d88d66ba3a44c4d321c796f4e59167f/beautifulsoup4-4.12.3-py3-none-any.whl',
        'https://files.pythonhosted.org/packages/b1/fe/e8c672695b37eecc5cbf43e1d0638d88d66ba3a44c4d321c796f4e59167f/beautifulsoup4-4.12.3-py3-none-any.whl'
      )
    }
  )

  foreach ($pkg in $packages) {
    if (Test-Path $pkg.CheckPath) { continue }
    $tmpWhl = Join-Path $TargetVendorDir ($pkg.Wheel + '.zip')
    $ok = $false
    foreach ($u in $pkg.Urls) {
      try {
        Write-Host "[AGY-Tavern] Installing $($pkg.Name)==$($pkg.Version) into vendor/ ..."
        Invoke-WebRequest -Uri $u -OutFile $tmpWhl -UseBasicParsing -TimeoutSec 30
        Expand-Archive -Path $tmpWhl -DestinationPath $TargetVendorDir -Force
        Remove-Item -Force -ErrorAction SilentlyContinue $tmpWhl
        if (Test-Path $pkg.CheckPath) {
          $ok = $true
          break
        }
      } catch {
        Write-Host "[AGY-Tavern] Mirror failed for $($pkg.Name): $($_.Exception.Message)"
        Remove-Item -Force -ErrorAction SilentlyContinue $tmpWhl
      }
    }
    if (-not $ok) {
      Write-Host "[AGY-Tavern] Optional package $($pkg.Name)==$($pkg.Version) unavailable offline; falling back to built-in parser."
    }
  }
}

if ($VendorOnly) {
  Ensure-PurePythonVendorPackages -TargetVendorDir $vendorDir
  exit 0
}

if (Test-Path $pyExe) {
  Ensure-PurePythonVendorPackages -TargetVendorDir $vendorDir
  exit 0
}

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

Ensure-PurePythonVendorPackages -TargetVendorDir $vendorDir

Write-Host '[AGY-Tavern] Portable Python ready! Launching Web UI...'
exit 0
