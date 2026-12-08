<#
    Opens port 8765 to tailnet peers only. Run this ONCE, elevated:

        Start-Process powershell -Verb RunAs -ArgumentList ('-ExecutionPolicy Bypass -File "{0}"' -f $PSCommandPath)

    Why it is needed: Windows applies firewall rules per interface profile. The home Wi-Fi
    here is classified Public and already has Python allow rules, which is why the phone
    works on the same network. The Tailscale adapter is classified Private, where no such
    rule exists and the default inbound action is block - so without this, the dashboard is
    reachable at home and nowhere else, with no error to explain why.

    The rule is scoped to the tailnet address ranges (100.64.0.0/10 and fd7a:115c:a1e0::/48),
    so this does not open 8765 to any real network you join.
#>

$ErrorActionPreference = 'Stop'

$principal = New-Object Security.Principal.WindowsPrincipal(
    [Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "This needs to run as Administrator - firewall rules cannot be added otherwise."
}

$name = 'JobQuest (Tailscale)'
Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue |
    Remove-NetFirewallRule -ErrorAction SilentlyContinue

New-NetFirewallRule -DisplayName $name `
    -Description 'Lets phones and other tailnet devices reach the JobQuest dashboard.' `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 `
    -Profile Private `
    -RemoteAddress '100.64.0.0/10', 'fd7a:115c:a1e0::/48' | Out-Null

Write-Host "Added firewall rule '$name' (TCP 8765, Private profile, tailnet ranges only)." -ForegroundColor Green
