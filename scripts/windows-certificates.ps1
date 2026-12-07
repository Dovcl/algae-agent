# Export only public roots from HTTPS chains already validated by Windows.
# No machine/user trust stores are modified by this helper.
function Get-WindowsCertificateStore {
    param(
        [ValidateSet('LocalMachine', 'CurrentUser')][string]$Location,
        [ValidateSet('Root', 'Disallowed')][string]$Name
    )
    $path = "Cert:\$Location\$Name"
    if (-not (Test-Path -LiteralPath $path -ErrorAction Stop)) {
        if ($Name -eq 'Disallowed') { return }
        throw "Windows certificate store is unavailable: $path"
    }
    Get-ChildItem -LiteralPath $path -ErrorAction Stop
}

function Get-WindowsValidatedRoot {
    param([Parameter(Mandatory = $true)][string]$Uri)
    if ($Uri -cnotin @('https://download.pytorch.org/whl/cpu/torch/', 'https://download-r2.pytorch.org/')) {
        throw 'Only the fixed PyTorch HTTPS endpoints may be probed.'
    }
    if (-not ('AlgaeDeployment.ValidatedTlsRoot' -as [type])) {
        # The callback runs in .NET, without relying on a PowerShell runspace on
        # a networking thread. It NEVER accepts a failed TLS verification.
        Add-Type -IgnoreWarnings -WarningAction SilentlyContinue -TypeDefinition @'
using System;
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;

namespace AlgaeDeployment {
    public static class ValidatedTlsRoot {
        public static byte[] Read(string address) {
            byte[] root = null;
#pragma warning disable 0618
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(address);
#pragma warning restore 0618
            request.Method = "HEAD";
            request.AllowAutoRedirect = false;
            request.KeepAlive = false;
            request.Timeout = 30000;
            request.ReadWriteTimeout = 30000;
            request.ConnectionGroupName = "algae-ca-" + Guid.NewGuid().ToString("N");
            request.ServerCertificateValidationCallback = delegate(
                object sender, X509Certificate cert, X509Chain chain, SslPolicyErrors errors) {
                if (errors != SslPolicyErrors.None || chain == null || chain.ChainElements.Count == 0)
                    return false;
                root = chain.ChainElements[chain.ChainElements.Count - 1].Certificate.RawData;
                return true;
            };
            WebResponse response = null;
            try {
                try { response = request.GetResponse(); }
                catch (WebException ex) {
                    response = ex.Response;
                    // An HTTP 403/404 after a valid handshake is enough to
                    // inspect the TLS chain. A TLS/network failure is not.
                    if (root == null || response == null) throw;
                }
                if (root == null) throw new InvalidOperationException("No Windows-validated TLS chain was returned.");
                return root;
            } finally {
                if (response != null) response.Close();
                request.ServicePoint.CloseConnectionGroup(request.ConnectionGroupName);
                request.Abort();
            }
        }
    }
}
'@
    }
    # Windows PowerShell 5.1 can inherit legacy TLS-only session settings.
    # Follow Windows protocol policy for this request, then restore the caller.
    $previousProtocol = [Net.ServicePointManager]::SecurityProtocol
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::SystemDefault
        return ,([AlgaeDeployment.ValidatedTlsRoot]::Read($Uri))
    }
    catch {
        throw "Windows could not validate the HTTPS connection to $Uri. Check the network/proxy and its trusted CA with your administrator, or use WINDOWS_CA_MODE=manual with an approved CA in certificates/custom. TLS verification remains enabled. $($_.Exception.Message)"
    }
    finally { [Net.ServicePointManager]::SecurityProtocol = $previousProtocol }
}

