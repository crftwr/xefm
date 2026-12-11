<#
.SYNOPSIS
    Replace or remove an install folder without leaving it half deleted.

.DESCRIPTION
    Dot-sourced by install_zip.ps1 and build.ps1 -Install. Both used to
    Remove-Item -Recurse the old install before putting the new one in place.
    When any process had the folder as its current directory - an app opened
    from XeFM inherits XeFM's - Remove-Item deleted every file inside and then
    failed on the folder itself, leaving an empty install (#1174).

    So the old folder is first renamed aside. A rename of a folder in use fails
    as a whole, which leaves the install untouched, and the new one goes in only
    after it succeeded. The aside copy is deleted last; if that fails, the new
    install is already complete and the leftover is reported.

    The caller defines Info, Warn and Fail.
#>

function Get-InUseMessage ($dir, $err) {
    return ("Could not move $dir aside: $err`n" +
            "Nothing was changed. A program is using that folder or a file in it: " +
            "XeFM itself, or an app started from XeFM that still has the folder as " +
            "its current directory (an editor, a document, a terminal). Close it and " +
            "run this again. For a machine-wide install, run from an elevated shell.")
}

# Rename $dir to a sibling "<name>.old-<timestamp>" and return that path, or
# fail with nothing changed.
function Move-InstallAside ($dir) {
    $leaf = (Split-Path $dir -Leaf) + '.old-' + (Get-Date -Format 'yyyyMMddHHmmss')
    try {
        Rename-Item -LiteralPath $dir -NewName $leaf -ErrorAction Stop
    } catch {
        Fail (Get-InUseMessage $dir $_.Exception.Message)
    }
    return (Join-Path (Split-Path $dir -Parent) $leaf)
}

# Put the aside copy back after a failed install, removing what the failed
# install left at $dir.
function Restore-InstallAside ($dir, $aside) {
    if (-not $aside) { return }
    if (Test-Path -LiteralPath $dir) {
        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
    }
    try {
        Rename-Item -LiteralPath $aside -NewName (Split-Path $dir -Leaf) -ErrorAction Stop
        Info "Restored the previous install at $dir"
    } catch {
        Warn "The previous install is still at $aside : $($_.Exception.Message)"
    }
}

function Remove-InstallAside ($aside) {
    if (-not $aside) { return }
    try {
        Remove-Item -LiteralPath $aside -Recurse -Force -ErrorAction Stop
    } catch {
        Warn ("Could not delete the previous install at $aside : $($_.Exception.Message)`n" +
              "Delete it once nothing uses it.")
    }
}

# Earlier runs' leftovers, deleted quietly where they can be.
function Remove-StaleAsides ($dir) {
    $parent = Split-Path $dir -Parent
    if (-not (Test-Path -LiteralPath $parent)) { return }
    Get-ChildItem -LiteralPath $parent -Directory -Filter ((Split-Path $dir -Leaf) + '.old-*') |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue }
}
