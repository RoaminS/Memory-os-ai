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
# configuration, and no service is installed, before your "y". The only write before the answer is the verified
# bootstrap (memory_os_bootstrap.py of this release; its SHA256SUMS is read into memory) in ONE new private directory
# under %TEMP%
# (contract D20: %TEMP% is under the profile on Windows): created NEW with its DACL (protected, this user alone) given
# to the creation call itself, so that it never carries an inherited one; refused if it exists or if %TEMP% traverses
# a junction or another reparse point; read back and checked; the bootstrap checked as a regular file; removed at exit
# (success, error or Ctrl+C). Python runs with -I -S -B before the answer: no site, .pth or sitecustomize, no bytecode
# written.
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
#   4. refuses a %TEMP% that another account could change (Test-MemoryOsTempPath, Test-MemoryOsTempAnchor), creates
#      the private directory, downloads memory_os_bootstrap.py of THIS release (the tag below, never "latest") into
#      it and its SHA256SUMS into memory, with curl.exe (HTTPS only, redirects included, TLS 1.2 minimum, no curlrc);
#   5. refuses on any download failure, a malformed, missing or repeated checksum line, or a SHA-256 mismatch
#      (Get-FileHash): the bootstrap is then never run;
#   6. runs the verified BYTES of the bootstrap (a stub reads the file once, checks its SHA-256 against the digest
#      held in memory, and runs those very bytes; a file replaced in between is refused) with --interactive and
#      --uv <uv.exe>. The bootstrap shows the complete preview and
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

# ---- BEGIN New-MemoryOsPrivateDirectory (D20; Codex W6 r1, B1). The tests run this function as written here.
# Codex W6 r2 (B1, rule 4: by construction): the ANCHOR first. A private directory is only as stable as the folders
# above it: whoever may delete or rename %TEMP% or one of its ancestors, or a child of %TEMP%, could take the new
# directory away after any check and put another one in its place. Test-MemoryOsTempAnchor refuses, before anything
# is created, a %TEMP% for which an account other than this user, SYSTEM (S-1-5-18), the Administrators
# (S-1-5-32-544) or, on its ancestors only, TrustedInstaller (the Windows servicing identity, owner of C:\) holds
# one of the rights that allow it: on %TEMP% and on each ancestor, DELETE, FILE_DELETE_CHILD, WRITE_DAC, WRITE_OWNER,
# GENERIC_ALL or GENERIC_WRITE in an Allow entry that applies to that folder (explicit or inherited; an inherit-only
# entry applies to its children, not to it; CREATOR OWNER and CREATOR GROUP are only templates for children; OWNER
# RIGHTS stands for the owner); and an owner outside those accounts (the owner may always rewrite the DACL). Deny
# entries are never counted in favour of safety. Then nobody but those accounts can remove, rename or replace %TEMP%,
# its ancestors, or the private directory created in it (its own DACL: this user alone), until the end of the run.
# Returns $null, or the reason (the folder, the account, the rights).
function Test-MemoryOsTempAnchor([string] $Base) {
    $Me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $Strict = @($Me, 'S-1-5-18', 'S-1-5-32-544')
    $Installer = 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464'
    # GENERIC_WRITE, GENERIC_ALL, WRITE_OWNER, WRITE_DAC, DELETE, FILE_WRITE_ATTRIBUTES, FILE_DELETE_CHILD,
    # FILE_WRITE_EA, FILE_WRITE_DATA/ADD_FILE (Codex W6 r3: FILE_GENERIC_WRITE 0x120116 is refused too); never
    # FILE_ADD_SUBDIRECTORY (0x4) alone, which ordinary ancestors grant (C:\ to Authenticated Users).
    $Risky = 0x500D0152
    $Cursor = $Base
    $First = $true
    while ($Cursor) {
        $Trusted = if ($First) { $Strict } else { $Strict + @($Installer) }
        try {
            # The RAW descriptor (Codex W6 r3): GetAccessRules leaves callback (conditional) entries out; every entry
            # of the DACL is read here, and one that is not a plain Allow or Deny is refused, never ignored.
            $Raw = [System.Security.AccessControl.RawSecurityDescriptor]::new((Get-Acl -LiteralPath $Cursor).GetSecurityDescriptorBinaryForm(), 0)
        } catch {
            return "the access list of $Cursor cannot be read"
        }
        $Owner = if ($Raw.Owner) { $Raw.Owner.Value } else { '(none)' }
        if ($Trusted -notcontains $Owner) { return "$Cursor is owned by $Owner, who may rewrite its access list" }
        if ($null -eq $Raw.DiscretionaryAcl) { return "$Cursor has no access list (a null DACL grants everything to everyone)" }
        foreach ($Ace in @($Raw.DiscretionaryAcl)) {
            $Plain = ($Ace -is [System.Security.AccessControl.CommonAce]) -and -not $Ace.IsCallback -and
                     ($Ace.AceQualifier -eq [System.Security.AccessControl.AceQualifier]::AccessAllowed -or
                      $Ace.AceQualifier -eq [System.Security.AccessControl.AceQualifier]::AccessDenied)
            if (-not $Plain) { return "$Cursor holds an access entry of an unsupported type ($($Ace.AceType)); it is not analysed" }
            if ($Ace.AceQualifier -ne [System.Security.AccessControl.AceQualifier]::AccessAllowed) { continue }
            if (([int]$Ace.AceFlags -band 0x08) -ne 0) { continue }        # INHERIT_ONLY_ACE (a byte flag: no enum -band in 5.1)
            $Sid = $Ace.SecurityIdentifier.Value
            if ($Sid -eq 'S-1-3-0' -or $Sid -eq 'S-1-3-1') { continue }    # CREATOR OWNER / GROUP: children only
            if ($Sid -eq 'S-1-3-4') { $Sid = $Owner }                       # OWNER RIGHTS: the owner itself
            if ($Trusted -contains $Sid) { continue }
            $Rights = [int]$Ace.AccessMask
            if (($Rights -band $Risky) -ne 0) {
                return ("$Cursor grants $Sid the rights 0x" + $Rights.ToString('X8') + ', enough to delete, rename, ' +
                        'replace or change it or what it holds')
            }
        }
        $Cursor = [IO.Path]::GetDirectoryName($Cursor)
        $First = $false
    }
    return $null
}

