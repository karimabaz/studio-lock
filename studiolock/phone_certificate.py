"""This computer's certificate for Phone link, which a phone knows by its fingerprint from the QR code. The system makes it, so
nothing has to be installed and no cryptography is written here: Windows' own .NET, elsewhere openssl. The key comes through a
pipe: it is never on a command line, in a temporary file or in Windows' store."""
import base64
import ctypes
import hashlib
import os
import shutil
import subprocess

from . import machine

SECONDS = 60                                            # it takes one or two; a busy computer may need longer
DAYS = 36500
# No PowerShell commands, only .NET itself: which commands there are depends on who started this. [NullString]: with a name,
# even an empty one, Windows would keep the key. [Console]: PowerShell's own output may be logged by Windows.
WINDOWS = """$ErrorActionPreference = 'Stop'
$wish = [System.Security.Cryptography.CngKeyCreationParameters]::new()
$wish.ExportPolicy = [System.Security.Cryptography.CngExportPolicies]::AllowPlaintextExport
$curve = [System.Security.Cryptography.CngAlgorithm]::ECDsaP256
$key = [System.Security.Cryptography.CngKey]::Create($curve, [NullString]::Value, $wish)
$request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new('CN=Studio Lock',
    [System.Security.Cryptography.ECDsaCng]::new($key), [System.Security.Cryptography.HashAlgorithmName]::SHA256)
$now = [DateTimeOffset]::UtcNow
$made = $request.CreateSelfSigned($now.AddDays(-1), $now.AddDays(%d))
$secret = $key.Export([System.Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob)
[Console]::Out.WriteLine([Convert]::ToBase64String($secret))
[Console]::Out.WriteLine([Convert]::ToBase64String($made.RawData))""" % DAYS


def maker():
    """The program that makes a certificate on this computer, or None."""
    if os.name != "nt":
        return shutil.which("openssl", path="/usr/bin:/bin") or shutil.which("openssl")
    folder = ctypes.create_unicode_buffer(260)          # asked of Windows: any program may change the environment
    ctypes.WinDLL("kernel32").GetSystemDirectoryW(folder, 260)
    return shutil.which(os.path.join(folder.value, "WindowsPowerShell", "v1.0", "powershell.exe"))


def make():
    """A new key and its certificate, as the text of a PEM file."""
    try:
        if os.name == "nt":
            key, certificate = machine.output([maker(), "-NoProfile", "-NonInteractive", "-Command", WINDOWS], SECONDS).split()
            return _pem("PRIVATE KEY", key) + _pem("CERTIFICATE", certificate)
        key = machine.output([maker(), "ecparam", "-name", "prime256v1", "-genkey", "-noout"], SECONDS)
        return key + machine.output([maker(), "req", "-new", "-x509", "-sha256", "-days", str(DAYS), "-subj", "/CN=Studio Lock",
                                     "-key", "/dev/stdin"], SECONDS, key)
    except (OSError, TypeError, ValueError, subprocess.SubprocessError):
        raise ValueError("this computer could not make a certificate for Phone link") from None


def _pem(name, text):
    lines = [text[at:at + 64] for at in range(0, len(text), 64)]
    return "\n".join(["-----BEGIN %s-----" % name] + lines + ["-----END %s-----" % name, ""])


def fingerprint(pem):
    """What phones know the certificate by: the SHA-256 of it."""
    text = pem.split("-----BEGIN CERTIFICATE-----")[1].split("-----END CERTIFICATE-----")[0]
    return hashlib.sha256(base64.b64decode(text)).digest()
