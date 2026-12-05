<#
.SYNOPSIS
  Install an initial read-only Kalshi key for Smart Scalp. An existing setup is preserved.
.DESCRIPTION
  The PEM is sent through pinned SSH stdin. Oracle verifies it from a private staging
  directory before making any settings visible to the account worker.
#>
param(
  [Parameter(Mandatory = $true)][string]$KeyFile,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_-]{1,200}$')][string]$KeyId,
  [string]$SshKey = "$HOME\.ssh\oracle-codespace-deploy",
  [ValidatePattern('^[A-Za-z0-9_-]+@[A-Za-z0-9.:-]+$')][string]$Target = "opc@129.146.120.195"
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $KeyFile -PathType Leaf)) { throw "Kalshi key file not found." }
if (-not (Test-Path -LiteralPath $SshKey -PathType Leaf)) { throw "SSH identity file not found." }
$first = Get-Content -LiteralPath $KeyFile -TotalCount 1
if ($first -notmatch '^-----BEGIN (RSA |)PRIVATE KEY-----$') { throw "Expected an unencrypted PEM." }

$remote = @'
set -euo pipefail
umask 077
config="$HOME/.config"
mkdir -p "$config"
exec 9>"$config/.kalshi-scalp-key.lock"
flock -n 9 || { echo "REFUSED: another key installation is running." >&2; exit 1; }
env_path="$config/kalshi-scalp-readonly.env"
pem_path="$config/kalshi-scalp-readonly.pem"
if [[ -e "$env_path" || -L "$env_path" || -e "$pem_path" || -L "$pem_path" ]]; then
    echo "REFUSED: an existing or incomplete setup needs review. Existing files were preserved." >&2
    exit 1
fi
stage=$(mktemp -d "$config/.kalshi-scalp-key.XXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cat > "$stage/key.pem"
chmod 600 "$stage/key.pem"
printf 'KALSHI_READONLY_KEY_ID=%s\nKALSHI_READONLY_KEY_FILE=%s\n' '__KEY_ID__' "$stage/key.pem" > "$stage/verify.env"
chmod 600 "$stage/verify.env"
KALSHI_READONLY_ENV="$stage/verify.env" "$HOME/kalshi-ai-trading-bot/.venv/bin/python" -P \
    "$HOME/dual-ai-alerts/scalp_code/scripts/scalp_account.py" --check
printf 'KALSHI_READONLY_KEY_ID=%s\nKALSHI_READONLY_KEY_FILE=%s\n' '__KEY_ID__' "$pem_path" > "$stage/publish.env"
chmod 600 "$stage/publish.env"
ln -- "$stage/key.pem" "$pem_path"
ln -- "$stage/publish.env" "$env_path"
echo "OK: verified read-only settings published."
'@
$remote = ($remote -replace '__KEY_ID__', $KeyId) -replace "`r`n", "`n"
$bootstrap = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remote))
# Only the Bash bootstrap is encoded into the command. The PEM uses SSH stdin.
$remoteCommand = "bash <(printf %s $bootstrap | base64 -d)"
$ssh = @('-T', '-i', $SshKey, '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes')
Get-Content -LiteralPath $KeyFile -Raw | & ssh.exe @ssh -- $Target $remoteCommand
if ($LASTEXITCODE -ne 0) { throw "The verified key setup did not complete." }
