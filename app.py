from __future__ import annotations

import html
import re
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from flask import Flask, abort, make_response, render_template, request, send_file

from cloudinit_service import TTL_SECONDS, cleanup_expired, generate_cloudinit_iso

app = Flask(__name__)

IMAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
INSTANCE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")
HOSTNAME_RE = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
CONTROL_CHAR_RE = re.compile(r"[\x00-\x1F\x7F]")
BASE64_RE = re.compile(r"^[A-Za-z0-9+/=]+$")

ALLOWED_KEY_TYPES = {
    "ssh-rsa",
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
}


class ValidationError(ValueError):
    pass


@dataclass
class ImageRecord:
    path: Path
    request_dir: Path
    download_name: str
    created_at: float


IMAGE_REGISTRY: dict[str, ImageRecord] = {}


def validate_image_name(value: str) -> str:
    value = value.strip()
    if not IMAGE_NAME_RE.fullmatch(value):
        raise ValidationError("Image name must be 1-64 chars: letters, digits, dot, dash, underscore.")
    return value


def validate_instance_id(value: str) -> str:
    value = value.strip()
    if not INSTANCE_ID_RE.fullmatch(value):
        raise ValidationError("Id must be 1-32 chars: letters, digits, dash, underscore.")
    return value


def validate_hostname(value: str) -> str:
    value = value.strip()
    if value != value.lower():
        raise ValidationError("Hostname must be lowercase RFC 1123 style.")
    if len(value) > 253 or not HOSTNAME_RE.fullmatch(value):
        raise ValidationError("Hostname must be lowercase RFC 1123 style.")
    return value


def parse_ssh_keys(raw: str) -> list[str]:
    lines = [line.strip() for line in raw.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        raise ValidationError("Provide at least one SSH public key.")
    if len(lines) > 50:
        raise ValidationError("Provide at most 50 SSH public keys.")

    cleaned: list[str] = []
    for line in lines:
        if "\t" in line or CONTROL_CHAR_RE.search(line):
            raise ValidationError("SSH keys cannot include tabs or control characters.")
        if len(line) > 4096:
            raise ValidationError("Each SSH key line must be 4096 characters or fewer.")
        parts = line.split()
        if len(parts) < 2:
            raise ValidationError("Each SSH key must include a type and base64 data.")
        key_type, key_body = parts[0], parts[1]
        if key_type not in ALLOWED_KEY_TYPES:
            raise ValidationError(f"Unsupported SSH key type: {key_type}.")
        if not BASE64_RE.fullmatch(key_body):
            raise ValidationError("SSH key base64 data is invalid.")
        cleaned.append(line)
    return cleaned


def cleanup_registry() -> None:
    now = time.time()
    expired_tokens = [
        token for token, record in IMAGE_REGISTRY.items() if now - record.created_at > TTL_SECONDS
    ]
    for token in expired_tokens:
        record = IMAGE_REGISTRY.pop(token, None)
        if record and record.request_dir.exists():
            shutil.rmtree(record.request_dir, ignore_errors=True)


def htmx_message(message: str, is_error: bool, status: int = 200):
    css_class = "error" if is_error else "success"
    escaped = html.escape(message)
    html_body = f'<div class="{css_class}">{escaped}</div>'
    return make_response(html_body, status)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/generate")
def generate():
    cleanup_expired()
    cleanup_registry()

    try:
        image_name = validate_image_name(request.form.get("image_name", ""))
        instance_id = validate_instance_id(request.form.get("instance_id", ""))
        hostname = validate_hostname(request.form.get("hostname", ""))
        ssh_keys = parse_ssh_keys(request.form.get("appadmin_keys", ""))
    except ValidationError as exc:
        return htmx_message(str(exc), is_error=True, status=200)

    download_name = image_name if image_name.endswith(".iso") else f"{image_name}.iso"
    try:
        iso_path, request_dir = generate_cloudinit_iso(instance_id, hostname, ssh_keys)
    except RuntimeError as exc:
        return htmx_message(str(exc), is_error=True, status=200)
    except Exception:
        return htmx_message("Failed to generate cloud-init ISO.", is_error=True, status=200)

    token = uuid.uuid4().hex
    IMAGE_REGISTRY[token] = ImageRecord(
        path=iso_path,
        request_dir=request_dir,
        download_name=download_name,
        created_at=time.time(),
    )

    link = f'/download/{token}'
    response_html = (
        '<div class="success">'
        f'Ready: <a href="{html.escape(link)}" download="{html.escape(download_name)}">Download</a>'
        "</div>"
    )
    return make_response(response_html, 200)


@app.get("/download/<token>")
def download(token: str):
    cleanup_expired()
    cleanup_registry()

    record = IMAGE_REGISTRY.get(token)
    if not record:
        abort(404)

    if time.time() - record.created_at > TTL_SECONDS:
        IMAGE_REGISTRY.pop(token, None)
        abort(404)

    if not record.path.exists():
        IMAGE_REGISTRY.pop(token, None)
        abort(404)

    return send_file(record.path, as_attachment=True, download_name=record.download_name)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
