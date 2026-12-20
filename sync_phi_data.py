"""从 Catrong/phi-data 拉取公共曲库数据，增量更新到主站 Pages 项目。"""
import argparse
import base64
import hashlib
import json
import os
import random
import shutil
import subprocess
import time
import urllib.request

import generate_index
from offload_oversize import REDIRECT_END_MARKER, REDIRECT_MARKER

PROJECT_NAME = "somnia-asset"
PRODUCTION_BRANCH = "main"
API_BASE = "https://api.cloudflare.com/client/v4"
SOURCE_BASE = "https://raw.githubusercontent.com/Catrong/phi-data/main/data"
MAX_FILE_SIZE = 5 * 1024 * 1024
HEADERS_PATH = "_headers"
R2_BUCKET = "somnia-oversize"
OFFLOAD_MANIFEST_KEY = "_meta/offload-redirects.json"
SYNC_COMMIT_MESSAGE = "同步 phi-data 公共曲库数据 v2"


def fetch_source(filename, timeout=30, attempts=3):
    url = f"{SOURCE_BASE}/{filename}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "somnia-xtower-phi-data-sync"},
    )
    last_error = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read(MAX_FILE_SIZE + 1)
            if len(data) > MAX_FILE_SIZE:
                raise ValueError(f"{filename} 超过大小上限")
            return data
        except Exception as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(attempt + 1)
    raise last_error


def validate_nicklist(data):
    text = data.decode("utf-8").strip()
    if not text:
        raise ValueError("nicklist.yaml 为空")
    if text.lstrip().startswith("<"):
        raise ValueError("nicklist.yaml 返回了 HTML 内容")
    if ":" not in text:
        raise ValueError("nicklist.yaml 不是有效的映射内容")


def validate_infolist(data):
    text = data.decode("utf-8")
    if text.lstrip().startswith("<"):
        raise ValueError("infolist.json 返回了 HTML 内容")
    parsed = json.loads(text)
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("infolist.json 不是非空对象")


SOURCES = {
    "nicklist.yaml": {
        "validate": validate_nicklist,
        "content_type": "text/yaml",
    },
    "infolist.json": {
        "validate": validate_infolist,
        "content_type": "application/json",
    },
}


def compute_asset_hash(filename, data):
    import blake3

    extension = os.path.splitext(filename)[1].lstrip(".")
    payload = base64.b64encode(data) + extension.encode("utf-8")
    return blake3.blake3(payload).hexdigest()[:32]


def build_redirects_from_manifest(manifest_files, offload_rules=()):
    file_list = []
    for key in manifest_files:
        web_path = key.lstrip("/")
        if (
            web_path in generate_index.STATIC_FILE_WEB_PATHS
            or web_path in generate_index.METADATA_FILE_WEB_PATHS
            or generate_index.is_hidden_web_path(web_path)
        ):
            continue
        file_list.append(web_path)
    file_list.sort()
    rules, _ = generate_index.build_illustration_redirect_rules(
        file_list,
        rng=random.Random(0),
    )
    content = "\n".join(rules)
    if offload_rules:
        block = "\n".join([REDIRECT_MARKER, *offload_rules, REDIRECT_END_MARKER])
        content = f"{content}\n{block}" if content else block
    return content


def update_checksums(content, updates):
    entries = {}
    for line in content.splitlines():
        if not line.strip():
            continue
        digest, path = line.split("  ", 1)
        entries[path.strip()] = digest.strip()
    entries.update(updates)
    return "\n".join(f"{entries[path]}  {path}" for path in sorted(entries))


