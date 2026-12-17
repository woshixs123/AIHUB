# 读取根 .env 中指定键的值。处理 UTF-8 BOM、CRLF、首尾空白与成对引号，
# 避免 BOM 吞掉第一个变量或路径带引号被写进 nginx 配置。
function Get-DotEnvValue([string] $Path, [string] $Name) {
    if (-not (Test-Path $Path)) { return '' }
    $text = [IO.File]::ReadAllText($Path)
    if ($text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) {
        $text = $text.Substring(1)
    }
    $found = ''
    foreach ($line in ($text -split "`r?`n")) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) { continue }
        $eq = $trimmed.IndexOf('=')
        if ($eq -lt 1) { continue }
        $key = $trimmed.Substring(0, $eq).Trim()
        if ($key -ne $Name) { continue }
        $value = ($trimmed.Substring($eq + 1).Trim() -replace '\s+#.*$', '').Trim()
        if ($value.Length -ge 2) {
            $first = $value[0]
            $last = $value[$value.Length - 1]
            if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        $found = $value
    }
    return $found
}


function Get-AihubPort([string] $Path, [string] $Name, [int] $Default) {
    $value = Get-DotEnvValue $Path $Name
    if ($value -eq '') { return $Default }
    if ($value -notmatch '^[0-9]{1,5}$' -or [int]$value -lt 1 -or [int]$value -gt 65535) {
        throw "$Name 必须是 1 到 65535 的端口号。"
    }
    return [int]$value
}
