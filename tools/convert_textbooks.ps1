# 教材 / 题库批量转换驱动 v2（C）
#
# 与 v1 的区别（都是为了后续上百本数据）：
#   1. 加台账 _manifest.jsonl：每本一本一行，记 tier/耗时/体积/退出码/状态，事后可核账
#   2. 跳过条件收紧：md 必须比源新、且体积过门槛，否则重转（防半成品冒充成品）
#   3. 起任务前查显存，低于阈值就等（防公式密集的书把并发顶爆）
#   4. 失败自动降级重试一次（standard → advanced）
#   5. Start-Process 失败会显式报错，不再静默写空 pid
#
# 说明：历史转换驱动（-DropImages 旧流程）；现行教材 md/assets/PDF 已入库，重跑前先备份。
#       MinerU 路径用环境变量 PDF2MD_SCRIPT 指定。
# 用法（在仓库根目录执行）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\convert_textbooks.ps1 -Workers 2
#   powershell ... -Skip math_xb2.pdf          # 排除已在别处转换的书
#   powershell ... -Force                       # 忽略已有产物，全部重转

param(
  [int]$Workers = 2,
  [string]$Src = '',
  [string]$Out = '',
  [string]$Pdf2Md = '',
  [string[]]$Skip = @(),
  [switch]$Force,
  [int]$MinFreeMiB = 6000,   # 显存低于这个值就不起新任务
  [int]$MaxAttempts = 2,     # 1 = 不重试
  [int]$MinMdKB = 30         # 教材 md 小于这个体积判为半成品
)

$ErrorActionPreference = 'Continue'
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $Src) { $Src = Join-Path $repoRoot 'data\textbooks\_stage' }
if (-not $Out) { $Out = Join-Path $repoRoot 'data\textbooks\_md' }
if (-not $Pdf2Md) { $Pdf2Md = $env:PDF2MD_SCRIPT }
if (-not $Pdf2Md) { throw '请设置环境变量 PDF2MD_SCRIPT 指向 MinerU 的 pdf2md.ps1，或传 -Pdf2Md <路径>' }
$pdf2md = $Pdf2Md
$logDir = Join-Path $repoRoot 'data\textbooks\_logs'
New-Item -ItemType Directory -Force -Path $Out | Out-Null
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$statusFile = Join-Path $Out '_driver.log'
$ledgerFile = Join-Path $Out '_manifest.jsonl'

function Log($msg) {
  Add-Content -LiteralPath $statusFile -Value ("{0}  {1}" -f (Get-Date -Format 'MM-dd HH:mm:ss'), $msg) -Encoding UTF8
}
function Ledger($obj) {
  Add-Content -LiteralPath $ledgerFile -Value ($obj | ConvertTo-Json -Compress -Depth 3) -Encoding UTF8
}
function GpuFree {
  try {
    $v = & nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>$null
    return [int](($v -split "`n")[0].Trim())
  }
  catch { return 99999 }
}

if (-not (Test-Path $pdf2md)) { throw "找不到转换器：$pdf2md" }

$queue = [System.Collections.Generic.Queue[object]]::new()
$skipped = 0
foreach ($f in (Get-ChildItem -LiteralPath $Src -File -Filter *.pdf | Sort-Object Length)) {
  if ($Skip -contains $f.Name) { continue }
  $md = Join-Path $Out ([IO.Path]::GetFileNameWithoutExtension($f.Name) + '.md')
  if (-not $Force -and (Test-Path $md)) {
    $mi = Get-Item $md
    if ($mi.LastWriteTime -gt $f.LastWriteTime -and $mi.Length -ge ($MinMdKB * 1KB)) {
      $skipped++
      Log ("SKIP {0}（md 已比源新且过体积门槛）" -f $f.Name)
      continue
    }
    Log ("REQUEUE {0}（已有 md 但时间/体积不过关）" -f $f.Name)
  }
  $queue.Enqueue([pscustomobject]@{ file = $f; attempt = 1; tier = 'standard' })
}