# Codex W6 r3 (fail-closed): the anchor rule judges the LOGICAL chain of %TEMP%. A UNC path, a drive that is not a
# local fixed one (network), a drive made by subst, or a %TEMP% whose final path (GetFinalPathNameByHandle, read by
# os.path.realpath of the Python found above, which writes nothing: -I -S -B) differs from its logical path in long
# form (GetLongPathNameW: 8.3 names are not a difference) hides folders the rule would not see: refused, by name.
function Test-MemoryOsTempPath([string] $Base, [string] $Python) {
    if ($Base.StartsWith('\\')) { return "$Base is a network (UNC) path" }
    $Root = [IO.Path]::GetPathRoot($Base)
    $Drive = New-Object System.IO.DriveInfo $Root
    if ($Drive.DriveType -ne [IO.DriveType]::Fixed) { return "$Base is on a $($Drive.DriveType) drive, not a local fixed one" }
    $Letter = $Root.Substring(0, 2)
    foreach ($Line in @(& (Join-Path $env:SystemRoot 'System32\subst.exe') 2>$null)) {
        if ("$Line" -like "$Letter\*") { return "$Letter is a drive made by subst ($Line)" }
    }
    # The comparison is made in Python (normcase), and only ASCII comes back: a non-ASCII profile path is no issue.
    $Code = 'import ctypes,os,sys;b=ctypes.create_unicode_buffer(32768);n=ctypes.windll.kernel32.GetLongPathNameW(sys.argv[1],b,32768);f=os.path.realpath(sys.argv[1]);s=chr(92);f=f[4:] if f.startswith(s+s+''?''+s) else f;c=os.path.normcase;print(''same'' if n and c(f.rstrip(s))==c(b.value.rstrip(s)) else ''differs ''+ascii(f))'
    $Seen = @(& $Python -I -S -B -c $Code $Base)
    if ($LASTEXITCODE -ne 0 -or $Seen.Count -ne 1) { return "the final path of $Base cannot be read" }
    if ("$($Seen[0])" -cne 'same') {
        return "$Base $($Seen[0]) (a junction, a link, a mounted folder or a substituted drive on its way)"
    }
    return $null
}

