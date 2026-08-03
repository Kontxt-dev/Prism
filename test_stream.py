#!/usr/bin/env python3
"""Quick manual check that /chat streaming sends deltas incrementally, not
buffered. Paste an access token below (or pass --token), then run.

No dependencies beyond the stdlib.

Usage:
    python test_stream.py --token <TOKEN> --project <PROJECT_ID> [--message "..."]
    python test_stream.py --token <TOKEN> --conversation <CONVERSATION_ID> [--message "..."]
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.request

BASE_URL = "http://localhost:8000/api/v1"

# Paste your token here to skip --token on every run.
TOKEN = ""


def post_json(url: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read())


def create_conversation(token: str, project_id: str) -> str:
    data = post_json(
        f"{BASE_URL}/chat/conversations",
        token,
        {"project_id": project_id, "mode": "chat"},
    )
    return data["id"]


def stream_message(token: str, conversation_id: str, message: str) -> None:
    url = f"{BASE_URL}/chat/conversations/{conversation_id}/messages"
    body = {"messages": [{"role": "user", "parts": [{"type": "text", "text": message}]}]}

    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    print(f"== POST {url} ==")
    t0 = time.time()
    prev = t0
    with urllib.request.urlopen(req, timeout=60) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8").rstrip("\n").rstrip("\r")
            if not line.startswith("data: "):
                continue
            now = time.time()
            gap_ms = (now - prev) * 1000
            prev = now
            payload = line[len("data: ") :]
            if payload == "[DONE]":
                print(f"{now - t0:7.3f}s (+{gap_ms:6.1f}ms)  [DONE]")
                break
            try:
                part = json.loads(payload)
            except json.JSONDecodeError:
                part = payload
            print(f"{now - t0:7.3f}s (+{gap_ms:6.1f}ms)  {part}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--token", default=TOKEN, help="Bearer access token")
    parser.add_argument("--project", help="Project ID (creates a new conversation)")
    parser.add_argument("--conversation", help="Existing conversation ID (skips creation)")
    parser.add_argument("--message", default="Write a short story about a robot.")
    args = parser.parse_args()

    token = args.token or input("Access token: ").strip()
    if not token:
        raise SystemExit("Token required.")

    conversation_id = args.conversation
    if not conversation_id:
        project_id = args.project or input("Project ID: ").strip()
        conversation_id = create_conversation(token, project_id)
        print(f"== created conversation {conversation_id} ==")

    stream_message(token, conversation_id, args.message)


if __name__ == "__main__":
    main()
