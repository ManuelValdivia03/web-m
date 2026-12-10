# Ejecutar desde PowerShell con Docker Desktop abierto en modo de contenedores Linux.
$ErrorActionPreference = 'Stop'

function New-HexSecret([int] $Size) {
    $bytes = [byte[]]::new($Size)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
        return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    } finally {
        $rng.Dispose()
    }
}

if (-not (Get-Command docker -CommandType Application -ErrorAction SilentlyContinue)) {
    throw 'Abre Docker Desktop y verifica que el comando docker este disponible.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $envPath = Join-Path $PSScriptRoot '.env'
    if (-not [IO.File]::Exists($envPath)) {
        $dbPassword = New-HexSecret 24
        $rootPassword = New-HexSecret 32
        $contents = "MYSQL_PASSWORD=$dbPassword`nMYSQL_ROOT_PASSWORD=$rootPassword`n"
        $stream = [IO.File]::Open($envPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        try {
            $bytes = [Text.Encoding]::ASCII.GetBytes($contents)
            $stream.Write($bytes, 0, $bytes.Length)
        } finally {
            $stream.Dispose()
        }
        Write-Host 'Credenciales de MySQL generadas en .env.'
    }

    $composeArgs = @('compose', '--env-file', '.env', '-f', 'compose.yaml', '-f', 'compose.windows.yaml')
    & docker @composeArgs config --quiet
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker Compose no pudo validar la configuracion. Revisa el mensaje anterior.'
    }

    & docker @composeArgs up --wait --wait-timeout 180 db
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker Compose no pudo iniciar MySQL. Revisa los registros de db.'
    }
    & docker @composeArgs exec -T db sh /schema/cuenta-otp.sh
    if ($LASTEXITCODE -ne 0) {
        throw 'No se pudo preparar la verificacion por correo en MySQL.'
    }

    & docker @composeArgs up --build --wait --wait-timeout 180
    if ($LASTEXITCODE -ne 0) {
        & docker @composeArgs ps -a
        & docker @composeArgs logs --tail 60 app web
        throw 'Docker Compose no pudo iniciar Quorum. Revisa el estado y los registros anteriores.'
    }

    Write-Host 'Quorum: https://localhost:8443'
    Write-Host 'Correo de prueba: http://localhost:8025'
} finally {
    Pop-Location
}
