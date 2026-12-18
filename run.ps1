param(
    [Parameter(Position = 0)]
    [ValidateSet("local", "docker", "reset", "test", "stop", "help")]
    [string]$Mode = "local"
)

$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

# Ensure .env exists
$EnvFile = Join-Path $RootDir ".env"
$EnvExample = Join-Path $RootDir ".env.example"
if (-not (Test-Path $EnvFile) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "[PACT] Created .env from .env.example"
}

# Load .env into current process environment
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#")) {
            $idx = $line.IndexOf("=")
            if ($idx -gt 0) {
                $key = $line.Substring(0, $idx).Trim()
                $val = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}

$DbUser = if ($env:POSTGRES_USER) { $env:POSTGRES_USER } else { "pact" }
$DbPass = if ($env:POSTGRES_PASSWORD) { $env:POSTGRES_PASSWORD } else { "pact_dev_password" }
$DbName = if ($env:POSTGRES_DB) { $env:POSTGRES_DB } else { "pact" }
$DbPort = if ($env:POSTGRES_HOST_PORT) { $env:POSTGRES_HOST_PORT } else { "5436" }

$env:DATABASE_URL = "postgresql+psycopg://${DbUser}:${DbPass}@127.0.0.1:${DbPort}/${DbName}"
if (-not $env:OLLAMA_BASE_URL) {
    $env:OLLAMA_BASE_URL = "http://127.0.0.1:11434"
}

function Find-HostPython {
    foreach ($candidate in @(@("py", "-3.11"), @("py", "-3"), @("python3"), @("python"))) {
        try {
            $exe = $candidate[0]
            $args = if ($candidate.Count -gt 1) { $candidate[1..($candidate.Count - 1)] } else { @() }
            & $exe @args -c "import sys" 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                return $candidate
            }
        } catch { }
    }
    throw "[PACT] ERROR: No working Python 3 interpreter found."
}

function Ensure-BackendVenv {
    if (-not (Test-Path $VenvPython)) {
        $hostPy = Find-HostPython
        $exe = $hostPy[0]
        $args = if ($hostPy.Count -gt 1) { $hostPy[1..($hostPy.Count - 1)] } else { @() }
        Write-Host "[PACT] Creating Python virtual environment in backend\.venv..."
        & $exe @args -m venv $VenvDir
        if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
        & $VenvPython -m pip install --upgrade pip -q
        & $VenvPython -m pip install -r (Join-Path $BackendDir "requirements.txt") -q
        if ($LASTEXITCODE -ne 0) { throw "Failed to install backend requirements." }
    }
}

function Ensure-FrontendDeps {
    if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
        Write-Host "[PACT] Installing frontend npm dependencies..."
        Push-Location $FrontendDir
        try {
            npm install --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw "npm install failed." }
        } finally {
            Pop-Location
        }
    }
}

function Ensure-DockerRunning {
    docker info 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Error "[PACT] ERROR: Docker is not running. Please start Docker Desktop first."
        exit 1
    }
}

function Ensure-PostgresRunning {
    Ensure-DockerRunning
    Write-Host "[PACT] Ensuring PostgreSQL container (port $DbPort) is running..."
    Push-Location $RootDir
    try {
        docker compose up -d db
        if ($LASTEXITCODE -ne 0) { throw "Failed to start PostgreSQL container." }

        Write-Host "[PACT] Waiting for PostgreSQL to accept connections..."
        for ($i = 0; $i -lt 30; $i++) {
            docker compose exec -T db pg_isready -U $DbUser -d $DbName 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                return
            }
            Start-Sleep -Seconds 1
        }
        throw "[PACT] ERROR: PostgreSQL did not become ready in time."
    } finally {
        Pop-Location
    }
}

function Run-MigrationsAndSeed {
    Write-Host "[PACT] Applying Alembic migrations..."
    Push-Location $BackendDir
    try {
        & $VenvPython -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed." }
        Write-Host "[PACT] Syncing PACT V2 system definitions..."
        & $VenvPython -m app.seed.seed_data
        if ($LASTEXITCODE -ne 0) { throw "Database seeding failed." }
    } finally {
        Pop-Location
    }
}

function Show-Usage {
    @"
Usage: .\run.ps1 [command]

Commands:
  local   (default) Start PostgreSQL in Docker + FastAPI & Vite locally with hot reload
  docker  Build and start all services in Docker Compose (db, backend, frontend)
  reset   Reset and re-seed the local database
  test    Run backend pytest suite and frontend Vitest + TypeScript build
  stop    Stop Docker Compose services
  help    Show this help message
"@
}

switch ($Mode) {
    "local" {
        Ensure-BackendVenv
        Ensure-FrontendDeps
        Ensure-PostgresRunning
        Push-Location $RootDir
        try {
            docker compose stop backend frontend 2>$null | Out-Null
        } finally {
            Pop-Location
        }
        Run-MigrationsAndSeed

        Write-Host "[PACT] Starting FastAPI backend on http://localhost:8000 ..."
        $backendProc = Start-Process -FilePath $VenvPython `
            -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--timeout-graceful-shutdown", "1" `
            -WorkingDirectory $BackendDir `
            -PassThru -NoNewWindow

        Write-Host "[PACT] Starting Vite frontend on http://localhost:5173 ..."
        $frontendProc = Start-Process -FilePath "npm.cmd" `
            -ArgumentList "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173" `
            -WorkingDirectory $FrontendDir `
            -PassThru -NoNewWindow

        Write-Host ""
        Write-Host "============================================================"
        Write-Host "  PACT Local Dev Environment Running"
        Write-Host "  Frontend UI : http://localhost:5173"
        Write-Host "  Backend API : http://localhost:8000/docs"
        Write-Host "  Press Ctrl+C to stop both servers."
        Write-Host "============================================================"
        Write-Host ""

        try {
            while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
                Start-Sleep -Seconds 1
            }
        } finally {
            Write-Host "`n[PACT] Shutting down local servers..."
            foreach ($proc in @($frontendProc, $backendProc)) {
                if ($proc -and -not $proc.HasExited) {
                    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }

    "docker" {
        Ensure-DockerRunning
        Write-Host "[PACT] Building and starting Docker Compose stack..."
        Push-Location $RootDir
        try {
            docker compose up --build -d
            docker compose ps
        } finally {
            Pop-Location
        }
        Write-Host "[PACT] Frontend: http://localhost:5173 | API Docs: http://localhost:8000/docs"
    }

    "reset" {
        Ensure-BackendVenv
        Ensure-PostgresRunning
        Run-MigrationsAndSeed
    }

    "test" {
        Ensure-BackendVenv
        Ensure-FrontendDeps
        Write-Host "[PACT] Running backend Pytest suite..."
        Push-Location $BackendDir
        try {
            & $VenvPython -m pytest -v
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally {
            Pop-Location
        }
        Write-Host "[PACT] Running frontend Vitest + production build..."
        Push-Location $FrontendDir
        try {
            npm test
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
            npm run build
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally {
            Pop-Location
        }
    }

    "stop" {
        Write-Host "[PACT] Stopping Docker Compose services..."
        Push-Location $RootDir
        try {
            docker compose down
        } finally {
            Pop-Location
        }
    }

    "help" {
        Show-Usage
    }
}
