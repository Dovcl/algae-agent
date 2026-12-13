# Windows PowerShell 5.1 / PowerShell 7 tests. All certificate-store and TLS reads
# are mocked. Test keys remain in memory and are never placed in an OS store.
$ErrorActionPreference = 'Stop'
$Library = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts/windows-certificates.ps1'
$TemporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ('algae certificate tests ' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $TemporaryRoot)
$script:Passed = 0
$script:Failed = 0

function Assert-True([bool]$Condition, [string]$Message) { if (-not $Condition) { throw $Message } }
function Assert-Equal($Actual, $Expected, [string]$Message) {
    if ($Actual -ne $Expected) { throw "$Message (expected: $Expected; actual: $Actual)" }
}
function Assert-Throws([scriptblock]$Operation, [string]$Pattern) {
    $message = $null
    try { & $Operation | Out-Null } catch { $message = $_.Exception.Message }
    if ($null -eq $message -or $message -notmatch $Pattern) { throw "Expected error matching '$Pattern', got: $message" }
}
function Hash-Bytes([byte[]]$Bytes) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}
function New-TestCertificate([string]$Name, [bool]$IsCA = $true, [bool]$Expired = $false) {
    # RSA.Create() is a CSP key on Windows PowerShell 5.1, whose KeySize is
    # read-only there. RSACng is an in-memory key on both 5.1 and 7.
    $key = New-Object Security.Cryptography.RSACng 2048
    try {
        $request = New-Object Security.Cryptography.X509Certificates.CertificateRequest(
            "CN=$Name", $key, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $constraints = New-Object Security.Cryptography.X509Certificates.X509BasicConstraintsExtension($IsCA, $false, 0, $true)
        $request.CertificateExtensions.Add($constraints)
        if ($Expired) { return $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddDays(-4), [DateTimeOffset]::UtcNow.AddDays(-1)) }
        return $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddDays(-1), [DateTimeOffset]::UtcNow.AddYears(1))
    } finally { $key.Dispose() }
}

$script:RootA = New-TestCertificate -Name 'Algae Test Root A'
$script:RootB = New-TestCertificate -Name 'Algae Test Root B'
$script:Leaf = New-TestCertificate -Name 'Algae Test Non CA' -IsCA $false

function Read-BundleFingerprints([string]$Path) {
    $text = [IO.File]::ReadAllText($Path)
    Assert-True (-not $text.Contains('PRIVATE KEY')) 'Private key material was exported.'
    foreach ($match in [regex]::Matches($text, '(?s)-----BEGIN CERTIFICATE-----\s*(.*?)\s*-----END CERTIFICATE-----')) {
        $bytes = [Convert]::FromBase64String(($match.Groups[1].Value -replace '\s', ''))
        $cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2(,$bytes)
        try { Assert-True (-not $cert.HasPrivateKey) 'An exported certificate contains a private key.' }
        finally { $cert.Dispose() }
        Hash-Bytes $bytes
    }
}

function Run-Test([string]$Name, [scriptblock]$Body) {
    $script:CaseRoot = Join-Path $TemporaryRoot ([guid]::NewGuid().ToString('N'))
    $script:OutputDirectory = Join-Path $script:CaseRoot 'certificates/generated'
    $script:StoreCalls = @()
    $script:ProbeCalls = @()
    $script:Stores = @{
        'LocalMachine/Root' = @($script:RootA)
        'CurrentUser/Root' = @($script:RootB)
        'LocalMachine/Disallowed' = @()
        'CurrentUser/Disallowed' = @()
    }
    $script:ProbeRoots = @{ 'download.pytorch.org' = $script:RootA; 'download-r2.pytorch.org' = $script:RootB }
    try {
        & {
            . $Library
            function Get-WindowsCertificateStore([string]$Location, [string]$Name) {
                $lookup = "$Location/$Name"
                $script:StoreCalls += $lookup
                if (-not $script:Stores.ContainsKey($lookup)) { throw "Unexpected store access: $lookup" }
                return $script:Stores[$lookup]
            }
            function Get-WindowsValidatedRoot([string]$Uri) {
                $script:ProbeCalls += $Uri
                $hostname = ([uri]$Uri).DnsSafeHost
                if (-not $script:ProbeRoots.ContainsKey($hostname)) { throw "Unexpected TLS target: $Uri" }
                return ,([byte[]]$script:ProbeRoots[$hostname].RawData)
            }
            . $Body
        }
        $script:Passed++
        Write-Host "PASS $Name"
    } catch {
        $script:Failed++
        Write-Host "FAIL $Name : $($_.Exception.Message)" -ForegroundColor Red
    }
}