Log ("START queue={0} skipped={1} workers={2} free={3}MiB" -f $queue.Count, $skipped, $Workers, (GpuFree))
$running = @()

while ($queue.Count -gt 0 -or $running.Count -gt 0) {
  while ($queue.Count -gt 0 -and $running.Count -lt $Workers) {
    $free = GpuFree
    if ($free -lt $MinFreeMiB) {
      Log ("WAIT gpu_free={0}MiB < {1}MiB，30s 后再试" -f $free, $MinFreeMiB)
      break
    }
    $job = $queue.Dequeue()
    $f = $job.file
    $base = [IO.Path]::GetFileNameWithoutExtension($f.Name)
    $so = Join-Path $logDir ("drv-{0}.a{1}.out.log" -f $base, $job.attempt)
    $se = Join-Path $logDir ("drv-{0}.a{1}.err.log" -f $base, $job.attempt)
    $argLine = '-NoProfile -ExecutionPolicy Bypass -File "' + $pdf2md + '" -Source "' + $f.FullName +
               '" -Out "' + $Out + '" -DropImages -Tier ' + $job.tier
    $p = Start-Process -FilePath 'powershell' -ArgumentList $argLine -WindowStyle Hidden -PassThru `
                       -RedirectStandardOutput $so -RedirectStandardError $se
    if ($null -eq $p) {
      # 只有沙箱或权限问题会走到这里。绝不能当成功继续。
      Log ("ERROR Start-Process 返回空 {0}（大概率沙箱拦截，本文件跳过）" -f $f.Name)
      Ledger ([ordered]@{ file = $f.Name; status = 'launcher_blocked'; at = (Get-Date).ToString('s') })
      continue
    }
    $running += [pscustomobject]@{ proc = $p; job = $job; started = Get-Date }
    Log ("LAUNCH {0} tier={1} attempt={2} pid={3}" -f $f.Name, $job.tier, $job.attempt, $p.Id)
  }

  Start-Sleep -Seconds 30
  $still = @()
  foreach ($r in $running) {
    if (-not $r.proc.HasExited) { $still += $r; continue }

    $job = $r.job
    $f = $job.file
    $base = [IO.Path]::GetFileNameWithoutExtension($f.Name)
    $md = Join-Path $Out ($base + '.md')
    $code = $r.proc.ExitCode
    $kb = if (Test-Path $md) { [math]::Round((Get-Item $md).Length / 1KB) } else { 0 }
    $min = [math]::Round(((Get-Date) - $r.started).TotalMinutes, 1)
    $ok = ($code -eq 0) -and ($kb -ge $MinMdKB)

    if ($ok) {
      Log ("DONE {0} exit={1} mdKB={2} min={3} tier={4}" -f $f.Name, $code, $kb, $min, $job.tier)
      Ledger ([ordered]@{
        file = $f.Name; md = ($base + '.md'); mdKB = $kb; minutes = $min
        tier = $job.tier; attempts = $job.attempt; exit = $code; status = 'ok'
        at = (Get-Date).ToString('s')
      })
    }
    elseif ($job.attempt -lt $MaxAttempts) {
      Log ("RETRY {0} exit={1} mdKB={2}（改 advanced 重来）" -f $f.Name, $code, $kb)
      $queue.Enqueue([pscustomobject]@{ file = $f; attempt = $job.attempt + 1; tier = 'advanced' })
    }
    else {
      Log ("FAIL {0} exit={1} mdKB={2}" -f $f.Name, $code, $kb)
      Ledger ([ordered]@{
        file = $f.Name; md = ($base + '.md'); mdKB = $kb; minutes = $min
        tier = $job.tier; attempts = $job.attempt; exit = $code; status = 'failed'
        at = (Get-Date).ToString('s')
      })
    }
  }
  $running = @($still)
}
Log 'ALL DONE'
