"""Generează material de securitate REPRODUCTIBIL local: CA + certificat de server (TLS) și parole MQTT.

    python tools/gen_security.py [--out secrets] [--force]

Produce în `secrets/` (ignorat de git, NU se comite):
  ca.crt ca.key server.crt server.key   - TLS (self-signed, SAN: localhost, mosquitto, 127.0.0.1)
  mqtt_users.env / mqtt_<rol>.env       - parole MQTT aleatoare (toate / câte una per nod)
  influx*.env app.env provisioning.env demo.env - token Influx, JWT_SECRET, cheie de provizionare owner, parolă demo
  mqtt.passwd.argon2                    - fișier de parole pentru brokerul de dev (amqtt)
Pentru Mosquitto, fișierul `passwd` se creează în container cu `mosquitto_passwd` din mqtt_users.env (vezi docker-compose).
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import secrets
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROLES = ("sensor", "gate", "backend")


def _write_key(path: Path, key) -> None:
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    path.chmod(0o600)


def gen_certs(out: Path) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SmartParking Dev CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
          .not_valid_after(now + dt.timedelta(days=825))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    san = x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.DNSName("mosquitto"),
                                       x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    srv = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
           .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=825))
           .add_extension(san, critical=False).sign(ca_key, hashes.SHA256()))
    (out / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (out / "server.crt").write_bytes(srv.public_bytes(serialization.Encoding.PEM))
    _write_key(out / "ca.key", ca_key)
    _write_key(out / "server.key", key)
    (out / "server.key").chmod(0o644)   # citibil de utilizatorul mosquitto din container (cheie doar de dev)


def gen_passwords(out: Path) -> dict[str, str]:
    from pwdlib import PasswordHash
    from pwdlib.hashers.argon2 import Argon2Hasher
    pwd = {r: secrets.token_urlsafe(18) for r in ROLES}
    # toate parolele: doar pentru inițializarea brokerului; fiecare nod primește doar fișierul lui (privilegii minime)
    (out / "mqtt_users.env").write_text("".join(f"MQTT_PASSWORD_{r.upper()}={p}\n" for r, p in pwd.items()))
    for r, p in pwd.items():
        (out / f"mqtt_{r}.env").write_text(f"MQTT_PASSWORD={p}\n")
    ph = PasswordHash((Argon2Hasher(),))
    (out / "mqtt.passwd.argon2").write_text("".join(f"{r}:{ph.hash(p)}\n" for r, p in pwd.items()))
    return pwd


def gen_app_secrets(out: Path) -> None:
    """Parola/tokenul InfluxDB și cheia JWT, generate aleator (nu există valori implicite în cod)."""
    tok = secrets.token_urlsafe(32)
    (out / "influx.env").write_text(f"DOCKER_INFLUXDB_INIT_PASSWORD={secrets.token_urlsafe(18)}\n"
                                    f"DOCKER_INFLUXDB_INIT_ADMIN_TOKEN={tok}\n")          # doar serviciul influxdb
    (out / "influx_client.env").write_text(f"INFLUX_TOKEN={tok}\n")                       # backend + grafana
    (out / "app.env").write_text(f"JWT_SECRET={secrets.token_urlsafe(48)}\n")             # doar backend
    (out / "provisioning.env").write_text(f"PROVISIONING_KEY={secrets.token_urlsafe(24)}\n")  # backend + seed
    (out / "demo.env").write_text(f"DEMO_PASSWORD={secrets.token_urlsafe(12)}\n")          # doar seed/demo


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="secrets")
    ap.add_argument("--force", action="store_true", help="regenerează chiar dacă există")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    if (out / "ca.crt").exists() and not a.force:
        print(f"{out}/ există deja (folosește --force pentru regenerare)"); return
    gen_certs(out); gen_passwords(out); gen_app_secrets(out)
    print(f"Generat în {out}/: ca.crt server.crt server.key mqtt_*.env mqtt.passwd.argon2 influx*.env app.env provisioning.env demo.env")


if __name__ == "__main__":
    main()
