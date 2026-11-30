<#
.SYNOPSIS
  Install the owner's READ-ONLY Kalshi API key for the Smart Scalp account sync on Oracle, without ever
  displaying it. Run it yourself:
    powershell -ExecutionPolicy Bypass -File deploy\windows\Install-ScalpReadOnlyKey.ps1 -KeyFile "C:\Users\dj_he\Downloads\kalshi-readonly.key" -KeyId "<key id>"
.DESCRIPTION
  * Streams the private key over SSH (stdin) into ~/.config/kalshi-scalp-readonly.pem with umask 077 (mode 0600);
    the key never appears in a command line, a log, the console or the repository.
  * Writes ~/.config/kalshi-scalp-readonly.env (mode 0600) with the key id and key path.
  * Runs scalp_account.py --check: it must print READ_ONLY_VERIFIED. A key with any write scope is refused, and this
    script then REMOVES both files again so a trading-capable key is never left on the server.
  * Never places, cancels or modifies orders. Delete the local key file afterwards if you like.
#>
param(
  [Parameter(Mandatory = $true)][string]$KeyFile,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_-]{1,200}$')][string]$KeyId,
  [string]$SshKey = "$HOME\.ssh\oracle-codespace-deploy",
  [string]$Target = "opc@129.146.120.195"
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $KeyFile -PathType Leaf)) { throw "Key file not found: $KeyFile" }
$first = Get-Content -LiteralPath $KeyFile -TotalCount 1
if ($first -notmatch '^-----BEGIN (RSA |EC |)PRIVATE KEY-----$') { throw "The file does not look like a PEM private key (first line check only; nothing was sent)." }
$ssh = @('-i', $SshKey, '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', $Target)
$remote = @"
set -euo pipefail
umask 077
mkdir -p ~/.config
cat > ~/.config/kalshi-scalp-readonly.pem.new
chmod 600 ~/.config/kalshi-scalp-readonly.pem.new
mv ~/.config/kalshi-scalp-readonly.pem.new ~/.config/kalshi-scalp-readonly.pem
printf 'KALSHI_READONLY_KEY_ID=%s\nKALSHI_READONLY_KEY_FILE=/home/opc/.config/kalshi-scalp-readonly.pem\n' '$KeyId' > ~/.config/kalshi-scalp-readonly.env.new
chmod 600 ~/.config/kalshi-scalp-readonly.env.new
mv ~/.config/kalshi-scalp-readonly.env.new ~/.config/kalshi-scalp-readonly.env
if ~/kalshi-ai-trading-bot/.venv/bin/python -P ~/dual-ai-alerts/scalp_code/scripts/scalp_account.py --check; then
  echo "`$(date -u +%FT%TZ) read-only Kalshi key installed for kalshi-scalp-account (verified read-only)" >> ~/dual-ai-alerts/OPS_CHANGES.log
  echo "OK: the account sync picks the key up within a second (no restart needed)."
else
  rm -f ~/.config/kalshi-scalp-readonly.env ~/.config/kalshi-scalp-readonly.pem
  echo "REFUSED: key not verified read-only; both files were removed from the server." >&2
  exit 1
fi
"@
# key bytes go through stdin only
Get-Content -LiteralPath $KeyFile -Raw | & ssh @ssh $remote