function Get-CertificateBytesHash {
    param([byte[]]$Bytes)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($hash.ComputeHash($Bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $hash.Dispose() }
}

function Export-WindowsTrustedCertificates {
    param(
        [Parameter(Mandatory = $true)][string]$OutputDirectory,
        [ValidateSet('auto', 'manual')][string]$Mode = 'auto'
    )
    $roots = @{}
    $targets = @('https://download.pytorch.org/whl/cpu/torch/', 'https://download-r2.pytorch.org/')
    if ($Mode -eq 'auto') {
        $selected = @()
        foreach ($target in $targets) {
            Write-Host "[Algae Agent] Checking Windows HTTPS trust: $target"
            $selected += ,([byte[]](Get-WindowsValidatedRoot -Uri $target))
        }
        # Read after handshakes so Windows automatic root updates are visible.
        $trusted = @{}
        $blocked = @{}
        foreach ($location in @('LocalMachine', 'CurrentUser')) {
            foreach ($cert in @(Get-WindowsCertificateStore -Location $location -Name 'Root')) {
                $trusted[(Get-CertificateBytesHash $cert.RawData)] = $true
            }
            foreach ($cert in @(Get-WindowsCertificateStore -Location $location -Name 'Disallowed')) {
                $blocked[(Get-CertificateBytesHash $cert.RawData)] = $true
            }
        }
        foreach ($raw in $selected) {
            $fingerprint = Get-CertificateBytesHash $raw
            if (-not $trusted.ContainsKey($fingerprint)) { throw 'The validated TLS root is not in a Windows Root store. No certificates were exported.' }
            if ($blocked.ContainsKey($fingerprint)) { throw 'The TLS root is in the Windows Disallowed store. No certificates were exported.' }
            $cert = New-Object Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList (,$raw)
            try {
                $isCa = $false
                foreach ($extension in $cert.Extensions) {
                    if ($extension.Oid.Value -eq '2.5.29.19') {
                        $constraint = New-Object Security.Cryptography.X509Certificates.X509BasicConstraintsExtension
                        $constraint.CopyFrom($extension)
                        $isCa = $constraint.CertificateAuthority
                    }
                }
                if (-not $isCa) { throw 'The validated TLS root is not a CA certificate. No certificates were exported.' }
                if ((Get-Date) -lt $cert.NotBefore -or (Get-Date) -gt $cert.NotAfter) {
                    throw 'The validated TLS root is outside its validity period. No certificates were exported.'
                }
                $base64 = [Convert]::ToBase64String($cert.RawData)
                $lines = [regex]::Matches($base64, '.{1,64}') | ForEach-Object { $_.Value }
                $roots[$fingerprint] = "-----BEGIN CERTIFICATE-----`n" + ($lines -join "`n") + "`n-----END CERTIFICATE-----`n"
            } finally { $cert.Dispose() }
        }
    }
    $output = [IO.Path]::GetFullPath($OutputDirectory)
    $parent = Split-Path -Parent $output
    if (-not $parent -or $output -eq [IO.Path]::GetPathRoot($output)) { throw 'Invalid certificate output directory.' }
    [void](New-Item -ItemType Directory -Path $parent -Force)
    if (Test-Path -LiteralPath $output) {
        $existing = Get-Item -LiteralPath $output -Force
        if (-not $existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Certificate output must be a normal directory, not a link.'
        }
    }
    $staging = Join-Path $parent ('.ca-stage-' + [Guid]::NewGuid().ToString('N'))
    [void](New-Item -ItemType Directory -Path $staging)
    try {
        $bundle = ''
        $fingerprints = @($roots.Keys | Sort-Object)
        foreach ($fingerprint in $fingerprints) {
            [IO.File]::WriteAllText((Join-Path $staging "$fingerprint.crt"), $roots[$fingerprint], [Text.Encoding]::ASCII)
            $bundle += $roots[$fingerprint]
        }
        [IO.File]::WriteAllText((Join-Path $staging 'host-ca-bundle.pem'), $bundle, [Text.Encoding]::ASCII)
        $metadata = [ordered]@{ mode = $Mode; sha256_der = $fingerprints }
        [IO.File]::WriteAllText((Join-Path $staging 'manifest.json'), ($metadata | ConvertTo-Json -Depth 4), [Text.Encoding]::ASCII)
        # This directory belongs only to the exporter; custom/ is preserved.
        if (Test-Path -LiteralPath $output) { Remove-Item -LiteralPath $output -Recurse -Force }
        Move-Item -LiteralPath $staging -Destination $output
    } finally {
        if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
    }
    # A changed manual CA must also recreate Ollama, whose root pool is cached.
    $hashInput = $bundle
    $custom = Join-Path $parent 'custom'
    if (Test-Path -LiteralPath $custom) {
        foreach ($file in @(Get-ChildItem -LiteralPath $custom -File -Recurse | Sort-Object FullName)) {
            if ($file.Extension -in @('.crt', '.pem')) {
                $hashInput += "`n" + (Get-CertificateBytesHash ([IO.File]::ReadAllBytes($file.FullName)))
            }
        }
    }
    return [PSCustomObject]@{
        Count = $roots.Count
        BundleSha256 = Get-CertificateBytesHash ([Text.Encoding]::ASCII.GetBytes($hashInput))
        Directory = $output
    }
}