# $Path is created NEW under $Base with its private DACL IN the creation call (a security descriptor handed to
# CreateDirectory: protected, one rule, this user, full control, inherited by the contents; owner this user), so
# that no instant exists where it carries an inherited DACL. Refused: a $Base of which a component (from the drive
# down) is a junction, a link or any other reparse point; a $Path that exists in any form (a dangling junction
# included); a directory found afterwards that is a reparse point, not empty, not owned by this user or whose DACL
# is not exactly that one (another principal that created the same name in between). Returns @{Created; Reason}:
# Created is true only for a directory created by this call and owned by this user (it is then the caller's to
# remove); Reason is $null when the directory is ready. $Progress.Created is set as soon as the creation call has
# returned (Codex W6 r2): an interruption before this function returns still leaves the caller able to remove it.
function New-MemoryOsPrivateDirectory([string] $Base, [string] $Path, [hashtable] $Progress) {
    $Cursor = $Base
    while ($Cursor) {
        $Info = New-Object System.IO.DirectoryInfo $Cursor
        if ([int]$Info.Attributes -eq -1) { return @{ Created = $false; Reason = "$Cursor does not exist" } }
        if (($Info.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            return @{ Created = $false; Reason = "$Cursor is a junction, a link or another reparse point" }
        }
        $Cursor = [IO.Path]::GetDirectoryName($Cursor)
    }
    $Info = New-Object System.IO.DirectoryInfo $Path
    if ([int]$Info.Attributes -ne -1 -or (Test-Path -LiteralPath $Path)) {
        return @{ Created = $false; Reason = "$Path already exists" }
    }
    $Me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User
    $Security = New-Object System.Security.AccessControl.DirectorySecurity
    $Security.SetOwner($Me)
    $Security.SetAccessRuleProtection($true, $false)
    $Security.AddAccessRule((New-Object System.Security.AccessControl.FileSystemAccessRule($Me, 'FullControl',
        'ContainerInherit,ObjectInherit', 'None', 'Allow')))
    if ($PSVersionTable.PSEdition -eq 'Core') {
        $null = [System.IO.FileSystemAclExtensions]::CreateDirectory($Security, $Path)    # PowerShell 7 (.NET)
    } else {
        $null = [System.IO.Directory]::CreateDirectory($Path, $Security)                  # Windows PowerShell 5.1
    }
    $Progress.Created = $true
    $Check = Get-Acl -LiteralPath $Path
    $Ours = $Check.GetOwner([System.Security.Principal.SecurityIdentifier]).Value -eq $Me.Value
    $Rules = @($Check.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))
    $Private = $Ours -and $Check.AreAccessRulesProtected -and $Rules.Count -eq 1 -and
               $Rules[0].IdentityReference.Value -eq $Me.Value -and $Rules[0].AccessControlType -eq 'Allow' -and
               -not $Rules[0].IsInherited -and
               $Rules[0].FileSystemRights -eq [System.Security.AccessControl.FileSystemRights]::FullControl -and
               $Rules[0].InheritanceFlags -eq 'ContainerInherit, ObjectInherit'
    $Info = New-Object System.IO.DirectoryInfo $Path
    if (($Info.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
        ($Info.Attributes -band [IO.FileAttributes]::Directory) -eq 0) {
        $Progress.Created = $false
        return @{ Created = $false; Reason = "$Path is not a real directory" }
    }
    if (-not $Private -or @(Get-ChildItem -LiteralPath $Path -Force).Count -ne 0) {
        $Progress.Created = $Ours
        return @{ Created = $Ours; Reason = "$Path is not new and private to this user (DACL read back: $($Check.Sddl))" }
    }
    return @{ Created = $true; Reason = $null }
}
# ---- END New-MemoryOsPrivateDirectory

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
    Say "configuration, and no service is installed, before your answer to its single question; the only write before"
    Say "it is the verified bootstrap of this release, in one new private directory under %TEMP%"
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
    $Anchor = Test-MemoryOsTempPath $Base $Python
    if (-not $Anchor) { $Anchor = Test-MemoryOsTempAnchor $Base }
    if ($Anchor) {
        Refuse ("TEMP ($Base) is not a safe anchor for the private directory: $Anchor. Set TEMP to a folder that only " +
                'you (and SYSTEM and the Administrators) can change, for example your own %LOCALAPPDATA%\Temp, then ' +
                'run the command again; nothing downloaded, nothing written')
    }
    $Bytes = New-Object byte[] 16
    $Random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $Random.GetBytes($Bytes)
    $Random.Dispose()
    $Work = Join-Path $Base ('memory-os-install-' + (($Bytes | ForEach-Object { $_.ToString('x2') }) -join ''))
    $Progress = @{ Created = $false }
    try {
        # D20: the private directory, created NEW with its private DACL in the creation call (see the function).
        $Made = New-MemoryOsPrivateDirectory $Base $Work $Progress
        if ($Made.Reason) { Refuse "no private temporary directory: $($Made.Reason); nothing downloaded, nothing written" }
        Say "Private temporary directory (this user only from its creation; removed at exit): $Work"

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

        $BootPath = Join-Path $Work $Bootstrap
        & $Curl -q -fsSL --proto $CurlProto --proto-redir $CurlProto --tlsv1.2 -o $BootPath "$ReleaseBase/$Bootstrap"
        if ($LASTEXITCODE -ne 0) {
            Refuse "download of $Bootstrap from $ReleaseBase failed (curl.exe returned $LASTEXITCODE); nothing was run (the temporary directory is removed)"
        }
        # SHA256SUMS is read into MEMORY (curl.exe -o -), never from a file: the expected digest cannot be swapped.
        # Every line must be ASCII "<64 lowercase hex>  <name>" (sha256sum format), else refused.
        $SumLines = @(& $Curl -q -fsSL --proto $CurlProto --proto-redir $CurlProto --tlsv1.2 -o - "$ReleaseBase/$Sums")
        if ($LASTEXITCODE -ne 0) {
            Refuse "download of $Sums from $ReleaseBase failed (curl.exe returned $LASTEXITCODE); nothing was run (the temporary directory is removed)"
        }
        $Expected = @()
        foreach ($Line in $SumLines) {
            if ("$Line" -cnotmatch '^[0-9a-f]{64}  \*?[!-~]+$') {
                Refuse "$Sums of $ReleaseTag holds a line that is not '<sha256>  <name>' in ASCII; nothing was run"
            }
            # Codex W6 r4: the name is compared EXACTLY: the bootstrap, with the binary marker '*' once at most.
            $Name = "$Line".Substring(66)
            if ($Name -ceq $Bootstrap -or $Name -ceq "*$Bootstrap") { $Expected += "$Line".Substring(0, 64) }
        }
        if ($Expected.Count -ne 1) {
            Refuse "SHA256SUMS of $ReleaseTag has $($Expected.Count) lines for $Bootstrap (exactly one is required); nothing was run"
        }
        $Info = New-Object System.IO.FileInfo $BootPath      # what curl.exe wrote: a regular file, no reparse point
        if ([int]$Info.Attributes -eq -1 -or ($Info.Attributes -band ([IO.FileAttributes]::ReparsePoint -bor
                                                                     [IO.FileAttributes]::Directory)) -ne 0) {
            Refuse "$Bootstrap in $Work is not a regular file; nothing was run"
        }
        $Actual = (Get-FileHash -LiteralPath $BootPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($Actual -cne $Expected[0]) {
            Refuse "checksum mismatch for $Bootstrap (SHA256SUMS of ${ReleaseTag}: $($Expected[0]), downloaded: $Actual); nothing was run"
        }
        Say "$Bootstrap verified: SHA-256 $Actual (SHA256SUMS of $ReleaseTag)."

        # Codex W6 r3 (rule 4: integrity by construction): what runs is EXACTLY the bytes that were verified. A stub
        # (no double quote: Windows PowerShell 5.1 would drop it from a native argument) opens the bootstrap ONCE,
        # reads its bytes, compares their SHA-256 with the digest of SHA256SUMS held in memory, refuses (code 1, named)
        # on any difference, else compiles and runs THOSE bytes as the module memory_os_bootstrap (sys.argv rebuilt:
        # the path, then the arguments), seeds its own path, size and digest (_OWN: never read again from the path)
        # and calls its main(). A file or folder replaced after the checks can only give that refusal.
        # The answer is read by the bootstrap from its standard input, and only when that handle IS a console.
        $Stub = 'import hashlib,os,sys,types;p,h=sys.argv[1],sys.argv[2];b=open(p,''rb'').read();d=hashlib.sha256(b).hexdigest();d==h or sys.exit(''memory-os-ai install: ''+p+'' is not the verified bootstrap any more (SHA-256 ''+d+'', verified ''+h+''); nothing was run'');sys.argv=[p]+sys.argv[3:];m=types.ModuleType(''memory_os_bootstrap'');m.__file__=p;sys.modules[m.__name__]=m;exec(compile(b,p,''exec''),m.__dict__);m._OWN.update(path=os.path.abspath(p),size=len(b),sha256=h);sys.exit(m.main())'
        & $Python -I -S -B -c $Stub $BootPath $Expected[0] --interactive --uv $Uv @BootArguments
        $Status = $LASTEXITCODE
        $State.Exiting = $true
        exit $Status
    } catch {
        Refuse ('unexpected error: ' + $_.Exception.Message + '; nothing more is done (the temporary directory is removed)')
    } finally {
        if ($Progress.Created -and (Test-Path -LiteralPath $Work)) {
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
