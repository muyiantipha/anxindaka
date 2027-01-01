# 把项目源码经 GitHub REST API（Git Data API）整体发布到仓库的一个提交里（本机没装 git 时用）
# 用法：  .\tools\push_github.ps1                          # 默认 owner=muyiantipha repo=anxindaka
#         .\tools\push_github.ps1 -Message "更新说明"
# 令牌放在项目根目录 .gh_token 文件里（不要提交），或设置环境变量 GITHUB_TOKEN
param(
    [string]$Owner = "muyiantipha",
    [string]$Repo = "anxindaka",
    [string]$Message = "更新源码",
    [string]$Branch = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$tokenFile = Join-Path $root ".gh_token"
$token = if ($env:GITHUB_TOKEN) { $env:GITHUB_TOKEN } else { (Get-Content -Raw $tokenFile).Trim() }
$headers = @{
    Authorization          = "token $token"
    "User-Agent"           = "axdk-deploy"
    Accept                 = "application/vnd.github+json"
    "X-GitHub-Api-Version" = "2022-11-28"
}

function Invoke-GH([string]$Method, [string]$Path, $BodyObj = $null) {
    $uri = "https://api.github.com$Path"
    $params = @{ Method = $Method; Uri = $uri; Headers = $headers; TimeoutSec = 120 }
    if ($null -ne $BodyObj) {
        $json = $BodyObj | ConvertTo-Json -Depth 8
        $params.Body = [System.Text.Encoding]::UTF8.GetBytes($json)
        $params.ContentType = "application/json; charset=utf-8"
    }
    return Invoke-RestMethod @params
}

# 1) 确保仓库存在
$repoInfo = $null
try {
    $repoInfo = Invoke-GH GET "/repos/$Owner/$Repo"
    Write-Output "repo exists: $Owner/$Repo"
} catch {
    $repoInfo = Invoke-GH POST "/user/repos" @{
        name        = $Repo
        description = "安心打卡 · 中南大学智慧学工平安打卡托管"
        private     = $false
        auto_init   = $false
    }
    Write-Output "repo created: $Owner/$Repo"
}
if (-not $Branch) { $Branch = $repoInfo.default_branch }

# 2) 收集要上传的文件（跳过虚拟环境 / 数据 / 打包产物 / 密钥）
$skip = '^(\.venv|data|dist|__pycache__|\.git|\.sessions)(\\|$)|\.pyc$|^\.env$|^\.gh_token$|^\.render_key$|^\.render_env$|^\.railway_env$|^\.site_session\.json$'
$files = Get-ChildItem $root -Recurse -File -Force | Where-Object { $_.FullName.Substring($root.Length + 1) -notmatch $skip }

# 3) 逐个文件建 blob
$entries = @()
foreach ($f in $files) {
    $rel = ($f.FullName.Substring($root.Length + 1) -replace '\\', '/')
    $content = [Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName))
    $blob = Invoke-GH POST "/repos/$Owner/$Repo/git/blobs" @{ content = $content; encoding = "base64" }
    $entries += @{ path = $rel; mode = "100644"; type = "blob"; sha = $blob.sha }
    Write-Output "blob $rel"
}

# 4) 建 tree（不含 base_tree：整棵树只有这些文件）→ commit（无父提交，干净历史）→ 强推分支
$tree = Invoke-GH POST "/repos/$Owner/$Repo/git/trees" @{ tree = $entries }
$commit = Invoke-GH POST "/repos/$Owner/$Repo/git/commits" @{ message = $Message; tree = $tree.sha; parents = @() }
$null = Invoke-GH PATCH "/repos/$Owner/$Repo/git/refs/heads/$Branch" @{ sha = $commit.sha; force = $true }
Write-Output "published commit $($commit.sha) to $Owner/$Repo@$Branch ; files=$($entries.Count)"
