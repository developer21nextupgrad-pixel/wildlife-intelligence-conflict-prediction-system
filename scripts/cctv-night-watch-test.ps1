param(
  [ValidateSet('start', 'check', 'stop', 'down')]
  [string]$Action = 'start',
  [string]$VideoPath
)

$ErrorActionPreference = 'Stop'
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$composeFile = Join-Path $repositoryRoot 'docker-compose.rtsp-test.yml'
$projectName = 'wicps-nightwatch-rtsp-test'
$backendHealthUrl = 'http://127.0.0.1:8010/api/v1/health'
$rtspUrl = 'rtsp://mediamtx:8554/TEST-RTSP-01'

function Invoke-TestCompose {
  param([string[]]$ComposeArguments)

  & docker compose --project-name $projectName --file $composeFile @ComposeArguments
  if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose failed (exit code $LASTEXITCODE)."
  }
}

function Assert-TestConfiguration {
  $requiredVariables = @(
    'WICPS_TEST_POSTGRES_PASSWORD',
    'WICPS_TEST_AUTH_JWT_SECRET',
    'WICPS_TEST_ADMIN_EMAIL',
    'WICPS_TEST_ADMIN_PASSWORD',
    'WICPS_TEST_CCTV_CREDENTIALS_KEY'
  )

  foreach ($name in $requiredVariables) {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
      throw "Required local test environment variable is missing: $name"
    }
  }
}

function Test-BackendHealth {
  try {
    $null = Invoke-WebRequest -UseBasicParsing -Uri $backendHealthUrl -TimeoutSec 3
    return $true
  }
  catch {
    return $false
  }
}

function Invoke-BackendStreamProbe {
  $arguments = @(
    '--project-name', $projectName,
    '--file', $composeFile,
    'exec', '--no-TTY', 'backend',
    'ffprobe', '-v', 'error', '-rtsp_transport', 'tcp',
    '-select_streams', 'v:0',
    '-show_entries', 'stream=codec_name,width,height',
    '-of', 'default=noprint_wrappers=1',
    $rtspUrl
  )
  $output = & docker compose @arguments 2>$null
  return @{
    ExitCode = $LASTEXITCODE
    Output = $output
  }
}

function Test-BackendStream {
  if (-not (Test-BackendHealth)) {
    throw 'The isolated WICPS test API is not healthy at 127.0.0.1:8010.'
  }

  $probe = Invoke-BackendStreamProbe
  if ($probe.ExitCode -ne 0) {
    throw 'The backend could not decode the private TEST-RTSP-01 stream. Check the local Compose service status; do not share unredacted logs.'
  }

  Write-Output 'Backend RTSP decode succeeded:'
  Write-Output $probe.Output
}

if (-not (Test-Path -LiteralPath $composeFile -PathType Leaf)) {
  throw 'The RTSP integration Compose file is missing.'
}

switch ($Action) {
  'start' {
    Assert-TestConfiguration

    if ([string]::IsNullOrWhiteSpace($VideoPath)) {
      $VideoPath = [Environment]::GetEnvironmentVariable('WICPS_TEST_VIDEO')
    }
    if ([string]::IsNullOrWhiteSpace($VideoPath)) {
      throw 'Provide -VideoPath or set WICPS_TEST_VIDEO to a local wildlife MP4.'
    }
    $resolvedVideo = Resolve-Path -LiteralPath $VideoPath -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $resolvedVideo.Path -PathType Leaf)) {
      throw 'The selected test video is not a file.'
    }
    if ([IO.Path]::GetExtension($resolvedVideo.Path) -ine '.mp4') {
      throw 'The selected test video must have an .mp4 extension.'
    }

    $env:WICPS_TEST_VIDEO = $resolvedVideo.Path
    Invoke-TestCompose @('config', '--quiet')
    Invoke-TestCompose @('up', '--detach', '--build')

    $deadline = (Get-Date).AddSeconds(120)
    $probeSucceeded = $false
    while ((Get-Date) -lt $deadline) {
      if (Test-BackendHealth) {
        $probe = Invoke-BackendStreamProbe
        if ($probe.ExitCode -eq 0) {
          Write-Output 'Backend RTSP decode succeeded:'
          Write-Output $probe.Output
          $probeSucceeded = $true
          break
        }
      }
      Start-Sleep -Seconds 3
    }
    if (-not $probeSucceeded) {
      throw 'Timed out waiting for the isolated backend and TEST-RTSP-01 stream to become healthy.'
    }

    Write-Output 'Local simulator and isolated WICPS stack are ready.'
    Write-Output 'API: http://127.0.0.1:8010/api/v1'
    Write-Output 'RTSP is container-network-only; no host RTSP port is published.'
    Write-Output 'Register TEST-RTSP-01 manually through the authenticated local dashboard; this script never creates camera or Night Watch records.'
  }
  'check' {
    Test-BackendStream
  }
  'stop' {
    Invoke-TestCompose @('stop', '--timeout', '20', 'rtsp-publisher', 'mediamtx', 'cctv-worker', 'backend', 'postgis')
    Write-Output 'Local test services stopped. The isolated database and storage volumes were retained.'
  }
  'down' {
    Invoke-TestCompose @('down', '--remove-orphans')
    Write-Output 'Local test containers and network removed. The isolated database and storage volumes were retained.'
  }
}