class CloudflarePagesClient:
    def __init__(self, account_id, api_token):
        import requests

        self.account_id = account_id
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {api_token}"

    def _request(self, method, path, **kwargs):
        response = self.session.request(
            method,
            f"{API_BASE}{path}",
            timeout=60,
            **kwargs,
        )
        if response.status_code >= 400:
            raise RuntimeError(
                f"Cloudflare API {method} {path} 失败: "
                f"{response.status_code} {response.text[:500]}"
            )
        payload = response.json()
        if not payload.get("success"):
            raise RuntimeError(f"Cloudflare API 失败: {payload}")
        return payload.get("result")

    def latest_production_deployment(self):
        deployments = self._request(
            "GET",
            f"/accounts/{self.account_id}/pages/projects/{PROJECT_NAME}/deployments",
            params={"env": "production", "page": 1, "per_page": 1},
        )
        if not deployments:
            raise RuntimeError("主站没有生产部署")
        deployment_id = deployments[0]["id"]
        return self._request(
            "GET",
            f"/accounts/{self.account_id}/pages/projects/{PROJECT_NAME}/deployments/{deployment_id}",
        )

    def get_upload_token(self):
        result = self._request(
            "GET",
            f"/accounts/{self.account_id}/pages/projects/{PROJECT_NAME}/upload-token",
        )
        return result["jwt"]

    def check_missing(self, hashes, jwt):
        return self._request(
            "POST",
            "/pages/assets/check-missing",
            headers={"Authorization": f"Bearer {jwt}"},
            json={"hashes": hashes},
        )

    def upload_assets(self, files, jwt):
        payload = [
            {
                "key": asset_hash,
                "value": base64.b64encode(data).decode("ascii"),
                "metadata": {"contentType": content_type},
                "base64": True,
            }
            for asset_hash, data, content_type in files
        ]
        self._request(
            "POST",
            "/pages/assets/upload",
            headers={"Authorization": f"Bearer {jwt}"},
            json=payload,
        )

    def upsert_hashes(self, hashes, jwt):
        try:
            self._request(
                "POST",
                "/pages/assets/upsert-hashes",
                headers={"Authorization": f"Bearer {jwt}"},
                json={"hashes": hashes},
            )
        except Exception as exc:
            print(f"  - 警告: 更新上传缓存失败: {exc}")

    def create_deployment(
        self,
        manifest,
        headers_content,
        redirects_content,
        branch=PRODUCTION_BRANCH,
        commit_message=SYNC_COMMIT_MESSAGE,
        commit_hash=None,
        commit_dirty=True,
    ):
        data = {
            "manifest": json.dumps(manifest, separators=(",", ":"), ensure_ascii=False),
            "branch": branch,
            "commit_message": commit_message,
            "commit_dirty": "true" if commit_dirty else "false",
        }
        if commit_hash:
            data["commit_hash"] = commit_hash
        files = {
            "_headers": ("_headers", headers_content, "text/plain"),
        }
        if redirects_content:
            files["_redirects"] = ("_redirects", redirects_content, "text/plain")
        return self._request(
            "POST",
            f"/accounts/{self.account_id}/pages/projects/{PROJECT_NAME}/deployments",
            data=data,
            files=files,
        )


def fetch_checksums(deployment):
    import requests

    url = deployment["url"].rstrip("/") + "/checksums.sha256"
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.text


def build_cf_command(args):
    executable = shutil.which("cf") or "cf"
    if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", executable, *args]
    return [executable, *args]


def fetch_offload_redirects(runner=None, bucket=R2_BUCKET):
    runner = runner or subprocess.run
    cmd = build_cf_command([
        "r2", "objects", "get", OFFLOAD_MANIFEST_KEY,
        "--bucket-name", bucket,
        "--text",
    ])
    result = runner(cmd, capture_output=True, text=True, check=True)
    rules = json.loads(result.stdout)
    if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
        raise ValueError("R2 重定向清单格式错误")
    return rules


