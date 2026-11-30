param(
  [string]$PortalRoot,
  [string]$BaseUrl = 'https://127.0.0.1:5443'
)

$ErrorActionPreference = 'Stop'
$files = @('sabi.css', 'sabi.js', 'access.js', 'sabi-central.js', 'index.html')
$payload = Join-Path $PSScriptRoot 'payload'
$BaseUrl = $BaseUrl.TrimEnd('/')

function Test-PortalFolder([string]$Path) {
  return ($Path -and (Test-Path -LiteralPath (Join-Path $Path 'portal_server.py')))
}

function Resolve-PortalFolder([string]$Requested) {
  if ($Requested) {
    $resolved = (Resolve-Path -LiteralPath $Requested).Path
    if (Test-PortalFolder $resolved) { return $resolved }
    throw 'A pasta informada nao contem portal_server.py.'
  }
  if (Test-PortalFolder $PSScriptRoot) { return $PSScriptRoot }
  $candidates = @(
    (Join-Path $env:USERPROFILE 'Documents\KAYNAN\meusarquivos\meusarquivos\Organizacao'),
    'C:\Users\Administrativo\Documents\KAYNAN\meusarquivos\meusarquivos\Organizacao'
  )
  foreach ($candidate in $candidates) {
    if (Test-PortalFolder $candidate) { return $candidate }
  }
  throw 'Pasta do portal nao encontrada. Arraste a pasta do portal para cima do arquivo .bat.'
}

function Get-FileSha([string]$Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-BytesSha([byte[]]$Bytes) {
  $sha = [System.Security.Cryptography.SHA256]::Create()
  try {
    return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant()
  }
  finally {
    $sha.Dispose()
  }
}

function Copy-Bytes([string]$Source, [string]$Destination) {
  [System.IO.File]::WriteAllBytes($Destination, [System.IO.File]::ReadAllBytes($Source))
}

foreach ($file in $files) {
  $source = Join-Path $payload $file
  if (-not (Test-Path -LiteralPath $source)) { throw "Arquivo ausente no pacote: $file" }
}

$root = Resolve-PortalFolder $PortalRoot
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
[System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
$web = New-Object System.Net.WebClient
$web.Headers.Add('Cache-Control', 'no-cache')
$web.Headers.Add('User-Agent', 'Portal-Central-Sabi-Updater/1.0')
$transcriptStarted = $false

try {
  Write-Host 'Pasta do portal:' $root
  Write-Host 'Verificando o portal em execucao...'
  $null = $web.DownloadData("$BaseUrl/api/system/status")
  $liveIndex = $web.DownloadData("$BaseUrl/?central-sabi-precheck=$stamp")
  if ((Get-BytesSha $liveIndex) -ne (Get-FileSha (Join-Path $root 'index.html'))) {
    throw 'A pasta informada nao e a mesma que esta sendo servida pelo portal. Nenhum arquivo foi alterado.'
  }

  $backupParent = Join-Path $root 'backups'
  $null = New-Item -ItemType Directory -Force -Path $backupParent
  $backup = Join-Path $backupParent "central-sabi-$stamp"
  $null = New-Item -ItemType Directory -Path $backup
  foreach ($file in $files) {
    $current = Join-Path $root $file
    if (Test-Path -LiteralPath $current) {
      Copy-Item -LiteralPath $current -Destination (Join-Path $backup $file) -Force
    }
  }
  Write-Host 'Backup criado em:' $backup
  Start-Transcript -Path (Join-Path $backup 'atualizacao.log') | Out-Null
  $transcriptStarted = $true

  $copied = New-Object 'System.Collections.Generic.List[string]'
  foreach ($file in $files) {
    Copy-Bytes (Join-Path $payload $file) (Join-Path $root $file)
    $copied.Add($file)
  }

  foreach ($file in $files) {
    $target = Join-Path $root $file
    if ((Get-FileSha $target) -ne (Get-FileSha (Join-Path $payload $file))) {
      throw "Falha ao verificar o arquivo copiado: $file"
    }
    $url = if ($file -eq 'index.html') { "$BaseUrl/?central-sabi=$stamp" } else { "$BaseUrl/${file}?central-sabi=$stamp" }
    $served = $web.DownloadData($url)
    if ((Get-BytesSha $served) -ne (Get-FileSha (Join-Path $payload $file))) {
      throw "O portal ainda nao esta servindo a versao nova de $file."
    }
  }

  Write-Host ''
  Write-Host 'Atualizacao concluida com sucesso.'
  Write-Host 'Os cinco arquivos foram verificados no portal.'
  Write-Host 'Nenhum reinicio foi feito. Recarregue a aba do navegador.'
}
catch {
  Write-Warning 'A atualizacao falhou. Restaurando os arquivos anteriores...'
  if ($copied) {
    for ($i = $copied.Count - 1; $i -ge 0; $i--) {
      $file = $copied[$i]
      $saved = Join-Path $backup $file
      $target = Join-Path $root $file
      if (Test-Path -LiteralPath $saved) {
        Copy-Bytes $saved $target
      }
      elseif (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Force
      }
    }
  }
  throw
}
finally {
  $web.Dispose()
  if ($transcriptStarted) { Stop-Transcript | Out-Null }
}
