#!/usr/bin/env python3
"""Local HTTP server for stm32_quiz.html supporting live delete/restore sync to bank/*.md."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

QUIZ_DIR = Path(__file__).resolve().parent
if str(QUIZ_DIR) not in sys.path:
    sys.path.insert(0, str(QUIZ_DIR))

import build_quiz  # noqa: E402


class QuizHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        print(f"[QuizServer] {self.address_string()} - {format % args}")

    def _send_json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length <= 0 or length > 1048576:
            raise ValueError("Invalid request body length")
        body = self.rfile.read(length)
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in {"/", "/stm32_quiz.html"}:
            html_path = build_quiz.OUT_HTML
            if not html_path.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "stm32_quiz.html 不存在"})
                return
            raw = html_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/health":
            total = sum(
                len(build_quiz.parse_chapter_file(build_quiz.BANK_DIR / f, expected_code=c, allow_empty=True)[0])
                for c, f, _ in build_quiz.CHAPTER_SPECS
            )
            self._send_json(HTTPStatus.OK, {"ok": True, "mode": "sync", "total": total})
            return

        if path == "/api/progress":
            saved = build_quiz.load_progress_file()
            state = saved.get("state") if isinstance(saved, dict) and isinstance(saved.get("state"), dict) else saved
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "exists": isinstance(state, dict), "state": state if isinstance(state, dict) else None},
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in {"/api/delete", "/api/restore", "/api/progress"}:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})
            return

        try:
            data = self._read_json_body()
            if path == "/api/progress":
                state = data.get("state") if isinstance(data.get("state"), dict) else data
                if not isinstance(state, dict) or not isinstance(state.get("attempted"), dict):
                    raise ValueError("缺少有效的进度对象")
                build_quiz.save_progress_file(state)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            qid = str(data.get("id", "")).strip()
            if not qid:
                raise ValueError("缺少参数 id")
            if path == "/api/delete":
                result = build_quiz.delete_question_by_id(qid)
            else:
                result = build_quiz.restore_question_by_id(qid)
            self._send_json(HTTPStatus.OK, result)
        except LookupError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
        except (ValueError, KeyError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})


def bind_server(requested_port: int | None) -> ThreadingHTTPServer:
    candidates = [requested_port] if requested_port is not None else [18765, 18766, 28765, 0]
    last_err: Exception | None = None
    for port in candidates:
        try:
            return ThreadingHTTPServer(("127.0.0.1", port), QuizHandler)
        except OSError as exc:
            last_err = exc
    raise RuntimeError(f"无法绑定本地端口 ({candidates}): {last_err}")


def _configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(description="Start STM32 quiz server with live delete/restore sync")
    parser.add_argument("--port", type=int, default=None, help="Bind port on 127.0.0.1 (default tries 18765/18766/28765/0)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open browser")
    args = parser.parse_args()

    print("======================================================")
    print("  STM32 微机原理交互刷题系统（支持网页删题写回题库）")
    print("======================================================")
    print()

    try:
        if not build_quiz.OUT_HTML.exists():
            print("[QuizServer] 正在首次生成 stm32_quiz.html ...")
            if build_quiz.build_all() != 0:
                return 1

        server = bind_server(args.port)
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 本地服务启动失败: {exc}", file=sys.stderr)
        return 1

    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    print(f"[QuizServer] 已启动同步刷题服务: {url}")
    print("[QuizServer] 网页删除题目将直接更新 bank/*.md，并自动重建 stm32_quiz.html 与 题库总表.md")
    print("[QuizServer] 刷题结束后直接关闭本窗口或按 Ctrl+C 停止服务。")

    if not args.no_browser:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[QuizServer] 服务已安全停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
