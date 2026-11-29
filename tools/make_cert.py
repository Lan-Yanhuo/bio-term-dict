# tools/make_cert.py
"""生成 HTTPS 自签名证书（开发 / 演示用，不要用于公网生产环境）。

用法：
    python tools/make_cert.py
    python tools/make_cert.py --out-dir instance/certs --days 825 --host 192.168.1.10

生成（默认输出到 instance/certs/，该目录已被 .gitignore 忽略）：
    cert.pem   自签名证书（SAN 含 localhost、127.0.0.1，可再加自定义主机名/IP）
    key.pem    私钥（**不要提交到 git，也不要发给别人**）

依赖：cryptography。它只用于「生成证书」这一步，主程序运行不需要它：
    pip install cryptography

如果不想装 cryptography，也可以用系统 openssl 生成（README「启用 HTTPS」里有命令）。
"""

import argparse
import datetime
import ipaddress
import os
import sys
from pathlib import Path


def build_cert(out_dir, days, common_name, extra_hosts):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "BioTermGraph (self-signed, dev only)"),
        x509.NameAttribute(NameOID.COMMON_NAME, common_name),
    ])

    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    for host in extra_hosts or []:
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            san.append(x509.DNSName(host))

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cert_path = out / "cert.pem"
    key_path = out / "key.pem"

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    try:                                    # 私钥只给当前用户读（Windows 上尽力而为）
        os.chmod(key_path, 0o600)
    except OSError:
        pass

    fingerprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
    print(f"证书已生成：{cert_path}")
    print(f"私钥已生成：{key_path}")
    print(f"有效期 {days} 天；SHA256 指纹：{fingerprint}")
    print("SAN：localhost, 127.0.0.1" + (f", {', '.join(extra_hosts)}" if extra_hosts else ""))
    print("\n启动 HTTPS：")
    print("  BIOGRAPH_HTTPS=1 python app.py        # Windows PowerShell: $env:BIOGRAPH_HTTPS='1'; python app.py")
    return 0


def main():
    parser = argparse.ArgumentParser(description="生成 BioTermGraph 的 HTTPS 自签名证书")
    parser.add_argument("--out-dir", default=os.path.join("instance", "certs"),
                        help="输出目录（默认 instance/certs）")
    parser.add_argument("--days", type=int, default=825, help="有效期天数（默认 825）")
    parser.add_argument("--host", action="append", default=[],
                        help="追加 SAN 主机名或 IP，可重复（例如 --host 192.168.1.10）")
    parser.add_argument("--cn", default="localhost", help="证书 CN（默认 localhost）")
    args = parser.parse_args()

    try:
        return build_cert(args.out_dir, args.days, args.cn, args.host)
    except ImportError:
        print("缺少 cryptography 依赖：pip install cryptography", file=sys.stderr)
        print("或者用系统 openssl 生成，命令见 README「启用 HTTPS」一节。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
