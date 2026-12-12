# The lab's Bonsai setup is one copy in coen-rigs (coen_rigs\scripts\setup-bonsai.ps1): it runs here from the coen-rigs
# this repository pins, so every workflow sets Bonsai up alike and a fix reaches all of them with the pin.
# uv sync --locked installs uv.lock as committed and fails rather than rewrite it, so a rig never changes the pins.
$repo = Split-Path -Parent $PSScriptRoot
if ($env:UV_PROJECT_ENVIRONMENT) {
    # The setup below and NuGet.config's coen-rigs source both take the venv at <repo>\.venv.
    [Console]::Error.WriteLine("UV_PROJECT_ENVIRONMENT is set ($env:UV_PROJECT_ENVIRONMENT), so uv would put the venv there, not in ${repo}\.venv where Bonsai's setup needs it: unset it and run this again.")
    exit 1
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    [Console]::Error.WriteLine("uv is not on PATH, so Bonsai was not set up in ${repo}: install uv and run this again.")
    exit 1
}
& uv sync --locked --project $repo -q
if ($LASTEXITCODE -ne 0) {
    [Console]::Error.WriteLine("uv sync --locked failed in ${repo} (exit $LASTEXITCODE), so Bonsai was not set up: run uv sync --locked there to see why.")
    exit 1
}
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo '.venv\Lib\site-packages\coen_rigs\scripts\setup-bonsai.ps1') -Environment $PSScriptRoot
exit $LASTEXITCODE
