#!/usr/bin/env python3
"""Local HTTP server for stm32_quiz.html supporting live delete/restore sync to bank/*.md."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

QUIZ_DIR = Path(__file__).resolve().parent
if str(QUIZ_DIR) not in sys.path:
    sys.path.insert(0, str(QUIZ_DIR))

import build_quiz  # noqa: E402

VERSION = 3
PROGRESS_LOCK = threading.Lock()
SET_PROGRESS_FIELDS = {"attempted", "wrongIds", "starIds", "hiddenIds", "deletedIds", "byFp", "session"}

# Preserve sessions inside the builder's existing atomic write and rolling backup.
_normalize_builder_state = build_quiz.normalize_progress_state


def _normalize_state_with_sessions(raw):
    normalized = _normalize_builder_state(raw)
    if isinstance(raw, dict):
        state = raw["state"] if isinstance(raw.get("state"), dict) else raw
        sets = state.get("sets")
        for sid, source in (sets if isinstance(sets, dict) else {"set1": state}).items():
            sid = str(sid)
            if sid not in normalized["sets"] or not isinstance(source, dict):
                continue
            progress = normalized["sets"][sid]
            if isinstance(source.get("deletedIds"), list):
                progress["hiddenIds"] = list(dict.fromkeys(progress["hiddenIds"] + [str(item) for item in source["deletedIds"]]))
            if isinstance(source.get("session"), dict):
                progress["session"] = source["session"]
    return normalized


build_quiz.normalize_progress_state = _normalize_state_with_sessions


def progress_revision(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode("utf-8")).hexdigest()


class QuizHandler(BaseHTTPRequestHandler):
    timeout = 10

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
        if len(body) != length:
            raise ValueError("Incomplete request body")
        # sendBeacon sends the same UTF-8 JSON as text/plain.
        try:
            data = json.loads(body.decode("utf-8"))
            json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
        except RecursionError as exc:
            raise ValueError("JSON 嵌套过深") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            self._get(path)
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _get(self, path: str) -> None:
        if path in {"/", "/stm32_quiz.html"}:
            try:
                # A delete/restore rebuild writes the generated page under this same lock.
                with build_quiz._MUTATION_LOCK:
                    raw = build_quiz.OUT_HTML.read_bytes()
            except FileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "stm32_quiz.html 不存在"})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/health":
            sets = build_quiz.get_set_stats()
            code_bank, errors = build_quiz.load_code_bank(check_source=False)
            if errors:
                raise ValueError(errors[0])
            self._send_json(HTTPStatus.OK, {
                "ok": True, "mode": "sync", "version": VERSION, "sets": sets,
                "total": sum(item["total"] for item in sets),
                "codeTotal": len(code_bank),
            })
            return

        if path == "/api/progress":
            with PROGRESS_LOCK:
                state = build_quiz.load_progress_file()
            self._send_json(HTTPStatus.OK, {
                "ok": True, "exists": state is not None, "state": state, "revision": progress_revision(state),
            })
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
                self._save_progress(data)
                return

            qid = data.get("id")
            if not isinstance(qid, str) or not qid.strip():
                raise ValueError("缺少参数 id")
            set_id = data.get("setId")
            if set_id is not None and (not isinstance(set_id, str) or set_id not in build_quiz.SET_BY_ID):
                raise ValueError("未知套题 ID")
            mutate = build_quiz.delete_question_by_id if path == "/api/delete" else build_quiz.restore_question_by_id
            self._send_json(HTTPStatus.OK, mutate(qid.strip(), set_id=set_id))
        except (ValueError, KeyError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        except LookupError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _save_progress(self, payload: dict) -> None:
        state = payload.get("state", payload)
        if not isinstance(state, dict):
            raise ValueError("缺少有效的进度对象")
        has_code = "codeProgress" in state
        active = state.get("activeSet", "set1")
        if not isinstance(active, str) or active not in build_quiz.PROGRESS_IDS:
            raise ValueError("未知活动套题")
        legacy = "sets" not in state
        if not legacy:
            sets = state["sets"]
            if not isinstance(sets, dict) or (not sets and not has_code) or not all(isinstance(item, dict) for item in sets.values()):
                raise ValueError("套题进度必须是对象")
            if "code" in sets:
                raise ValueError("请将代码题进度放在 state.codeProgress 中")
        elif not has_code and not SET_PROGRESS_FIELDS.intersection(state):
            raise ValueError("缺少有效的进度对象")

        for item in [state] if legacy else state["sets"].values():
            for key in ("wrongIds", "starIds", "hiddenIds", "deletedIds"):
                if key in item and not isinstance(item[key], list):
                    raise ValueError(f"{key} 必须是数组")
            if item.get("session") is not None and not isinstance(item["session"], dict):
                raise ValueError("session 必须是对象")
            for key in ("attempted", "byFp"):
                records = item.get(key, {})
                if not isinstance(records, dict) or not all(isinstance(record, dict) for record in records.values()):
                    raise ValueError(f"{key} 必须包含有效的答题记录")
                for record in records.values():
                    for field in ("attempts", "wrongCount"):
                        value = record.get(field)
                        try:
                            count = int(value or 0)
                        except (TypeError, ValueError, OverflowError) as exc:
                            raise ValueError(f"{field} 必须是非负整数") from exc
                        if (value and not isinstance(value, (str, int, float))) or (
                            isinstance(value, float) and value != count
                        ) or not 0 <= count <= 2**53 - 1:
                            raise ValueError(f"{field} 必须是非负整数")

        normalized = build_quiz.normalize_progress_state(state)
        allow_shrink = payload.get("allowShrink", False)
        if not isinstance(allow_shrink, bool):
            raise ValueError("allowShrink 必须是布尔值")
        supplied_sets = set(state.get("sets", {}))
        if legacy and SET_PROGRESS_FIELDS.intersection(state):
            supplied_sets.add("set1")
        if has_code:
            supplied_sets.add("code")
        replace_sets = payload.get("replaceSets")
        if replace_sets is not None and (
            not isinstance(replace_sets, list) or not all(
                isinstance(sid, str) and sid in supplied_sets and sid in build_quiz.PROGRESS_IDS for sid in replace_sets
            )
        ):
            raise ValueError("replaceSets 必须包含有效的套题 ID")

        with PROGRESS_LOCK:
            existing = build_quiz.load_progress_file()
            revision = progress_revision(existing)
            old_sets = existing["sets"] if existing else {}
            # A partial backup cannot clear a set it does not describe.
            normalized["sets"].update({sid: item for sid, item in old_sets.items() if sid not in supplied_sets})
            if existing and not has_code:
                normalized["codeProgress"] = existing["codeProgress"]
            allowed = set()
            if allow_shrink:
                allowed = supplied_sets if replace_sets is None else set(replace_sets)
            shrink_sets = [
                sid for sid, progress in old_sets.items()
                if progress["attempted"].keys() - normalized["sets"][sid]["attempted"].keys()
                and sid not in allowed
            ]
            if existing and "code" not in allowed:
                if build_quiz._has_code_shrink(existing, normalized):
                    shrink_sets.append("code")
                elif allow_shrink:
                    normalized["codeProgress"] = build_quiz._merge_code_progress(existing["codeProgress"], normalized["codeProgress"])
            if shrink_sets:
                status = HTTPStatus.CONFLICT
                result = {"ok": False, "code": "SHRINK_GUARD", "setIds": shrink_sets,
                          "error": "服务端保留了更多答题记录（" + "、".join(shrink_sets) + "）"}
            elif payload.get("baseRevision", revision) != revision:
                status = HTTPStatus.CONFLICT
                result = {"ok": False, "code": "STALE_PROGRESS", "error": "服务端存档已更新，请重新拉取并合并"}
            else:
                try:
                    saved = build_quiz.save_progress_file(normalized, allow_shrink=allow_shrink)
                except ValueError as exc:
                    if allow_shrink:
                        raise
                    status = HTTPStatus.CONFLICT
                    result = {"ok": False, "code": "SHRINK_GUARD", "error": str(exc)}
                else:
                    status = HTTPStatus.OK
                    result = {"ok": True, "revision": progress_revision(saved)}
        self._send_json(status, result)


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
