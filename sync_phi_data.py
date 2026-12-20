"""从 Catrong/phi-data 拉取公共曲库数据并上传到 R2。"""
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request

R2_BUCKET = "somnia-oversize"
R2_PREFIX = "phi-data"
R2_PUBLIC_BASE = "https://aurora.xtower.site"
SOURCE_BASE = "https://raw.githubusercontent.com/Catrong/phi-data/main/data"
MAX_FILE_SIZE = 5 * 1024 * 1024


def fetch_source(filename, timeout=30):
    url = f"{SOURCE_BASE}/{filename}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "somnia-xtower-phi-data-sync"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        raise ValueError(f"{filename} 超过大小上限")
    return data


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
        "content_type": "text/yaml; charset=utf-8",
        "validate": validate_nicklist,
    },
    "infolist.json": {
        "content_type": "application/json",
        "validate": validate_infolist,
    },
}


def build_cf_command(args):
    executable = shutil.which("cf") or "cf"
    if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c", executable, *args]
    return [executable, *args]


def upload_to_r2(key, file_path, content_type, bucket=R2_BUCKET):
    args = [
        "r2", "objects", "put", key,
        "--bucket-name", bucket,
        "--file", file_path,
        "--content-type", content_type,
    ]
    subprocess.run(build_cf_command(args), check=True)


def sync_phi_data(
    fetch=fetch_source,
    upload=upload_to_r2,
    bucket=R2_BUCKET,
    public_base=R2_PUBLIC_BASE,
):
    downloaded = {}
    for name, spec in SOURCES.items():
        data = fetch(name)
        spec["validate"](data)
        downloaded[name] = data

    uploaded = []
    with tempfile.TemporaryDirectory(prefix="phi-data-") as tmp_dir:
        for name, data in downloaded.items():
            local_path = os.path.join(tmp_dir, name)
            with open(local_path, "wb") as f:
                f.write(data)
            key = f"{R2_PREFIX}/{name}"
            content_type = SOURCES[name]["content_type"]
            print(f"  - 上传到 R2: {key} ({len(data)} bytes)")
            upload(key, local_path, content_type, bucket)
            uploaded.append(f"{public_base.rstrip('/')}/{key}")

    return uploaded


if __name__ == "__main__":
    print("--- Syncing phi-data to R2 ---")
    urls = sync_phi_data()
    for url in urls:
        print(f"  - 已更新: {url}")
    print("--- Done ---")
