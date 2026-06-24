from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any


POST_URL = "https://typecast.ai/api/speak/batch/post"
GET_URL = "https://typecast.ai/api/speak/batch/get"
MAX_CHARS = 3000
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 30 * 60
DEFAULT_REFERRER = "https://typecast.ai/"

BASE_PAYLOAD: dict[str, Any] = {
    "actor_id": "69a8e49d2e36ab42260be475",
    "expressivity": 0,
    "tempo": 1,
    "pitch": 0,
    "style_label": "normal-1",
    "reference_style_label": "happy-1",
    "style_label_version": "v2",
    "emotion_label": "happy",
    "emotion_scale": 1,
    "lang": "eng",
    "mode": "one-vocoder",
    "retake": True,
    "bp_c_l": True,
    "adjust_lastword": 0,
}


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def env_values(root: Path) -> dict[str, str]:
    values = load_env(root / ".env")
    values.update({key: value for key, value in os.environ.items() if key.startswith("TYPECAST_") or key == "BEARER_TOKEN"})
    return values


def bearer_token(values: dict[str, str]) -> str:
    token = values.get("BEARER_TOKEN")
    if not token:
        raise RuntimeError("Missing BEARER_TOKEN. Add BEARER_TOKEN=... to .env.")
    if token.lower().startswith("bearer "):
        token = token.split(" ", 1)[1].strip()
    return token


def browser_headers(token: str, values: dict[str, str], accept: str = "application/json, text/plain, */*") -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.5",
        "Origin": "https://typecast.ai",
        "Referer": values.get("TYPECAST_REFERRER", DEFAULT_REFERRER),
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/149.0.0.0 Safari/537.36"
        ),
        "Sec-Ch-Ua": '"Brave";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Gpc": "1",
    }

    cookie = values.get("TYPECAST_COOKIE")
    if cookie:
        headers["Cookie"] = cookie

    return headers


def download_headers(values: dict[str, str]) -> dict[str, str]:
    headers = {
        "Accept": "application/octet-stream,*/*",
        "Accept-Language": "en-US,en;q=0.5",
        "Referer": values.get("TYPECAST_REFERRER", DEFAULT_REFERRER),
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/149.0.0.0 Safari/537.36"
        ),
    }

    cookie = values.get("TYPECAST_COOKIE")
    if cookie:
        headers["Cookie"] = cookie

    return headers


def split_script(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []

    pieces = re.split(r"(?<=[.!?])\s+", normalized)
    chunks: list[str] = []
    current = ""

    for piece in pieces:
        if not piece:
            continue

        candidates = split_oversized_piece(piece, max_chars)
        for candidate in candidates:
            if not current:
                current = candidate
            elif len(current) + 1 + len(candidate) <= max_chars:
                current = f"{current} {candidate}"
            else:
                chunks.append(current)
                current = candidate

    if current:
        chunks.append(current)

    return chunks


def split_oversized_piece(piece: str, max_chars: int) -> list[str]:
    if len(piece) <= max_chars:
        return [piece]

    parts: list[str] = []
    current = ""
    for word in piece.split(" "):
        if len(word) > max_chars:
            if current:
                parts.append(current)
                current = ""
            parts.extend(word[i : i + max_chars] for i in range(0, len(word), max_chars))
        elif not current:
            current = word
        elif len(current) + 1 + len(word) <= max_chars:
            current = f"{current} {word}"
        else:
            parts.append(current)
            current = word

    if current:
        parts.append(current)

    return parts


def request_json(url: str, body: Any, token: str, values: dict[str, str]) -> Any:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            **browser_headers(token, values),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body_text}") from exc


