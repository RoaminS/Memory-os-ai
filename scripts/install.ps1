& {
# Memory OS AI: one-command install on Windows (4.3.0, W6; contract 4.3.0 E9, D16, D20; 4.2.0 Lot 2 W6), published as
# a Release asset next to memory_os_bootstrap.py and SHA256SUMS, which lists it. This copy pins v4.3.0. It is run, in
# Windows PowerShell 5.1 or PowerShell 7, by the command of the README, never by "irm | iex":
#
#   curl.exe (strict: -q -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2) downloads this file into a NEW
#   directory under %TEMP%, then "powershell -NoProfile -ExecutionPolicy Bypass -File <file>" runs it ONLY when
#   curl.exe returned 0, then the directory is removed. Options for the bootstrap follow the file name, for example:
#   ... -File <file> --clients vscode
#
# Truncation guard: the whole script is ONE script block, opened by the first characters of the file ("& {") and
# closed on its LAST line, which also calls the function holding the body and passes the script's arguments, then the
# end marker, to the block. PowerShell parses a whole script before running any of it: a file cut anywhere before
# that closing brace is a parse error (nothing runs, exit code 1); cut after it, the end marker is missing or its
# string is unterminated: the block refuses before anything else (exit code 1), or the file does not parse. (A
# one-letter command left by a cut would exit 0 in Windows PowerShell 5.1: run 893a386; no prefix of "& {" is one.)
#
# WRITES BEFORE THE CONFIRMATION: nothing is written in %USERPROFILE% (outside %TEMP%), in the store or in any client
# configuration, and no service is installed, before your "y". The only writes before the answer are the two
# verified files (memory_os_bootstrap.py and SHA256SUMS of this release) in ONE new private directory under %TEMP%
# (contract D20: %TEMP% is under the profile on Windows): created new (an existing one is refused), its DACL protected
# and reduced to this user alone, read back and checked, then removed at exit (success, error or Ctrl+C). Python runs
# with -I -S -B before the answer: no site, .pth or sitecustomize, no bytecode written.
#
# What it does, in order:
#   1. removes SSLKEYLOGFILE from its environment (curl.exe, the bootstrap and uv after "y" never see it: curl writes
#      a TLS key log wherever it points);
#   2. checks its prerequisites: curl.exe of Windows (%SystemRoot%\System32\curl.exe, never the PowerShell alias curl),
#      uv.exe >= 0.13.9 on PATH, which it NEVER downloads (when uv is absent it says how to install it and exits,
#      before any download or write), and a python.exe to run the bootstrap (standard library only); the Microsoft
#      Store alias of python (an App Execution Alias under %LOCALAPPDATA%\Microsoft\WindowsApps, or any zero-byte
#      reparse point) is refused and never run;
#   3. chooses route (i), the standalone CPython 3.11 named for the cell windows-x86_64-py311, unless --python or
#      --cpython is given (the bootstrap announces it with its source and size; downloaded only after "y");
#   4. creates the private directory, downloads memory_os_bootstrap.py and SHA256SUMS of THIS release (the tag
#      below, never "latest") into it with curl.exe (HTTPS only, redirects included, TLS 1.2 minimum, no curlrc);
#   5. refuses on any download failure, a missing or repeated checksum line, or a SHA-256 mismatch (Get-FileHash):
#      the bootstrap is then never run;
#   6. runs the verified bootstrap with --interactive and --uv <uv.exe>. The bootstrap shows the complete preview and
#      asks ONE question, [y/N], only when its standard input IS a console (GetFileType and GetConsoleMode; CONIN$ is
#      never opened); without a console it stops after the preview.
#
# Declared limits: this script itself is fetched over HTTPS without a checksum (the manual route of the README checks
# every file); SHA256SUMS comes from the same release and is not signed. PowerShell may update its own caches (module
# analysis) outside this script's control. Never Set-ExecutionPolicy. There is no override of the download location
# or of the protocols: tests rewrite the $ReleaseBase line of a copy.

param([string[]] $MemoryOsArguments, [string] $MemoryOsMarker)
if ($MemoryOsMarker -ne '--memory-os-install-script-complete') {
    [Console]::Error.WriteLine('memory-os-ai install: this script is incomplete (truncated download); nothing was run')
    exit 1
}
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Install-MemoryOsAi {
    param([string[]] $Arguments, [string] $Marker)
    if ($Marker -ne '--memory-os-install-script-complete') {
        [Console]::Error.WriteLine('memory-os-ai install: this script is incomplete (truncated download); nothing was run')
        exit 1
    }
    if ($null -eq $Arguments) { $Arguments = @() }
    # Exiting: set by every deliberate exit; a finally reached without it is an interruption (Ctrl+C).
    $State = @{ Exiting = $false }
    # curl.exe writes a TLS key log wherever SSLKEYLOGFILE points (-q does not disable it): never, for any child.
    # ($null passed to a .NET string parameter becomes '' in PowerShell: [NullString]::Value removes the variable.)
    Remove-Item -LiteralPath 'Env:SSLKEYLOGFILE' -ErrorAction SilentlyContinue
    [Environment]::SetEnvironmentVariable('SSLKEYLOGFILE', [NullString]::Value, 'Process')
    if ($null -ne [Environment]::GetEnvironmentVariable('SSLKEYLOGFILE', 'Process')) {
        [Console]::Error.WriteLine('memory-os-ai install: SSLKEYLOGFILE could not be removed; nothing downloaded, nothing written')
        exit 1
    }

    $ReleaseTag = 'v4.3.0'
    $ReleaseBase = "https://github.com/RoaminS/Memory-os-ai/releases/download/$ReleaseTag"
    $CurlProto = '=https'
    $UvMinimum = '0.13.9'
    $Bootstrap = 'memory_os_bootstrap.py'
    $Sums = 'SHA256SUMS'

    function Say([string] $Text) { [Console]::Out.WriteLine($Text) }
    function Refuse([string] $Text) {
        $State.Exiting = $true
        [Console]::Error.WriteLine("memory-os-ai install: $Text")
        exit 1
    }

    Say "Memory OS AI $ReleaseTag on Windows: one-command install. Nothing is written in your profile, store or client"
    Say "configuration, and no service is installed, before your answer to its single question; the only writes before"
    Say "it are the verified bootstrap and SHA256SUMS of this release, in one new private directory under %TEMP%"
    Say "(the only thing created there), removed at exit."

    $SystemRoot = [Environment]::GetEnvironmentVariable('SystemRoot', 'Process')
    if (-not $SystemRoot) { Refuse 'SystemRoot is not set; curl.exe of Windows cannot be located; nothing downloaded, nothing written' }
    $Curl = Join-Path $SystemRoot 'System32\curl.exe'
    if (-not (Test-Path -LiteralPath $Curl -PathType Leaf)) {
        Refuse "$Curl is required (Windows 10 1803 or later); nothing downloaded, nothing written"
    }

    $Uv = $null
    foreach ($Found in @(Get-Command -Name 'uv' -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if ([IO.Path]::GetExtension($Found.Path) -eq '.exe') { $Uv = $Found.Path; break }
    }
    if (-not $Uv) {
        [Console]::Error.WriteLine("memory-os-ai install: uv >= $UvMinimum is required, and this script never downloads it.")
        [Console]::Error.WriteLine('  Install uv from its official instructions (https://docs.astral.sh/uv/getting-started/installation/),')
        [Console]::Error.WriteLine('  preferably a release binary checked against its published SHA-256, make sure uv.exe is on your PATH,')
        [Console]::Error.WriteLine('  then run this command again. Nothing was downloaded or written.')
        exit 1
    }

    $Python = $null
    $StoreRoot = [Environment]::GetEnvironmentVariable('LOCALAPPDATA', 'Process')
    foreach ($Found in @(Get-Command -Name 'python', 'python3' -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $Path = $Found.Path
        if ([IO.Path]::GetExtension($Path) -ne '.exe') { continue }
        $Item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        $Alias = ($Path -like '*\Microsoft\WindowsApps\*') -or
                 ($StoreRoot -and $Path.StartsWith((Join-Path $StoreRoot 'Microsoft\WindowsApps\'), [StringComparison]::OrdinalIgnoreCase)) -or
                 ($null -eq $Item) -or
                 ((($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -and $Item.Length -eq 0)
        if ($Alias) {
            Say "Refused (never run): $Path is the Microsoft Store alias of python (an App Execution Alias), not a Python."
            continue
        }
        $Python = $Path
        break
    }
    if (-not $Python) {
        Refuse ('a python.exe is required to run the bootstrap (standard library only), for example the CPython of ' +
                'python.org; the Microsoft Store alias of python is refused; nothing downloaded, nothing written')
    }

    $Base = [Environment]::GetEnvironmentVariable('TEMP', 'Process')
    if (-not $Base -or -not [IO.Path]::IsPathRooted($Base) -or -not (Test-Path -LiteralPath $Base -PathType Container)) {
        Refuse 'TEMP is not an existing absolute directory; nothing downloaded, nothing written'
    }
    $Bytes = New-Object byte[] 16
    $Random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $Random.GetBytes($Bytes)
    $Random.Dispose()
    $Work = Join-Path $Base ('memory-os-install-' + (($Bytes | ForEach-Object { $_.ToString('x2') }) -join ''))
    $Created = $false
    try {
        try {
            New-Item -ItemType Directory -Path $Work -ErrorAction Stop | Out-Null   # refused if it exists
            $Created = $true
        } catch {
            Refuse "cannot create the new directory $Work; nothing downloaded, nothing written"
        }
        # D20: the DACL of the private directory is protected (nothing inherited) and holds this user alone.
        $Me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
        $Acl = New-Object System.Security.AccessControl.DirectorySecurity
        $Acl.SetAccessRuleProtection($true, $false)
        $Acl.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($Me, 'FullControl',
            'ContainerInherit,ObjectInherit', 'None', 'Allow')))
        $Acl.SetOwner($Me)
        Set-Acl -LiteralPath $Work -AclObject $Acl
        $Check = Get-Acl -LiteralPath $Work
        $Rules = @($Check.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))
        $Private = $Check.AreAccessRulesProtected -and $Rules.Count -eq 1 -and
                   $Rules[0].IdentityReference.Value -eq $Me.Value -and
                   $Rules[0].AccessControlType -eq 'Allow' -and
                   (($Rules[0].FileSystemRights -band [System.Security.AccessControl.FileSystemRights]::FullControl) -eq
                    [System.Security.AccessControl.FileSystemRights]::FullControl) -and
                   $Check.GetOwner([System.Security.Principal.SecurityIdentifier]).Value -eq $Me.Value
        $Attributes = (Get-Item -LiteralPath $Work -Force).Attributes
        if (-not $Private -or (($Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)) {
            Refuse "the directory $Work could not be made private to this user (DACL read back: $($Check.Sddl)); nothing downloaded"
        }
        Say "Private temporary directory (this user only; removed at exit): $Work"

        $RouteGiven = $false
        foreach ($Argument in $Arguments) {
            if ($Argument -in @('--python', '--cpython') -or $Argument -like '--python=*' -or $Argument -like '--cpython=*') {
                $RouteGiven = $true
            }
        }
        $BootArguments = @($Arguments)
        if (-not $RouteGiven) {
            $BootArguments = @('--cpython', '3.11') + $BootArguments
            Say 'Route: the standalone CPython 3.11 named for windows-x86_64-py311 (announced with its size; downloaded only after y).'
        }

        foreach ($Name in @($Bootstrap, $Sums)) {
            & $Curl -q -fsSL --proto $CurlProto --proto-redir $CurlProto --tlsv1.2 -o (Join-Path $Work $Name) "$ReleaseBase/$Name"
            if ($LASTEXITCODE -ne 0) {
                Refuse "download of $Name from $ReleaseBase failed (curl.exe returned $LASTEXITCODE); nothing was run (the temporary directory is removed)"
            }
        }

        $Expected = @()
        foreach ($Line in [IO.File]::ReadAllLines((Join-Path $Work $Sums))) {
            $Fields = @($Line.Trim() -split '\s+')
            if ($Fields.Count -eq 2 -and ($Fields[1] -ceq $Bootstrap -or $Fields[1] -ceq "*$Bootstrap")) {
                $Expected += $Fields[0]
            }
        }
        if ($Expected.Count -ne 1) {
            Refuse "SHA256SUMS of $ReleaseTag has $($Expected.Count) lines for $Bootstrap (exactly one is required); nothing was run"
        }
        if ($Expected[0] -cnotmatch '^[0-9a-f]{64}$') {
            Refuse "SHA256SUMS holds no valid SHA-256 for $Bootstrap; nothing was run"
        }
        $Actual = (Get-FileHash -LiteralPath (Join-Path $Work $Bootstrap) -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($Actual -cne $Expected[0]) {
            Refuse "checksum mismatch for $Bootstrap (SHA256SUMS of ${ReleaseTag}: $($Expected[0]), downloaded: $Actual); nothing was run"
        }
        Say "$Bootstrap verified: SHA-256 $Actual (SHA256SUMS of $ReleaseTag)."

        # The answer is read by the bootstrap from its standard input, and only when that handle IS a console.
        & $Python -I -S -B (Join-Path $Work $Bootstrap) --interactive --uv $Uv @BootArguments
        $Status = $LASTEXITCODE
        $State.Exiting = $true
        exit $Status
    } catch {
        Refuse ('unexpected error: ' + $_.Exception.Message + '; nothing more is done (the temporary directory is removed)')
    } finally {
        if ($Created -and (Test-Path -LiteralPath $Work)) {
            Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
            if (Test-Path -LiteralPath $Work) {
                [Console]::Error.WriteLine("memory-os-ai install: the temporary directory $Work could not be removed; remove it yourself")
            }
        }
        if (-not $State.Exiting) {
            # Ctrl+C: PowerShell stops the script and would end with code 0 (run 676870e); never 0 here.
            [Console]::Error.WriteLine('memory-os-ai install: interrupted; the temporary directory is removed')
            [Environment]::Exit(130)
        }
    }
}

Install-MemoryOsAi -Arguments $MemoryOsArguments -Marker $MemoryOsMarker } $args '--memory-os-install-script-complete'
