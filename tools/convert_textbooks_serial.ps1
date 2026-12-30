# 教材批量转换 · 串行版（C）
#
# 为什么要有这一版：本机的 WorkBuddy 会话里 `Start-Process` 创建子进程会被拦，返回 null，
# 于是并发驱动只能"看起来在跑"。而 `& powershell -File ...` 是同步调用，不受这个限制。
# 代价是串行：一本转完再下一本。对 100 本级别的批量，串行反而更好估时、更好定位坏书。
#
# 说明：历史转换驱动（-DropImages 旧流程）；现行教材 md/assets/PDF 已入库，重跑前先备份。
#       MinerU 路径用环境变量 PDF2MD_SCRIPT 指定。
# 用法（在仓库根目录执行）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\convert_textbooks_serial.ps1
#   ... -Skip math_xb2.pdf
#   ... -Force

param(
  [string]$Src = '',
  [string]$Out = '',
  [string]$Pdf2Md = '',
  [string[]]$Skip = @(),
  [switch]$Force,
  [int]$MaxAttempts = 2,
  [int]$MinMdKB = 30
)

$ErrorActionPreference = 'Continue'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $Src) { $Src = Join-Path $repoRoot 'data\textbooks\_stage' }
if (-not $Out) { $Out = Join-Path $repoRoot 'data\textbooks\_md' }
if (-not $Pdf2Md) { $Pdf2Md = $env:PDF2MD_SCRIPT }
if (-not $Pdf2Md) { throw '请设置环境变量 PDF2MD_SCRIPT 指向 MinerU 的 pdf2md.ps1，或传 -Pdf2Md <路径>' }
$pdf2md = $Pdf2Md
# 日志跟着输出目录走，教材和真题共用这套驱动
$logDir = Join-Path (Split-Path -Parent $Out) '_logs'
New-Item -ItemType Directory -Force -Path $Out | Out-Null
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$statusFile = Join-Path $Out '_driver.log'
$ledgerFile = Join-Path $Out '_manifest.jsonl'

function Log($msg) {
  $line = "{0}  {1}" -f (Get-Date -Format 'MM-dd HH:mm:ss'), $msg
  Add-Content -LiteralPath $statusFile -Value $line -Encoding UTF8
  Write-Output $line
}
function Ledger($obj) {
  Add-Content -LiteralPath $ledgerFile -Value ($obj | ConvertTo-Json -Compress -Depth 3) -Encoding UTF8
}

if (-not (Test-Path $pdf2md)) { throw "找不到转换器：$pdf2md" }

$todo = @(Get-ChildItem -LiteralPath $Src -File -Filter *.pdf | Sort-Object Length | Where-Object {
  $f = $_
  if ($Skip -contains $f.Name) { return $false }
  $md = Join-Path $Out ([IO.Path]::GetFileNameWithoutExtension($f.Name) + '.md')
  if (-not $Force -and (Test-Path $md)) {
    $mi = Get-Item $md
    if ($mi.LastWriteTime -gt $f.LastWriteTime -and $mi.Length -ge ($MinMdKB * 1KB)) {
      Log ("SKIP {0}（md 已比源新且过体积门槛）" -f $f.Name)
      return $false
    }
    Log ("REQUEUE {0}（已有 md 但时间/体积不过关）" -f $f.Name)
  }
  return $true
})

Log ("START serial queue={0}" -f $todo.Count)

foreach ($f in $todo) {
  $base = [IO.Path]::GetFileNameWithoutExtension($f.Name)
  $md = Join-Path $Out ($base + '.md')
  $ok = $false
  $lastKb = 0

  for ($a = 1; $a -le $MaxAttempts; $a++) {
    $tier = if ($a -eq 1) { 'standard' } else { 'advanced' }
    $log = Join-Path $logDir ("serial-{0}.a{1}.log" -f $base, $a)
    Log ("BEGIN {0} tier={1} attempt={2}" -f $f.Name, $tier, $a)
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    # 同步调用：这一行跑完才继续，天然不会重复起进程、不会抢显存
    & powershell -NoProfile -ExecutionPolicy Bypass -File $pdf2md -Source $f.FullName -Out $Out -DropImages -Tier $tier *>> $log
    $code = $LASTEXITCODE
    $sw.Stop()
    $min = [math]::Round($sw.Elapsed.TotalMinutes, 1)
    $lastKb = if (Test-Path $md) { [math]::Round((Get-Item $md).Length / 1KB) } else { 0 }

    if ($code -eq 0 -and $lastKb -ge $MinMdKB) {
      $ok = $true
      Log ("DONE {0} exit={1} mdKB={2} min={3} tier={4}" -f $f.Name, $code, $lastKb, $min, $tier)
      Ledger ([ordered]@{
        file = $f.Name; md = ($base + '.md'); mdKB = $lastKb; minutes = $min
        tier = $tier; attempts = $a; exit = $code; status = 'ok'; at = (Get-Date).ToString('s')
      })
      break
    }
    Log ("RETRY? {0} exit={1} mdKB={2}（attempt {3}/{4}）" -f $f.Name, $code, $lastKb, $a, $MaxAttempts)
  }

  if (-not $ok) {
    Log ("FAIL {0} mdKB={1}" -f $f.Name, $lastKb)
    Ledger ([ordered]@{
      file = $f.Name; md = ($base + '.md'); mdKB = $lastKb; minutes = 0
      tier = 'advanced'; attempts = $MaxAttempts; exit = -1; status = 'failed'
      at = (Get-Date).ToString('s')
    })
  }
}
Log 'ALL DONE'