def prepare_output(output_dir="output", fetch=fetch_source):
    downloaded = {}
    for name, spec in SOURCES.items():
        data = fetch(name)
        spec["validate"](data)
        downloaded[name] = data
    target_dir = os.path.join(output_dir, "info")
    os.makedirs(target_dir, exist_ok=True)
    for name, data in downloaded.items():
        path = os.path.join(target_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        print(f"  - 写入: {path} ({len(data)} bytes)")


def sync_phi_data(
    client,
    fetch=fetch_source,
    fetch_headers=None,
    checksums_reader=fetch_checksums,
    offload_rules_reader=fetch_offload_redirects,
    branch=PRODUCTION_BRANCH,
    commit_hash=None,
):
    deployment = client.latest_production_deployment()
    if deployment.get("environment") != "production":
        raise RuntimeError("最新部署不是生产部署")
    manifest = dict(deployment.get("files") or {})
    if not manifest:
        raise RuntimeError("最新部署缺少文件清单")

    downloaded = {}
    for name, spec in SOURCES.items():
        data = fetch(name)
        spec["validate"](data)
        downloaded[name] = data

    headers_content = (fetch_headers or load_headers)()

    updated_manifest = dict(manifest)
    uploads = {}
    for name, data in downloaded.items():
        asset_hash = compute_asset_hash(name, data)
        key = f"/info/{name}"
        updated_manifest[key] = asset_hash
        uploads[asset_hash] = (data, SOURCES[name]["content_type"])

    checksum_updates = {
        f"info/{name}": hashlib.sha256(data).hexdigest()
        for name, data in downloaded.items()
    }
    checksums_content = update_checksums(checksums_reader(deployment), checksum_updates)
    checksums_hash = compute_asset_hash("checksums.sha256", checksums_content.encode("utf-8"))
    if manifest.get("/checksums.sha256") != checksums_hash:
        updated_manifest["/checksums.sha256"] = checksums_hash
        uploads[checksums_hash] = (checksums_content.encode("utf-8"), "text/plain")

    changed_urls = [
        key for key in ("/info/nicklist.yaml", "/info/infolist.json", "/checksums.sha256")
        if updated_manifest.get(key) != manifest.get(key)
    ]
    trigger_metadata = deployment.get("deployment_trigger", {}).get("metadata", {})
    if (
        not changed_urls
        and branch == PRODUCTION_BRANCH
        and trigger_metadata.get("commit_message") == SYNC_COMMIT_MESSAGE
    ):
        print("  - 文件内容未变化，跳过部署")
        return deployment, False

    jwt = client.get_upload_token()
    file_list = [
        (asset_hash, data, content_type)
        for asset_hash, (data, content_type) in uploads.items()
    ]
    missing = set(client.check_missing([h for h, _, _ in file_list], jwt))
    pending = [item for item in file_list if item[0] in missing]
    if pending:
        client.upload_assets(pending, jwt)
    client.upsert_hashes([h for h, _, _ in file_list], jwt)

    offload_rules = offload_rules_reader()
    redirects_content = build_redirects_from_manifest(updated_manifest, offload_rules)
    print(f"  - 变更路径: {', '.join(changed_urls) if changed_urls else '无文件内容变化'}")
    created = client.create_deployment(
        updated_manifest,
        headers_content,
        redirects_content,
        branch=branch,
        commit_hash=commit_hash,
    )
    return created, True


def load_headers():
    with open(HEADERS_PATH, "rb") as f:
        return f.read()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-output", help="仅把上游数据写入本地输出目录")
    parser.add_argument("--preview", action="store_true", help="创建预览部署而非生产部署")
    args = parser.parse_args(argv)

    if args.prepare_output:
        print("--- Preparing phi-data files ---")
        prepare_output(args.prepare_output)
        print("--- Done ---")
        return

    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    api_token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not account_id or not api_token:
        raise SystemExit("缺少 CLOUDFLARE_ACCOUNT_ID 或 CLOUDFLARE_API_TOKEN")

    print("--- Syncing phi-data to main Pages project ---")
    client = CloudflarePagesClient(account_id, api_token)
    branch = "phi-data-preview" if args.preview else PRODUCTION_BRANCH
    deployment, changed = sync_phi_data(
        client,
        branch=branch,
        commit_hash=os.environ.get("GITHUB_SHA"),
    )
    if changed:
        print(f"  - 部署完成: {deployment.get('url')}")
    print("--- Done ---")


if __name__ == "__main__":
    main()
