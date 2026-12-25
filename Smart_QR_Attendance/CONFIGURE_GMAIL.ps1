$ErrorActionPreference = 'Stop'
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EnvPath = Join-Path $ProjectDir '.env'

Write-Host ''
Write-Host 'SMART QR ATTENDANCE - GMAIL OTP SETUP' -ForegroundColor Cyan
Write-Host 'Sender account: smartqr06@gmail.com'
Write-Host 'Enter a NEW Google App Password (not your normal Gmail password).'
Write-Host 'The input will be masked and saved only in this project''s local .env file.'
Write-Host ''

$secure = Read-Host 'Google App Password' -AsSecureString
$ptr = [IntPtr]::Zero
$appPassword = $null
try {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $appPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
    $appPassword = ($appPassword -replace '\s', '')
    if ($appPassword.Length -ne 16) {
        throw 'The App Password must contain 16 characters after removing spaces. No .env changes were made.'
    }

    $updates = [ordered]@{
        'APP_ENV' = 'development'
        'OTP_DELIVERY_MODE' = 'smtp'
        'SMTP_HOST' = 'smtp.gmail.com'
        'SMTP_PORT' = '587'
        'SMTP_EMAIL' = 'smartqr06@gmail.com'
        'SMTP_PASSWORD' = $appPassword
        'SMTP_USE_TLS' = 'true'
    }

    $lines = @()
    if (Test-Path -LiteralPath $EnvPath) {
        $lines = @(Get-Content -LiteralPath $EnvPath -ErrorAction Stop)
    }
    $written = @{}
    $output = foreach ($line in $lines) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=') {
            $key = $Matches[1]
            if ($updates.Contains($key)) {
                if (-not $written.ContainsKey($key)) {
                    $written[$key] = $true
                    "$key=$($updates[$key])"
                }
            } else {
                $line
            }
        } else {
            $line
        }
    }
    foreach ($key in $updates.Keys) {
        if (-not $written.ContainsKey($key)) {
            $output += "$key=$($updates[$key])"
        }
    }
    Set-Content -LiteralPath $EnvPath -Value $output -Encoding UTF8
    Write-Host ''
    Write-Host 'Gmail SMTP settings saved locally.' -ForegroundColor Green
    Write-Host 'The app will send registration, login, and password-recovery OTPs through Gmail.'
    Write-Host 'Next: double-click INSTALL_AND_RUN.bat and check the recipient inbox (and Spam).' 
    Write-Host 'Do not share the .env file or upload it with the project ZIP.' -ForegroundColor Yellow
}
catch {
    Write-Host "Setup failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    if ($ptr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
    }
    $appPassword = $null
    if ($secure) { $secure.Dispose() }
}
