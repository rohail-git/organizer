<#
.SYNOPSIS
    Verify no private cache/output files are tracked, push to GitHub, and deploy to Vercel production.
#>
param(
    [string]$CommitMessage = ""
)

$ErrorActionPreference = "Stop"

# Safety check: ensure no personal media/cache/output files are staged or tracked
$trackedPrivate = git ls-files cache output .venv .vercel
if ($trackedPrivate) {
    Write-Error "Refusing to deploy: private files are tracked by git:`n$trackedPrivate"
    exit 1
}

if ($CommitMessage) {
    git add -A
    $staged = git diff --cached --name-only
    if ($staged) {
        git commit -m $CommitMessage
    } else {
        Write-Output "No changes to commit."
    }
}

Write-Output "Pushing to GitHub (origin main)..."
git push origin main

Write-Output "Deploying web app to Vercel production..."
vercel --prod --yes
