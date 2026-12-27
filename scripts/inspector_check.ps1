<#
.SYNOPSIS
  Drive all eight MCP tools through the official MCP Inspector CLI (an external client, not this codebase),
  in a real order flow: search -> menu -> add -> view -> preview -> place -> track -> cancel, plus the
  negative checks place_order without a valid confirmation and a call without a token. Prints no tokens.
.EXAMPLE
  .\scripts\inspector_check.ps1 -BaseUrl https://twiggy-genie-production-506e9502.up.railway.app
#>
param([Parameter(Mandatory)][string]$BaseUrl, [string]$City = "Bengaluru")
$ErrorActionPreference = "Stop"
$BaseUrl = $BaseUrl.TrimEnd("/")
$Mcp = "$BaseUrl/mcp"
$Inspector = @("-y", "@modelcontextprotocol/inspector@2.13.0", "--cli", $Mcp, "--transport", "http")

$profile = @{ diet = "veg"; allergens = @("peanut"); city = $City; budget = 500 } | ConvertTo-Json -Compress
$token = (Invoke-RestMethod -Method Post "$BaseUrl/api/eval/token" -ContentType "application/json" -Body $profile).token
$auth = "Authorization: Bearer $token"
$results = [System.Collections.Generic.List[object]]::new()

$Npx = (Get-Command npx.cmd).Source

function Invoke-Inspector([string[]]$Extra, [switch]$NoAuth) {
    # A plain process, not PowerShell's native-command pipeline: Windows PowerShell 5.1 wraps long stderr lines,
    # which would break the Inspector's JSON. Tool errors arrive on stderr and are results here, not failures.
    $headerArgs = if ($NoAuth) { @() } else { @("--header", $auth) }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Npx
    $psi.Arguments = (@($Inspector) + $headerArgs + $Extra | ForEach-Object { '"' + $_.Replace('"', '\"') + '"' }) -join " "
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $proc = [System.Diagnostics.Process]::Start($psi)
    $stdout = $proc.StandardOutput.ReadToEndAsync()
    $stderr = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    # stdout carries the tool result (even for isError); stderr carries the Inspector's own summary.
    $text = $stdout.Result
    if ($text.IndexOf("{") -lt 0) { $text = $stderr }
    return @{ Exit = $proc.ExitCode; Text = $text }
}

function Get-JsonText([string]$Text) {
    # Node can print a libuv assertion after the JSON on Windows; keep only the JSON object.
    $start = $Text.IndexOf("{"); $end = $Text.LastIndexOf("}")
    return $Text.Substring($start, $end - $start + 1)
}

function Invoke-Tool([string]$Name, [hashtable]$ToolArgs = @{}) {
    $pairs = @()
    foreach ($k in $ToolArgs.Keys) { $pairs += "$k=$($ToolArgs[$k])" }
    $extra = @("--method", "tools/call", "--tool-name", $Name)
    if ($pairs) { $extra += "--tool-arg"; $extra += $pairs }
    $r = Invoke-Inspector $extra
    $parsed = (Get-JsonText $r.Text) | ConvertFrom-Json
    if ($parsed.structuredContent) { return $parsed.structuredContent }
    return [pscustomobject]@{ ok = $false; data = $null; error = [pscustomobject]@{ code = "$($parsed.error.code)" } }
}

function Add-Result([string]$Check, [bool]$Ok, [string]$Note) {
    $results.Add([pscustomobject]@{ Check = $Check; Result = $(if ($Ok) { "PASS" } else { "FAIL" }); Note = $Note })
}

$list = Invoke-Inspector @("--method", "tools/list")
$names = (((Get-JsonText $list.Text) | ConvertFrom-Json).tools | ForEach-Object name | Sort-Object) -join ","
Add-Result "tools/list" ($names -eq "add_to_cart,cancel_order,get_menu,place_order,preview_order,search_restaurants,track_order,view_cart") $names

$s = Invoke-Tool "search_restaurants" @{ query = "dosa" }
$dish = $s.data.results[0].top_dishes[0]
Add-Result "search_restaurants" ($s.ok -and $dish) "$($s.data.results.Count) restaurants; first safe dish $($dish.dish_id) Rs $($dish.price_inr), allergens [$($dish.allergens -join ',')]"

$m = Invoke-Tool "get_menu" @{ restaurant_id = $s.data.results[0].restaurant_id }
$blocked = @($m.data.dishes | Where-Object { -not $_.orderable }).Count
Add-Result "get_menu" ($m.ok -and $m.data.dishes.Count -gt 0) "$($m.data.dishes.Count) dishes, $blocked blocked for this profile"

$a = Invoke-Tool "add_to_cart" @{ dish_id = $dish.dish_id; quantity = 1; replace_cart = "true" }
Add-Result "add_to_cart" $a.ok "cart total Rs $($a.data.cart.total_inr)$($a.data.total_inr)"

$v = Invoke-Tool "view_cart"
Add-Result "view_cart" ($v.ok -and $v.data.lines.Count -eq 1) "$($v.data.lines.Count) line(s)"

$bad = Invoke-Tool "place_order" @{ confirmation_id = "cf_" + ("A" * 43) }
Add-Result "place_order rejects a fake confirmation_id" (-not $bad.ok) "$($bad.error.code)"

$p = Invoke-Tool "preview_order"
Add-Result "preview_order" ($p.ok -and $p.data.confirmation_id) "total Rs $($p.data.total_inr), confirmation id returned"

$o = Invoke-Tool "place_order" @{ confirmation_id = $p.data.confirmation_id }
Add-Result "place_order" ($o.ok -and $o.data.order_id) "status $($o.data.status)"

$replay = Invoke-Tool "place_order" @{ confirmation_id = $p.data.confirmation_id }
Add-Result "place_order replay is idempotent" ($replay.data.order_id -eq $o.data.order_id) "same order id: $($replay.data.order_id -eq $o.data.order_id)"

$c = Invoke-Tool "cancel_order" @{ order_id = $o.data.order_id; reason = "inspector check" }
# Cancelling is allowed only while PLACED or ACCEPTED; a refusal once the kitchen has started is also correct.
$cancelOk = $c.ok -or $c.error.code -eq "NOT_CANCELLABLE"
Add-Result "cancel_order" $cancelOk "$(if ($c.ok) { "status $($c.data.status)" } else { $c.error.code })"

$tr = Invoke-Tool "track_order" @{ order_id = $o.data.order_id }
Add-Result "track_order" $tr.ok "status $($tr.data.status), $($tr.data.timeline.Count) timeline events"

$other = (Invoke-RestMethod -Method Post "$BaseUrl/api/eval/token" -ContentType "application/json" -Body $profile).token
$savedAuth = $auth; $auth = "Authorization: Bearer $other"
$x = Invoke-Tool "track_order" @{ order_id = $o.data.order_id }
$auth = $savedAuth
Add-Result "another user cannot track this order" (-not $x.ok) "$($x.error.code)"

$noauth = Invoke-Inspector @("--method", "tools/list") -NoAuth
Add-Result "no token is refused" ($noauth.Exit -ne 0 -or $noauth.Text -match "401|Unauthorized") "exit $($noauth.Exit)"

$results | Format-Table -AutoSize | Out-String -Width 200
$failed = @($results | Where-Object Result -eq "FAIL").Count
Write-Host "Inspector 2.13.0 against $Mcp : $($results.Count - $failed)/$($results.Count) passed"
exit $failed
