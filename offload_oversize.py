"""将超过 Cloudflare Pages 单文件上限的产物上传到 R2，并生成 302 重定向。"""
import json
import mimetypes
import os
import subprocess
import tempfile
from urllib.parse import quote

OUTPUT_DIR = "output"
R2_BUCKET = "somnia-oversize"
R2_PUBLIC_BASE = "https://aurora.xtower.site"
PAGES_MAX_FILE_SIZE = 25 * 1024 * 1024
REDIRECT_MARKER = "# === Auto-generated R2 offload redirects ==="
REDIRECT_END_MARKER = "# === End Auto-generated R2 offload redirects ==="
OFFLOAD_MANIFEST_KEY = "_meta/offload-redirects.json"


def find_oversize_files(output_dir, max_size=PAGES_MAX_FILE_SIZE):
    """返回 output 下超过大小上限的相对路径（/ 分隔、已排序）。"""
    result = []
    for root, _dirs, files in os.walk(output_dir):
        for name in files:
            if name == "_redirects":
                continue
            full_path = os.path.join(root, name)
            if os.path.getsize(full_path) > max_size:
                result.append(os.path.relpath(full_path, output_dir).replace("\\", "/"))
    result.sort()
    return result


def build_redirect_rule(web_path, public_base=R2_PUBLIC_BASE):
    encoded = quote(web_path, safe="/")
    return f"/{web_path} {public_base.rstrip('/')}/{encoded} 302"


def remove_offload_redirects(content, public_base=R2_PUBLIC_BASE):
    """移除上一次生成的 R2 重定向，保证重复执行不产生重复规则。"""
    kept = []
    inside_block = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith(REDIRECT_MARKER):
            inside_block = True
            continue
        if inside_block:
            if stripped.startswith(REDIRECT_END_MARKER):
                inside_block = False
            continue
        kept.append(line)
    return "\n".join(kept).rstrip()


def upload_to_r2(web_path, full_path, bucket=R2_BUCKET):
    content_type = mimetypes.guess_type(web_path)[0] or "application/octet-stream"
    cmd = [
        "cf", "r2", "objects", "put", web_path,
        "--bucket-name", bucket,
        "--file", full_path,
        "--content-type", content_type,
    ]
    subprocess.run(cmd, check=True)


def write_redirects(output_dir, rules, public_base=R2_PUBLIC_BASE):
    path = os.path.join(output_dir, "_redirects")
    existing = ""
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            existing = f.read()

    cleaned = remove_offload_redirects(existing, public_base)
    if rules:
        block = "\n".join([REDIRECT_MARKER, *rules, REDIRECT_END_MARKER])
        content = f"{cleaned}\n{block}" if cleaned else block
    else:
        content = cleaned

    if content:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    elif os.path.exists(path):
        os.remove(path)


def offload_oversize_assets(
    output_dir=OUTPUT_DIR,
    bucket=R2_BUCKET,
    public_base=R2_PUBLIC_BASE,
    max_size=PAGES_MAX_FILE_SIZE,
    upload=upload_to_r2,
):
    files = find_oversize_files(output_dir, max_size)
    rules = []
    for web_path in files:
        full_path = os.path.join(output_dir, web_path)
        size_mib = os.path.getsize(full_path) / (1024 * 1024)
        print(f"  - 上传到 R2: {web_path} ({size_mib:.2f} MiB)")
        upload(web_path, full_path, bucket)
        os.remove(full_path)
        rules.append(build_redirect_rule(web_path, public_base))

    write_redirects(output_dir, rules, public_base)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", suffix=".json", delete=False
    ) as manifest_file:
        json.dump(rules, manifest_file, ensure_ascii=False)
        manifest_path = manifest_file.name
    try:
        upload(OFFLOAD_MANIFEST_KEY, manifest_path, bucket)
    finally:
        os.remove(manifest_path)
    if rules:
        for rule in rules:
            print(f"  - 生成 302 重定向: {rule}")
    else:
        print("  - 未发现超过 25 MiB 的产物，跳过 R2 分流")
    return rules


if __name__ == "__main__":
    print("--- Offloading oversize assets to R2 ---")
    offload_oversize_assets()
    print("--- Done ---")
