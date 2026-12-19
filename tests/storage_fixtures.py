"""Only ephemeral identities for the offline storage tests."""
import hashlib
import ipaddress
import ssl


def certificates(folder):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.now(timezone.utc)
    for i, name in enumerate(('ca', 'store', 'app', 'other', 'replacement'), start=1):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name + '.invalid')])
        if name == 'ca':
            issuer, signer = subject, key
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                   .public_key(key.public_key()).serial_number(i)
                   .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=name == 'ca', path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False))
        if name != 'ca':
            usage = ExtendedKeyUsageOID.SERVER_AUTH if name == 'store' else ExtendedKeyUsageOID.CLIENT_AUTH
            dns = 'app' if name == 'replacement' else name
            names = [x509.DNSName(dns+'.invalid')]
            if name == 'store':
                names.append(x509.IPAddress(ipaddress.ip_address('127.0.0.1')))
            builder = (builder.add_extension(x509.SubjectAlternativeName(names), False)
                       .add_extension(x509.ExtendedKeyUsage([usage]), False))
            (folder / (name+'.key')).write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        else:
            builder = builder.add_extension(x509.KeyUsage(True, False, False, False, False, True, True,
                                                         False, False), critical=True)
        (folder / (name+'.crt')).write_bytes(builder.sign(signer, hashes.SHA256()).public_bytes(
            serialization.Encoding.PEM))


def identity(folder, name):
    return dict(GUMINAI_STORAGE_CA=str(folder/'ca.crt'), GUMINAI_STORAGE_CERT=str(folder/(name+'.crt')),
                GUMINAI_STORAGE_KEY=str(folder/(name+'.key')))


def fingerprint(folder, name):
    der = ssl.PEM_cert_to_DER_cert((folder/(name+'.crt')).read_text())
    return hashlib.sha256(der).hexdigest()