try {
    Run-Test 'Certificate helper parses without PowerShell errors' {
        $tokens = $null
        $parseErrors = $null
        [void][Management.Automation.Language.Parser]::ParseFile($Library, [ref]$tokens, [ref]$parseErrors)
        Assert-Equal $parseErrors.Count 0 'Certificate helper has parser errors.'
    }

    Run-Test 'Only TLS-validated CA roots are serialized as public certificates' {
        $result = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto
        Assert-Equal $result.Count 2 'Expected the two independently validated roots.'
        $bundle = Join-Path $script:OutputDirectory 'host-ca-bundle.pem'
        Assert-True (Test-Path -LiteralPath $bundle) 'PEM bundle is missing.'
        $expected = @((Hash-Bytes $script:RootA.RawData), (Hash-Bytes $script:RootB.RawData)) | Sort-Object
        Assert-Equal ((Read-BundleFingerprints $bundle) -join ',') ($expected -join ',') 'PEM certificates must be sorted by SHA256.'
        Assert-Equal $result.BundleSha256 (Hash-Bytes ([IO.File]::ReadAllBytes($bundle))) 'Bundle fingerprint does not match its contents.'
        Assert-Equal $script:ProbeCalls.Count 2 'Expected only the two fixed PyTorch TLS probes.'
        # Sort both sides the same way: Windows PowerShell 5.1 ignores '-' when sorting text.
        $expectedHosts = @('download.pytorch.org', 'download-r2.pytorch.org') | Sort-Object
        Assert-Equal ((@($script:ProbeCalls | ForEach-Object { ([uri]$_).DnsSafeHost } | Sort-Object)) -join ',') ($expectedHosts -join ',') 'Unexpected TLS hosts.'
        Assert-Equal ((@($script:StoreCalls | Sort-Object -Unique)) -join ',') 'CurrentUser/Disallowed,CurrentUser/Root,LocalMachine/Disallowed,LocalMachine/Root' 'Both trust and distrust locations must be checked.'
        Assert-Equal @(Get-ChildItem -LiteralPath $script:OutputDirectory -Filter '*.crt').Count 2 'Individual public CRT files are missing.'
        Assert-True (Test-Path -LiteralPath (Join-Path $script:OutputDirectory 'manifest.json')) 'Certificate manifest is missing.'
    }

    Run-Test 'Duplicate roots collapse and repeated export is deterministic' {
        $script:Stores['CurrentUser/Root'] = @($script:RootA, $script:RootB)
        $script:ProbeRoots['download-r2.pytorch.org'] = $script:RootA
        $first = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto
        $firstText = [IO.File]::ReadAllText((Join-Path $script:OutputDirectory 'host-ca-bundle.pem'))
        $script:Stores['CurrentUser/Root'] = @($script:RootB, $script:RootA)
        $second = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto
        Assert-Equal $first.Count 1 'Duplicate trust paths should not duplicate the certificate.'
        Assert-Equal $second.BundleSha256 $first.BundleSha256 'Unchanged certificates should produce the same bundle fingerprint.'
        Assert-Equal ([IO.File]::ReadAllText((Join-Path $script:OutputDirectory 'host-ca-bundle.pem'))) $firstText 'Repeated export changed the PEM bytes.'
    }

    Run-Test 'Disallowed roots win over a Root entry in another store' {
        $script:Stores['CurrentUser/Disallowed'] = @($script:RootA)
        Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'disallow|distrust|blocked'
    }

    Run-Test 'A validated root must also belong to a Windows Root store' {
        $script:Stores['LocalMachine/Root'] = @()
        Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'trust|Root'
    }

    Run-Test 'A non-CA certificate cannot become a container trust anchor' {
        $script:Stores['LocalMachine/Root'] = @($script:Leaf)
        $script:ProbeRoots['download.pytorch.org'] = $script:Leaf
        Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'CA|certificate authority|basic'
    }

    Run-Test 'TLS or store access failures stop certificate preparation' {
        function Get-WindowsValidatedRoot { throw 'Windows TLS validation failed.' }
        Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'TLS validation failed'
        function Get-WindowsValidatedRoot { return ,([byte[]]$script:RootA.RawData) }
        function Get-WindowsCertificateStore { throw 'Certificate store access denied.' }
        Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'access denied'
    }

    Run-Test 'Expired trusted roots are rejected' {
        $expired = New-TestCertificate -Name 'Algae Expired Test Root' -Expired $true
        try {
            $script:Stores['LocalMachine/Root'] = @($expired)
            $script:ProbeRoots['download.pytorch.org'] = $expired
            Assert-Throws { Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto } 'validity|expired'
        } finally { $expired.Dispose() }
    }

    Run-Test 'Refreshing generated certificates removes stale roots' {
        [void](Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto)
        $script:ProbeRoots['download-r2.pytorch.org'] = $script:RootA
        $result = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto
        Assert-Equal $result.Count 1 'Changed TLS roots were not reflected.'
        $files = @(Get-ChildItem -LiteralPath $script:OutputDirectory -Filter '*.crt')
        Assert-Equal $files.Count 1 'A stale generated CRT remains.'
        Assert-Equal ((Read-BundleFingerprints (Join-Path $script:OutputDirectory 'host-ca-bundle.pem')) -join ',') (Hash-Bytes $script:RootA.RawData) 'Bundle retained a stale root.'
    }

    Run-Test 'Manual mode clears generated roots while preserving custom files and skipping network' {
        [void](Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode auto)
        $custom = Join-Path $script:CaseRoot 'certificates/custom'
        [void](New-Item -ItemType Directory -Path $custom)
        $customFile = Join-Path $custom 'user-root.crt'
        [IO.File]::WriteAllText($customFile, 'user supplied public certificate')
        function Get-WindowsCertificateStore { throw 'Manual mode must not query certificate stores.' }
        function Get-WindowsValidatedRoot { throw 'Manual mode must not make TLS requests.' }
        $result = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode manual
        Assert-Equal $result.Count 0 'Manual mode must not retain generated CA roots.'
        Assert-Equal @(Get-ChildItem -LiteralPath $script:OutputDirectory -Filter '*.crt').Count 0 'Manual mode left stale generated CRT files.'
        Assert-Equal ([IO.File]::ReadAllText((Join-Path $script:OutputDirectory 'host-ca-bundle.pem'))) '' 'Manual generated bundle must be empty.'
        Assert-Equal ([IO.File]::ReadAllText($customFile)) 'user supplied public certificate' 'Custom certificates were modified.'
        $firstHash = $result.BundleSha256
        [IO.File]::WriteAllText($customFile, 'updated user supplied public certificate')
        $updated = Export-WindowsTrustedCertificates -OutputDirectory $script:OutputDirectory -Mode manual
        Assert-True ($updated.BundleSha256 -ne $firstHash) 'A changed custom CA must refresh the Ollama certificate fingerprint.'
    }

    Run-Test 'Native TLS callback code compiles without accessing the network' {
        $tokens = $null
        $parseErrors = $null
        $ast = [Management.Automation.Language.Parser]::ParseFile($Library, [ref]$tokens, [ref]$parseErrors)
        $addType = $ast.Find({ param($node)
            $node -is [Management.Automation.Language.CommandAst] -and $node.GetCommandName() -eq 'Add-Type'
        }, $true)
        Assert-True ($null -ne $addType) 'Native TLS validation helper was not found.'
        $definition = @($addType.CommandElements | Where-Object {
            $_ -is [Management.Automation.Language.StringConstantExpressionAst] -and $_.Value.Contains('namespace AlgaeDeployment')
        })
        Assert-Equal $definition.Count 1 'Expected exactly one native validation implementation.'
        if (-not ('AlgaeDeployment.ValidatedTlsRoot' -as [type])) {
            Add-Type -TypeDefinition $definition[0].Value -IgnoreWarnings -WarningAction SilentlyContinue
        }
        Assert-True ($null -ne ('AlgaeDeployment.ValidatedTlsRoot' -as [type])) 'Native TLS callback did not compile.'
    }
} finally {
    $script:RootA.Dispose()
    $script:RootB.Dispose()
    $script:Leaf.Dispose()
    Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force
}

Write-Host "`nCertificate tests: $script:Passed passed, $script:Failed failed."
if ($script:Failed -ne 0) { exit 1 }
exit 0
