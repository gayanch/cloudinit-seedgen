from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
import time
import uuid
from pathlib import Path


TTL_SECONDS = 60 * 60
BASE_TEMP_DIR = Path(tempfile.gettempdir()) / "cloudinit-generator"


def ensure_base_dir() -> None:
    BASE_TEMP_DIR.mkdir(parents=True, exist_ok=True)


def create_request_dir() -> Path:
    ensure_base_dir()
    path = Path(tempfile.mkdtemp(prefix="req-", dir=BASE_TEMP_DIR))
    return path


def write_cloudinit_files(request_dir: Path, instance_id: str, hostname: str, ssh_keys: list[str]) -> None:
    meta_data = textwrap.dedent(
        f"""\
        instance-id: {instance_id}
        local-hostname: {hostname}
        """
    )
    (request_dir / "meta-data").write_text(meta_data, encoding="utf-8")

    user_data_lines = [
        "#cloud-config",
        "ssh_pwauth: false",
        "disable_root: true",
        "",
        "users:",
        "  - name: appadmin",
        "    sudo: ['ALL=(ALL) NOPASSWD:ALL']",
        "    groups: sudo",
        "    shell: /bin/bash",
        "    lock_passwd: false",
        "    ssh_authorized_keys:",
    ]
    user_data_lines.extend(f'      - "{_yaml_escape(key)}"' for key in ssh_keys)
    user_data_lines.extend(
        [
            "",
            "  - name: appuser",
            "    shell: /bin/bash",
            "    lock_passwd: true",
            "",
            "write_files:",
            "  - path: /opt/apps",
            "    owner: appuser:appuser",
            "    permissions: '0755'",
        ]
    )
    user_data = "\n".join(user_data_lines) + "\n"
    (request_dir / "user-data").write_text(user_data, encoding="utf-8")


def _yaml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_iso(request_dir: Path, output_path: Path) -> None:
    try:
        subprocess.run(
            [
                "genisoimage",
                "-output",
                str(output_path),
                "-volid",
                "cidata",
                "-joliet",
                "-rock",
                str(request_dir),
            ],
            check=True,
            text=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or "").strip()
        message = "genisoimage failed"
        if details:
            message = f"{message}: {details}"
        raise RuntimeError(message) from exc
    except FileNotFoundError as exc:
        raise RuntimeError("genisoimage is required but was not found") from exc


def generate_cloudinit_iso(instance_id: str, hostname: str, ssh_keys: list[str]) -> tuple[Path, Path]:
    request_dir = create_request_dir()
    write_cloudinit_files(request_dir, instance_id, hostname, ssh_keys)
    iso_path = request_dir / f"{uuid.uuid4().hex}.iso"
    build_iso(request_dir, iso_path)
    return iso_path, request_dir


def cleanup_expired(ttl_seconds: int = TTL_SECONDS) -> None:
    if not BASE_TEMP_DIR.exists():
        return

    now = int(time.time())
    for entry in BASE_TEMP_DIR.iterdir():
        try:
            entry_mtime = int(entry.stat().st_mtime)
        except FileNotFoundError:
            continue

        if now - entry_mtime >= ttl_seconds:
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
