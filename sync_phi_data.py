"""从 Catrong/phi-data 拉取公共曲库数据，生成独立 Pages 静态站点目录。"""
import json
import os
import urllib.request

DIST_DIR = "dist"
SOURCE_BASE = "https://raw.githubusercontent.com/Catrong/phi-data/main/data"
MAX_FILE_SIZE = 5 * 1024 * 1024

HEADERS_CONTENT = """/*
  Access-Control-Allow-Origin: *
  Access-Control-Allow-Methods: GET, HEAD, OPTIONS
  X-Content-Type-Options: nosniff
  Cache-Control: public, max-age=60, stale-while-revalidate=300
"""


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
    "nicklist.yaml": validate_nicklist,
    "infolist.json": validate_infolist,
}


def write_phi_data(dist_dir=DIST_DIR, fetch=fetch_source):
    downloaded = {}
    for name, validate in SOURCES.items():
        data = fetch(name)
        validate(data)
        downloaded[name] = data

    os.makedirs(dist_dir, exist_ok=True)
    for name, data in downloaded.items():
        path = os.path.join(dist_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        print(f"  - 写入: {path} ({len(data)} bytes)")

    headers_path = os.path.join(dist_dir, "_headers")
    with open(headers_path, "w", encoding="utf-8") as f:
        f.write(HEADERS_CONTENT)
    print(f"  - 写入: {headers_path}")
    return list(downloaded)


if __name__ == "__main__":
    print("--- Preparing phi-data static site ---")
    write_phi_data()
    print("--- Done ---")