def request_get_json(url: str, token: str, values: dict[str, str]) -> Any:
    request = urllib.request.Request(
        url,
        method="GET",
        headers=browser_headers(token, values),
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from {url}: {body_text}") from exc


def submit_chunks(chunks: list[str], token: str, values: dict[str, str]) -> list[str]:
    payload = [{**BASE_PAYLOAD, "text": chunk} for chunk in chunks]
    response = request_json(POST_URL, payload, token, values)
    speak_urls = response.get("result", {}).get("speak_urls")
    if not isinstance(speak_urls, list) or len(speak_urls) != len(chunks):
        raise RuntimeError(f"Unexpected submit response: {json.dumps(response, indent=2)}")
    return speak_urls


def poll_until_done(speak_urls: list[str], token: str, values: dict[str, str]) -> list[dict[str, Any]]:
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
    completed: dict[str, dict[str, Any]] = {}

    while time.monotonic() < deadline:
        pending_urls = [url for url in speak_urls if url not in completed]
        response = request_json(GET_URL, pending_urls, token, values)
        results = response.get("result")
        if not isinstance(results, list):
            raise RuntimeError(f"Unexpected poll response: {json.dumps(response, indent=2)}")

        for item in results:
            speak_url = item.get("speak_url")
            status = item.get("status")
            if status == "done":
                completed[speak_url] = item
            elif status in {"failed", "error"}:
                raise RuntimeError(f"Typecast failed for {speak_url}: {item.get('error_message')}")

        print(f"Done {len(completed)}/{len(speak_urls)} chunks", flush=True)
        if len(completed) == len(speak_urls):
            return [completed[url] for url in speak_urls]

        time.sleep(POLL_INTERVAL_SECONDS)

    raise TimeoutError(f"Timed out waiting for Typecast after {POLL_TIMEOUT_SECONDS} seconds.")


def download_file(url: str, path: Path, values: dict[str, str]) -> None:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/octet-stream,*/*",
            "User-Agent": download_headers(values)["User-Agent"],
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            path.write_bytes(response.read())
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} downloading {url}: {body_text}") from exc


def cloudfront_url(audio_url: str, token: str, values: dict[str, str]) -> str:
    response = request_get_json(f"{audio_url.rstrip('/')}/cloudfront", token, values)
    url = response.get("result")
    if not isinstance(url, str) or not url:
        raise RuntimeError(f"Unexpected cloudfront response: {json.dumps(response, indent=2)}")
    return url


def download_chunks(results: list[dict[str, Any]], output_dir: Path, token: str, values: dict[str, str]) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    for index, item in enumerate(results, start=1):
        audio_url = item.get("audio", {}).get("url") or item.get("audio", {}).get("high", {}).get("url")
        extension = item.get("audio", {}).get("extension") or item.get("audio", {}).get("high", {}).get("extension") or "wav"
        if not audio_url:
            raise RuntimeError(f"Missing audio URL for chunk {index}: {json.dumps(item, indent=2)}")

        path = output_dir / f"chunk_{index:03d}.{extension}"
        print(f"Resolving CDN URL for chunk {index}/{len(results)}", flush=True)
        signed_url = cloudfront_url(audio_url, token, values)
        print(f"Downloading chunk {index}/{len(results)}", flush=True)
        download_file(signed_url, path, values)
        paths.append(path)

    return paths


def merge_wavs(paths: list[Path], output_path: Path) -> None:
    if not paths:
        raise RuntimeError("No audio chunks to merge.")

    with wave.open(str(paths[0]), "rb") as first:
        params = first.getparams()
        frames = [first.readframes(first.getnframes())]

    for path in paths[1:]:
        with wave.open(str(path), "rb") as audio:
            if audio.getparams()[:3] != params[:3]:
                raise RuntimeError(f"WAV format mismatch in {path}; cannot concatenate safely.")
            frames.append(audio.readframes(audio.getnframes()))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as output:
        output.setparams(params)
        for frame_data in frames:
            output.writeframes(frame_data)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate Typecast audio from input.txt.")
    parser.add_argument("--input", default="input.txt", help="Script text file to read.")
    parser.add_argument("--out", default="output.wav", help="Merged WAV output path.")
    parser.add_argument("--chunks-dir", default="chunks", help="Directory for downloaded audio chunks.")
    parser.add_argument("--max-chars", type=int, default=MAX_CHARS, help="Maximum characters per chunk.")
    return parser.parse_args()


def main() -> int:
    root = Path(__file__).resolve().parent
    args = parse_args()
    input_path = root / args.input
    output_path = root / args.out
    chunks_dir = root / args.chunks_dir

    text = input_path.read_text(encoding="utf-8").strip()
    chunks = split_script(text, args.max_chars)
    if not chunks:
        print(f"No text found in {input_path}.")
        return 1

    print(f"Prepared {len(chunks)} chunks.")
    for index, chunk in enumerate(chunks, start=1):
        print(f"  {index:03d}: {len(chunk)} chars")

    values = env_values(root)
    token = bearer_token(values)
    speak_urls = submit_chunks(chunks, token, values)
    print(f"Submitted {len(speak_urls)} chunks.")

    results = poll_until_done(speak_urls, token, values)
    chunk_paths = download_chunks(results, chunks_dir, token, values)
    merge_wavs(chunk_paths, output_path)

    print(f"Done: {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
